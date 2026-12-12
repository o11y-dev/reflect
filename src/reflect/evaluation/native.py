"""Interpret only native transport events; agent prose cannot establish delivery."""

from __future__ import annotations

import json
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class CodexEvidence:
    thread_id: str | None = None
    task_run_ids: list[str] = field(default_factory=list)
    delivery: str = "missing"
    completion_recorded: bool = False


def _objects(value, depth=0):
    if depth > 8:
        return
    if isinstance(value, dict):
        yield value
        for key in ("result", "structured_content", "structuredContent", "content", "text"):
            yield from _objects(value.get(key), depth + 1)
    elif isinstance(value, list):
        for item in value:
            yield from _objects(item, depth + 1)
    elif isinstance(value, str):
        with suppress(ValueError):
            yield from _objects(json.loads(value), depth + 1)


def inspect_codex_evidence(stdout: str, *, version_id: str, content_hash: str) -> CodexEvidence:
    events = []
    result = CodexEvidence()
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        events.append(event)
        if event.get("type") == "thread.started" and isinstance(event.get("thread_id"), str):
            result.thread_id = event["thread_id"]
    for event in events:
        item = event.get("item")
        if (
            event.get("type") != "item.completed"
            or not isinstance(item, dict)
            or item.get("type") != "mcp_tool_call"
            or item.get("server") != "reflect"
        ):
            continue
        tool = item.get("tool", item.get("name"))
        for body in _objects(item.get("result")):
            if (
                tool == "reflect_context"
                and body.get("runtime_session_id") == result.thread_id
                and result.thread_id
                and body.get("task_run_id")
            ):
                result.task_run_ids.append(body["task_run_id"])
                for skill in body.get("selected_skills", []):
                    if (
                        isinstance(skill, dict)
                        and skill.get("version_id") == version_id
                        and skill.get("content_hash") == content_hash
                        and skill.get("instructions")
                        and result.delivery != "delivered"
                    ):
                        result.delivery = (
                            "partial" if skill.get("instructions_truncated") else "delivered"
                        )
            if (
                tool == "reflect_explain"
                and result.task_run_ids
                and body.get("kind") == "skill_version"
                and body.get("provenance") == "reflect_skill_registry"
            ):
                entity = body.get("entity")
                if not isinstance(entity, dict):
                    continue
                version = entity.get("version")
                if not isinstance(version, dict):
                    continue
                if (
                    version.get("id") == version_id
                    and version.get("content_hash") == content_hash
                    and version.get("content_markdown")
                    and entity.get("instructions_truncated") is False
                ):
                    result.delivery = "delivered"
            if (
                tool == "reflect_complete"
                and body.get("task_run_id", body.get("id")) in result.task_run_ids
            ):
                result.completion_recorded = True
    result.task_run_ids = list(dict.fromkeys(result.task_run_ids))
    return result


def retain_codex_session(thread_id: str, destination: Path) -> list[Path]:
    import shutil

    from reflect.parsing import _discover_rich_session_files, _native_session_path_matches_id
    from reflect.utils import open_jsonl_bytes

    retained = []
    for agent, source in _discover_rich_session_files():
        if (
            agent != "codex"
            or not _native_session_path_matches_id(source, thread_id)
            or source.is_symlink()
        ):
            continue
        with open_jsonl_bytes(source) as stream:
            head = stream.readline(1024 * 1024)
        try:
            meta = json.loads(head)
        except ValueError:
            continue
        payload = meta.get("payload", {})
        if meta.get("type") != "session_meta" or payload.get("id") != thread_id:
            continue
        destination.mkdir(parents=True, mode=0o700, exist_ok=True)
        target = destination / source.name
        shutil.copyfile(source, target)
        retained.append(target)
    return retained


class CapturedCodexSessions:
    """Retain explicit thread sources and refresh only their verified copies."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.manifest = self.root / "sources.json"

    def retain(self, thread_id: str) -> list[Path]:
        import hashlib
        import re

        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", thread_id):
            raise ValueError("An explicit native thread identity is required")
        retained = retain_codex_session(thread_id, self.root / thread_id)
        if retained:
            records = json.loads(self.manifest.read_text()) if self.manifest.exists() else {}
            records[thread_id] = [
                {
                    "path": str(path.resolve()),
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                }
                for path in retained
            ]
            temporary = self.manifest.with_suffix(".tmp")
            temporary.write_text(json.dumps(records), encoding="utf-8")
            temporary.replace(self.manifest)
        return retained

    def sources(self) -> tuple[tuple[str, Path], ...]:
        import hashlib

        if not self.manifest.is_file():
            return ()
        records = json.loads(self.manifest.read_text())
        sources = []
        for items in records.values():
            for item in items:
                path = Path(item["path"])
                if (
                    path.is_symlink()
                    or not path.resolve().is_relative_to(self.root.resolve())
                    or hashlib.sha256(path.read_bytes()).hexdigest() != item["sha256"]
                ):
                    raise ValueError("Retained native evidence changed")
                sources.append(("codex", path))
        return tuple(sources)

    def refresh(self, db_path: Path) -> dict:
        from reflect.backend_runtime import action_store_path
        from reflect.evaluation.models import content_hash
        from reflect.preparation_pipeline import prepare_sql_report_db
        from reflect.store.snapshots import PublishedSnapshotStore
        from reflect.store.user_state import UserStateStore
        from reflect.store.user_state_migration import UserStateMigration

        sources = self.sources()
        if not sources:
            raise ValueError("No explicitly captured native session is available to refresh")
        result = prepare_sql_report_db(
            db_path, otlp_traces=None, include_native_sessions=True, native_sources=sources
        )
        UserStateMigration(db_path, UserStateStore(action_store_path(db_path))).run()
        publication = PublishedSnapshotStore(db_path).publish(
            evidence_revision="evaluation-" + content_hash(json.loads(self.manifest.read_text()))
        )
        return {
            "generation": publication.generation,
            "source_count": len(sources),
            "preparation": result,
        }
