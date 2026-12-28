"""Prepare History in native evaluations and audit source reads separately from claims."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from reflect.agent_capabilities import get_agent_capability
from reflect.evaluation.native import _objects

HISTORY_MCP_TOOLS = (
    "reflect_history_status", "reflect_search", "reflect_messages", "reflect_history",
)


class HistorySkillProfile:
    """Pin the shipped reference and install it only in an owned trial workspace."""

    def __init__(self, agent: str = "codex", *, source: Path | None = None):
        capability = get_agent_capability(agent)
        if capability is None or not capability.local_skill_path:
            raise ValueError("The agent has no project skill installation path")
        self.relative = Path(capability.local_skill_path) / "reflect-history" / "SKILL.md"
        self.source = source or Path(__file__).parents[1] / "data/skills/reflect-history/SKILL.md"
        self.sha256 = hashlib.sha256(self.source.read_bytes()).hexdigest()

    def validate(self, *, expected_sha256: str | None = None) -> bytes:
        content = self.source.read_bytes()
        if hashlib.sha256(content).hexdigest() != (expected_sha256 or self.sha256):
            raise ValueError("The frozen History reference changed; create a new evaluation plan")
        return content

    def prepare(self, workspace: Path, *, expected_sha256: str | None = None) -> Path:
        content = self.validate(expected_sha256=expected_sha256)
        root = Path(workspace).absolute()
        if root.is_symlink():
            raise ValueError("The History workspace cannot be a symbolic link")
        root = root.resolve()
        target = root
        for part in self.relative.parts:
            target /= part
            if target.is_symlink():
                raise ValueError("The History reference cannot traverse a symbolic link")
        if target.exists():
            if not target.is_file() or target.read_bytes() != content:
                raise ValueError("Preserve the existing History reference; choose a fresh workspace")
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(content)
        return target


@dataclass(frozen=True)
class HistoryCitation:
    session_id: str
    revision: str
    ordinal: int
    role: str
    content_sha256: str
    event_index: int


@dataclass
class HistoryRetrievalEvidence:
    thread_id: str | None = None
    status_calls: int = 0
    search_calls: int = 0
    message_calls: int = 0
    citations: list[HistoryCitation] = field(default_factory=list)


def inspect_history_retrieval(stdout: str, *, workspace: str) -> HistoryRetrievalEvidence:
    """Only successful native MCP message windows establish a source read.

    Search snippets, an offered skill and final prose cannot establish retrieval
    or application. A caller must assess reported application and correctness
    separately, using the exact returned session/revision/ordinal citations.
    """
    evidence = HistoryRetrievalEvidence()
    seen = set()
    for event_index, line in enumerate(stdout.splitlines()):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "thread.started":
            evidence.thread_id = event.get("thread_id")
        item = event.get("item", {})
        if (event.get("type") != "item.completed" or not isinstance(item, dict)
                or item.get("type") != "mcp_tool_call" or item.get("server") != "reflect"):
            continue
        result = item.get("result")
        if item.get("error") or (isinstance(result, dict) and result.get("isError")):
            continue
        tool = str(item.get("tool", item.get("name", ""))).rsplit("__", 1)[-1]
        if tool not in HISTORY_MCP_TOOLS:
            continue
        if tool == "reflect_history_status":
            evidence.status_calls += 1
        if tool in ("reflect_search", "reflect_history"):
            evidence.search_calls += 1
        if tool not in ("reflect_messages", "reflect_history"):
            continue
        evidence.message_calls += 1
        for body in _objects(result):
            pages = body.get("sessions", []) if tool == "reflect_history" else [body]
            if not isinstance(pages, list):
                continue
            for page in pages:
                if not isinstance(page, dict) or page.get("workspace") != workspace:
                    continue
                session, revision = page.get("session_id"), page.get("revision")
                if not isinstance(session, str) or not session or not isinstance(revision, str) or not revision:
                    continue
                messages = page.get("messages", [])
                if not isinstance(messages, list):
                    continue
                for message in messages:
                    if not isinstance(message, dict) or message.get("truncated"):
                        continue
                    ordinal, content, role = message.get("ordinal"), message.get("content"), message.get("role")
                    if type(ordinal) is not int or ordinal < 0 or not isinstance(content, str) or not content:
                        continue
                    if role not in ("user", "assistant", "tool"):
                        continue
                    digest = hashlib.sha256(content.encode()).hexdigest()
                    key = (session, revision, ordinal, digest)
                    if key not in seen:
                        seen.add(key)
                        evidence.citations.append(HistoryCitation(session, revision, ordinal, role, digest, event_index))
    return evidence
