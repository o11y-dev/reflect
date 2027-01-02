"""Native History access, safe profile preparation, and source-bound read evidence."""
import hashlib
import json
from dataclasses import asdict
from types import SimpleNamespace

import pytest

from reflect.evaluation.agents import CycleCodexAgent
from reflect.evaluation.history import HistorySkillProfile, inspect_history_retrieval


def source_file(tmp_path):
    source = tmp_path / "source.md"
    source.write_text("---\nname: reflect-history\n---\nRead prior evidence safely.\n")
    return source


def test_profile_is_idempotent_and_does_not_replace_local_edits(tmp_path):
    profile = HistorySkillProfile(source=source_file(tmp_path))
    root = tmp_path / "project"
    target = profile.prepare(root)
    assert target == profile.prepare(root)
    target.write_text("local reference")
    with pytest.raises(ValueError, match="Preserve"):
        profile.prepare(root)
    assert target.read_text() == "local reference"


def test_profile_rejects_frozen_reference_drift(tmp_path):
    source = source_file(tmp_path)
    profile = HistorySkillProfile(source=source)
    source.write_text("changed instructions")
    with pytest.raises(ValueError, match="frozen"):
        profile.prepare(tmp_path / "project")
    assert not (tmp_path / "project").exists()


def test_profile_rejects_symlink_parent(tmp_path):
    root, outside = tmp_path / "project", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / ".agents").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="symbolic"):
        HistorySkillProfile(source=source_file(tmp_path)).prepare(root)
    assert not list(outside.iterdir())


def test_cycle_installs_history_only_in_guided_workspace(tmp_path):
    agent = CycleCodexAgent("pinned", db_path=tmp_path / "store.db", evaluation_id="trial")
    baseline, guided = tmp_path / "baseline", tmp_path / "guided"
    for variant, root in (("baseline", baseline), ("guided", guided)):
        root.mkdir()
        assignment = SimpleNamespace(variant=variant, id=variant)
        agent.prepare(root, assignment=assignment)
        command = agent.command(root, None, assignment=assignment)
        if variant == "guided":
            content = (root / ".agents/skills/reflect-history/SKILL.md").read_bytes()
            assert hashlib.sha256(content).hexdigest() == agent.spec.configuration["history_skill_sha256"]
            assert 'mcp_servers.reflect.required=true' in command
        else:
            assert not (root / ".agents").exists()
            assert not any("mcp_servers.reflect" in argument for argument in command)


@pytest.mark.parametrize("variant", ["baseline", "guided"])
def test_unfrozen_cycle_cannot_silently_change_an_existing_plan(tmp_path, variant):
    agent = CycleCodexAgent("pinned", db_path=tmp_path / "store.db", evaluation_id="trial")
    del agent.spec.configuration["history_skill_sha256"]
    with pytest.raises(ValueError, match="create a new evaluation plan"):
        agent.prepare(tmp_path / "project", assignment=SimpleNamespace(variant=variant))
    assert not (tmp_path / "project").exists()


def test_changed_history_reference_blocks_baseline_before_any_paid_start(tmp_path):
    agent = CycleCodexAgent("pinned", db_path=tmp_path / "store.db", evaluation_id="trial")
    agent.spec.configuration["history_skill_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="frozen History reference changed"):
        agent.prepare(tmp_path / "project", assignment=SimpleNamespace(variant="baseline"))
    assert not (tmp_path / "project").exists()


def events(tool, body, *, error=False):
    return "\n".join(map(json.dumps, [
        {"type": "thread.started", "thread_id": "current"},
        {"type": "item.completed", "item": {"type": "mcp_tool_call", "server": "reflect", "tool": tool,
         "result": {"isError": error, "content": [{"type": "text", "text": json.dumps(body)}]}}},
    ]))


def page():
    return {"workspace": "/project", "session_id": "codex:earlier", "revision": "revision-one",
            "messages": [{"ordinal": 15, "role": "assistant", "content": "Verified earlier repair", "truncated": False}]}


def test_exact_source_window_establishes_retrieval():
    evidence = inspect_history_retrieval(events("reflect_messages", page()), workspace="/project")
    citation = asdict(evidence.citations[0])
    assert evidence.thread_id == "current" and evidence.message_calls == 1
    assert citation["session_id"] == "codex:earlier" and citation["ordinal"] == 15
    assert citation["content_sha256"] == hashlib.sha256(b"Verified earlier repair").hexdigest()


def test_bounded_context_packet_can_also_establish_source_read():
    evidence = inspect_history_retrieval(events("reflect_history", {"sessions": [page()]}), workspace="/project")
    assert evidence.search_calls == evidence.message_calls == len(evidence.citations) == 1


@pytest.mark.parametrize("change", ["workspace", "truncated", "error", "missing_revision"])
def test_ineligible_windows_cannot_establish_retrieval(change):
    body = page()
    if change == "workspace":
        body["workspace"] = "/another"
    elif change == "truncated":
        body["messages"][0]["truncated"] = True
    elif change == "missing_revision":
        body.pop("revision")
    evidence = inspect_history_retrieval(events("reflect_messages", body, error=change == "error"), workspace="/project")
    assert not evidence.citations


def test_search_snippet_and_model_claim_do_not_establish_a_source_read():
    output = events("reflect_search", {"matches": [page()]})
    output += "\n" + json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "I used the earlier thread"}})
    evidence = inspect_history_retrieval(output, workspace="/project")
    assert evidence.search_calls == 1 and not evidence.citations
