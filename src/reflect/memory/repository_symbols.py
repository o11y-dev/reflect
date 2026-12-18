"""Source-checked symbol locations from observed repository file operations."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import sqlite3
import stat
from collections.abc import Collection
from pathlib import Path
from typing import Any

from reflect.memory.models import MemoryItem, MemorySourceMetadata
from reflect.memory.sqlite_provider import LocalSQLiteMemoryProvider
from reflect.utils import _json_loads

SOURCE_KIND = "repository_symbol_index"
MEMORY_TYPE = "repository_symbols"
INDEX_FORMAT = 1


def _read_source(root: Path, path: Path) -> tuple[Path, str]:
    """Read a bounded regular file without following links, including races."""
    relative = path.relative_to(root)
    if (
        not root.is_absolute()
        or root == Path(root.anchor)
        or not relative.parts
        or len(relative.as_posix()) > 512
        or any(part in {"..", ".git"} for part in (*root.parts[1:], *relative.parts))
        or any(
            not all(char.isalnum() or char in " ._-" for char in part)
            for part in (*root.parts[1:], *relative.parts)
        )
        or path.suffix != ".py"
    ):
        raise ValueError("Unsupported repository source path")
    if not getattr(os, "O_NOFOLLOW", 0) or not getattr(os, "O_DIRECTORY", 0):
        raise ValueError("Secure repository source reads are unavailable")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    directory = os.open(root.anchor, flags)
    try:
        for part in (*root.parts[1:], *relative.parts[:-1]):
            child = os.open(part, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        descriptor = os.open(
            relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
        )
        with os.fdopen(descriptor, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 1024 * 1024:
                raise ValueError("Repository source must be a bounded regular file")
            data = stream.read(1024 * 1024 + 1)
    finally:
        os.close(directory)
    if len(data) > 1024 * 1024:
        raise ValueError("Repository source grew beyond its read limit")
    return relative, data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")


def _memory_id(workspace_id: str, relative: str) -> str:
    return (
        "memory_"
        + hashlib.sha256(f"{SOURCE_KIND}:{workspace_id}:{relative}".encode()).hexdigest()[:40]
    )


def _location_content(relative: Path, symbols: list[str], *, max_chars: int = 3000) -> str:
    payload = {
        "kind": "symbol_location",
        "relative_path": relative.as_posix(),
        "symbols": symbols[:8],
    }
    while payload["symbols"]:
        content = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
        if len(content) <= max_chars:
            return content
        payload["symbols"].pop()
    return ""


def _symbols(text: str) -> list[str]:
    names: set[str] = set()
    try:
        tree = ast.parse(text)
    except (RecursionError, MemoryError) as exc:
        raise ValueError("Repository source exceeds parser limits") from exc
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        if isinstance(node, ast.ClassDef):
            for method in node.body:
                if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    names.update((method.name, f"{node.name}.{method.name}"))
    return sorted(name for name in names if len(name) <= 128)[:256]


def _identifiers(text: str) -> set[str]:
    words = "".join(char if char.isalnum() or char == "_" else " " for char in text).split()
    # Plain prose such as "text" must not retrieve a same-named method.
    return {
        word.casefold()
        for word in words
        if word.isidentifier()
        and (
            "_" in word
            or any(char.isupper() for char in word)
            or f"`{word}`" in text
            or f"{word}(" in text
            or f".{word}" in text
        )
    }


def _file_path(attrs: dict[str, Any]) -> str:
    path = attrs.get("gen_ai.client.file_path") or attrs.get("file_path")
    if isinstance(path, str):
        return path
    payload = attrs.get("gen_ai.client.tool.input", attrs.get("gen_ai.client.tool_input"))
    if isinstance(payload, str):
        try:
            payload = _json_loads(payload)
        except (ValueError, TypeError):
            return ""
    if isinstance(payload, dict):
        path = payload.get("file_path") or payload.get("path")
        return path if isinstance(path, str) else ""
    return ""


class RepositorySymbolMemoryAdapter:
    """Bounded write-side indexing and read-only, task-specific recall.

    These are file-location facts, not execution instructions or claims that a
    previous change caused success. Only structured observed file paths seed
    indexing; shell command text and unobserved repository files are not scanned.
    """

    def __init__(self, conn: sqlite3.Connection, *, max_files: int = 100, max_steps: int = 5000):
        self.conn = conn
        self.local = LocalSQLiteMemoryProvider(conn, maintain_search_index=False)
        self.max_files = max(0, min(max_files, 100))
        self.max_steps = max(0, min(max_steps, 5000))

    def sync(self, *, session_ids: Collection[str]) -> dict[str, int]:
        result = {"indexed": 0, "unchanged": 0, "skipped": 0, "truncated": 0}
        sessions = sorted(set(session_ids))
        if not self.max_steps or not self.max_files:
            return {**result, "truncated": int(bool(sessions))}
        seen: set[tuple[str, str]] = set()
        examined = 0
        for offset in range(0, len(sessions), 200):
            batch = sessions[offset : offset + 200]
            rows = self.conn.execute(
                f"""SELECT s.workspace_id,w.root_path,w.repo_id,st.session_id,st.id,st.raw_attrs_json
                FROM steps st JOIN sessions s ON s.id=st.session_id
                JOIN workspaces w ON w.id=s.workspace_id
                WHERE st.session_id IN ({",".join("?" for _ in batch)})
                  AND st.status NOT IN ('error','failed','cancelled')
                ORDER BY st.started_at DESC,st.id LIMIT ?""",
                [*batch, self.max_steps - examined],
            )
            for workspace_id, raw_root, repo_id, session_id, step_id, raw in rows:
                examined += 1
                try:
                    if len(raw or "") > 128 * 1024:
                        continue
                    attrs = _json_loads(raw or "{}")
                    observed = _file_path(attrs) if isinstance(attrs, dict) else ""
                    if not observed or "REDACTED" in observed.upper():
                        continue
                    root = Path(raw_root).expanduser().resolve()
                    path = Path(observed).expanduser()
                    if not path.is_absolute():
                        path = root / path
                    relative = path.relative_to(root)
                    key = (str(workspace_id), relative.as_posix())
                    if key in seen:
                        continue
                    if len(seen) >= self.max_files:
                        result["truncated"] = 1
                        return result
                    seen.add(key)
                    relative, text = _read_source(root, path)
                    content_hash = hashlib.sha256(text.encode()).hexdigest()
                    memory_id = _memory_id(*key)
                    existing = self.local.inspect(memory_id)
                    if (
                        existing
                        and existing["source_metadata"].get("index_format") == INDEX_FORMAT
                        and existing["content_hash"] == content_hash
                        and self.local.check_source(existing).status == "validated"
                    ):
                        result["unchanged"] += 1
                        continue
                    symbols = _symbols(text)
                    content = _location_content(relative, symbols, max_chars=900)
                    if not content:
                        continue
                    metadata = MemorySourceMetadata(
                        source_kind=SOURCE_KIND,
                        source_ref=f"workspace:{key[0]}:{key[1]}",
                        path=str(path),
                        workspace_root=str(root),
                        session_id=session_id,
                        step_id=step_id,
                        repo_id=repo_id or "",
                        content_hash=content_hash,
                        attrs={
                            "relative_path": key[1],
                            "symbols": symbols,
                            "fact_kind": "symbol_location",
                            "causal_claim": False,
                            "index_format": INDEX_FORMAT,
                        },
                    )
                    self.local.remember(
                        MemoryItem(
                            id=memory_id,
                            type=MEMORY_TYPE,
                            scope="project",
                            content=content,
                            source_metadata=metadata,
                        )
                    )
                    self.local.validate(memory_id)
                    result["indexed"] += 1
                except (
                    OSError,
                    UnicodeError,
                    ValueError,
                    SyntaxError,
                    TypeError,
                    RecursionError,
                    NotImplementedError,
                    RuntimeError,
                ):
                    result["skipped"] += 1
                if len(seen) >= self.max_files:
                    result["truncated"] = 1
                    return result
            if examined >= self.max_steps:
                result["truncated"] = 1
                break
        return result

    def recall(self, query: str, *, path: Path, limit: int = 5) -> list[dict[str, Any]]:
        words = _identifiers(query)
        if not words or limit <= 0:
            return []
        rows = self.local.list(
            path=str(path.expanduser().resolve()),
            filters={"source": SOURCE_KIND},
            limit=self.max_files,
        )
        matches = []
        requested = path.expanduser().resolve()
        for row in rows:
            metadata = row["source_metadata"]
            if any(
                not isinstance(metadata.get(field), str) or len(metadata[field]) > 4096
                for field in ("relative_path", "path", "workspace_root", "step_id", "session_id")
            ):
                continue
            relative = str(metadata.get("relative_path") or "")
            if (
                not relative
                or row.get("scope") != "project"
                or not metadata.get("path")
                or not metadata.get("workspace_root")
                or relative.casefold() in query.casefold()
            ):
                continue
            # A supplied dotted module name already tells the caller its location.
            source = Path(str(metadata.get("path") or ""))
            parts = [] if source.stem == "__init__" else [source.stem]
            parent = source.parent
            root = Path(metadata["workspace_root"])
            while parent.is_relative_to(root) and (parent / "__init__.py").is_file():
                parts.insert(0, parent.name)
                parent = parent.parent
            module = ".".join(parts)
            if module and "." in module and module.casefold() in query.casefold():
                continue
            symbols = metadata.get("symbols") or []
            if (
                not isinstance(symbols, list)
                or len(symbols) > 256
                or not all(isinstance(name, str) and len(name) <= 128 for name in symbols)
            ):
                continue
            selected = [
                name
                for name in symbols
                if name.casefold() in words
                or ("." in name and all(part.casefold() in words for part in name.split(".")))
            ]
            if not selected:
                continue
            try:
                lineage = self.conn.execute(
                    """SELECT s.workspace_id,w.root_path,w.repo_id,st.raw_attrs_json
                       FROM steps st JOIN sessions s ON s.id=st.session_id
                       JOIN workspaces w ON w.id=s.workspace_id
                       WHERE st.id=? AND st.session_id=?""",
                    (metadata.get("step_id"), metadata.get("session_id")),
                ).fetchone()
                if (
                    not lineage
                    or root != Path(lineage[1]).expanduser().resolve()
                    or not requested.is_relative_to(root)
                ):
                    continue
                if len(lineage[3] or "") > 128 * 1024:
                    continue
                observed_attrs = _json_loads(lineage[3] or "{}")
                if not isinstance(observed_attrs, dict):
                    continue
                observed = _file_path(observed_attrs)
                observed_path = Path(observed).expanduser()
                if not observed_path.is_absolute():
                    observed_path = root / observed_path
                if (
                    not observed
                    or observed_path != source
                    or row["id"] != _memory_id(str(lineage[0]), relative)
                ):
                    continue
                verified_relative, text = _read_source(root, source)
                if (
                    verified_relative.as_posix() != relative
                    or hashlib.sha256(text.encode()).hexdigest() != row["content_hash"]
                ):
                    continue
                actual = set(_symbols(text))
                selected = sorted(set(selected) & actual)
                content = _location_content(verified_relative, selected)
                if not content:
                    continue
                clean_source = MemorySourceMetadata(
                    source_kind=SOURCE_KIND,
                    source_ref=f"file:{relative}",
                    path=str(source),
                    workspace_root=str(root),
                    session_id=metadata["session_id"],
                    step_id=metadata["step_id"],
                    repo_id=lineage[2] or "",
                    content_hash=row["content_hash"],
                    attrs={
                        "relative_path": relative,
                        "symbols": selected,
                        "fact_kind": "symbol_location",
                        "causal_claim": False,
                    },
                ).to_json_dict()
                row = {
                    **row,
                    "source_metadata": clean_source,
                    "raw_attrs": {},
                    "type": MEMORY_TYPE,
                    "scope": "project",
                    "provider": "local_sqlite",
                    "source": SOURCE_KIND,
                    "reported_confidence": None,
                }
                if self.local.check_source(row).status != "validated":
                    continue
            except (
                OSError,
                UnicodeError,
                ValueError,
                SyntaxError,
                TypeError,
                RecursionError,
                NotImplementedError,
                RuntimeError,
            ):
                continue
            matches.append(
                {**row, "content_preview_redacted": content, "score": float(len(selected))}
            )
        matches.sort(key=lambda row: (-row["score"], row["source_metadata"]["relative_path"]))
        return matches[: min(limit, 20)]
