"""Source-checked symbol locations from observed repository file operations."""

from __future__ import annotations

import ast
import hashlib
import sqlite3
from collections.abc import Collection
from pathlib import Path
from typing import Any

from reflect.memory.models import MemoryItem, MemorySourceMetadata
from reflect.memory.sqlite_provider import LocalSQLiteMemoryProvider
from reflect.utils import _json_loads

SOURCE_KIND = "repository_symbol_index"
MEMORY_TYPE = "repository_symbols"


def _symbols(text: str) -> list[str]:
    names: set[str] = set()
    for node in ast.parse(text).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        if isinstance(node, ast.ClassDef):
            for method in node.body:
                if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    names.update((method.name, f"{node.name}.{method.name}"))
    return sorted(names)[:256]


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
    payload = attrs.get("gen_ai.client.tool_input")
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
                    if ".." in relative.parts or ".git" in relative.parts or path.suffix != ".py":
                        continue
                    if any(
                        (root / Path(*relative.parts[:i])).is_symlink()
                        for i in range(1, len(relative.parts) + 1)
                    ):
                        continue
                    if (
                        not path.resolve().is_relative_to(root)
                        or not path.is_file()
                        or path.stat().st_size > 1024 * 1024
                    ):
                        continue
                    key = (str(workspace_id), relative.as_posix())
                    if key in seen:
                        continue
                    if len(seen) >= self.max_files:
                        result["truncated"] = 1
                        return result
                    seen.add(key)
                    text = path.read_text(encoding="utf-8")
                    content_hash = hashlib.sha256(text.encode()).hexdigest()
                    memory_id = (
                        "memory_"
                        + hashlib.sha256(f"{SOURCE_KIND}:{key[0]}:{key[1]}".encode()).hexdigest()[
                            :40
                        ]
                    )
                    existing = self.local.inspect(memory_id)
                    if (
                        existing
                        and existing["content_hash"] == content_hash
                        and self.local.check_source(existing).status == "validated"
                    ):
                        result["unchanged"] += 1
                        continue
                    symbols = _symbols(text)
                    if not symbols:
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
                        },
                    )
                    self.local.remember(
                        MemoryItem(
                            id=memory_id,
                            type=MEMORY_TYPE,
                            scope="project",
                            content=f"Symbol locations in {key[1]}: " + ", ".join(symbols),
                            source_metadata=metadata,
                        )
                    )
                    self.local.validate(memory_id)
                    result["indexed"] += 1
                except (OSError, UnicodeError, ValueError, SyntaxError, TypeError):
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
        for row in rows:
            metadata = row["source_metadata"]
            relative = str(metadata.get("relative_path") or "")
            if (
                not relative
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
            if not isinstance(symbols, list) or not all(isinstance(name, str) for name in symbols):
                continue
            selected = [
                name
                for name in symbols
                if name.casefold() in words
                or ("." in name and all(part.casefold() in words for part in name.split(".")))
            ]
            if not selected or self.local.check_source(row).status != "validated":
                continue
            content = ", ".join(selected[:8]) + " → " + relative + ". Symbol locations only."
            matches.append(
                {**row, "content_preview_redacted": content, "score": float(len(selected))}
            )
        matches.sort(key=lambda row: (-row["score"], row["source_metadata"]["relative_path"]))
        return matches[: min(limit, 20)]
