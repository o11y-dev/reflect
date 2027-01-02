"""Resolve transcript references without guessing from names or times."""

import sqlite3
from contextlib import closing
from pathlib import Path

from reflect.parsing import _configured_agent_home
from reflect.utils import _json_dumps, _json_loads, open_jsonl_bytes


def _recorded_path(session_row: dict[str, object]) -> Path | None:
    """Resolve a local native transcript path from canonical session provenance."""
    if str(session_row.get("source_kind") or "") != "native_session":
        return None
    source_ref = str(session_row.get("source_ref") or "")
    prefix, separator, remainder = source_ref.partition(":")
    if prefix != "native_session" or not separator:
        return None
    _agent, separator, path_text = remainder.partition(":")
    if not separator or not path_text:
        return None
    path = Path(path_text).expanduser()
    if _agent == "codex" and path.suffix == ".jsonl" and not path.is_file():
        path = path.with_suffix(".jsonl.zst")
    return path if path.is_file() else None


def indexed_rollouts(roots: dict[str, str | None]) -> dict[str, Path]:
    """Resolve a page in one read-only lookup. Never scan the transcript archive."""
    if not roots:
        return {}
    home = _configured_agent_home("codex").resolve()
    index = home / "state_5.sqlite"
    if not index.is_file():
        return {}
    try:
        with closing(sqlite3.connect(index.as_uri() + "?mode=ro", uri=True, timeout=0.1)) as conn:
            rows = conn.execute(
                "SELECT id,rollout_path,cwd FROM threads WHERE id IN (SELECT value FROM json_each(?))",
                (_json_dumps(list(roots)),),
            ).fetchall()
    except sqlite3.Error:
        return {}
    paths = {}
    for sid, raw, cwd in rows:
        if not raw or (roots[sid] and cwd != roots[sid]):
            continue
        try:
            candidate = Path(raw).resolve()
            if not candidate.is_file():
                candidate = candidate.with_suffix(".jsonl.zst").resolve()
            if not candidate.is_file() or not any(
                candidate.is_relative_to(home / folder) for folder in ("sessions", "archived_sessions")
            ):
                continue
            with open_jsonl_bytes(candidate) as stream:
                first = _json_loads(stream.readline(256 * 1024))
            if first.get("type") == "session_meta" and first.get("payload", {}).get("id") == sid:
                paths[sid] = candidate
        except (OSError, ValueError, TypeError, AttributeError, EOFError, RuntimeError):
            continue
    return paths


def native_session_path(row: dict) -> Path | None:
    path = _recorded_path(row)
    sid = row.get("id") or row.get("session")
    if path or row.get("agent") != "codex" or not sid:
        return path
    return indexed_rollouts({sid: row.get("root_path")}).get(sid)
