from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from reflect.improvements.scope import ImprovementScopeResolver
from reflect.memory.models import (
    MemoryItem,
    MemoryProviderHealth,
    MemorySearchResult,
    MemoryValidationResult,
    confidence_metadata,
    utc_now,
)


def _stable_id(prefix: str, *parts: object) -> str:
    payload = ":".join(str(part or "") for part in parts)
    return f"{prefix}_{hashlib.sha1(payload.encode('utf-8')).hexdigest()}"


def _json_dict(value: object) -> dict[str, Any]:
    if not isinstance(value, str) or not value.strip():
        return {}
    try:
        payload = json.loads(value)
    except json.JSONDecodeError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    payload = dict(row)
    payload.pop('legacy_confidence', None)
    payload.update(confidence_metadata(payload.get('reported_confidence')))
    payload["raw_attrs"] = _json_dict(payload.pop("raw_attrs_json", "{}"))
    payload["source_metadata"] = _json_dict(payload.pop("source_metadata_json", "{}"))
    payload["trust_level"] = "untrusted_data"
    payload["instruction_authority"] = "none"
    return payload


def _path_scope_clause(conn: sqlite3.Connection, path: str) -> tuple[str, list[object]]:
    if not path:
        return "", []
    requested = Path(path).expanduser().resolve()
    resolved = str(requested)
    roots = [str(root) for root in (requested, *requested.parents)]
    prefix = f"{resolved.rstrip('/')}/"
    scope = ImprovementScopeResolver(conn).path(requested)
    return (
        f"""
        AND (
          (m.source = 'graph_candidate'
            AND json_extract(source_metadata_json, '$.scope_kind') = ?
            AND json_extract(source_metadata_json, '$.scope_id') = ?)
          OR (m.source <> 'graph_candidate' AND (
          m.scope = 'user'
          OR json_extract(source_metadata_json, '$.workspace_root') IN ({','.join('?' for _ in roots)})
          OR json_extract(source_metadata_json, '$.path') = ?
          OR substr(json_extract(source_metadata_json, '$.path'), 1, ?) = ?
          ))
        )
        """,
        ["repo" if scope.repo_id else "workspace", scope.repo_id or scope.workspace_id,
         *roots, resolved, len(prefix), prefix],
    )


def _filter_clause(filters: dict | None) -> tuple[str, list[str]]:
    filters = filters or {}
    clauses: list[str] = []
    params: list[str] = []
    for column in ("type", "scope", "source", "provider", "validation_status"):
        value = filters.get(column)
        if value:
            clauses.append(f"m.{column} = ?")
            params.append(str(value))
    if filters.get("stale"):
        clauses.append("COALESCE(stale_reason, '') <> ''")
    if filters.get("validated"):
        clauses.append("validation_status = 'validated'")
    if filters.get("unvalidated"):
        clauses.append("validation_status <> 'validated'")
    return (" AND " + " AND ".join(clauses), params) if clauses else ("", [])


class LocalSQLiteMemoryProvider:
    name = "local_sqlite"

    def __init__(self, conn: sqlite3.Connection, *, maintain_search_index: bool = True):
        self.conn = conn
        self.maintain_search_index = maintain_search_index

    def health(self) -> MemoryProviderHealth:
        try:
            self.conn.execute("SELECT 1 FROM memories LIMIT 1").fetchone()
        except sqlite3.Error as exc:
            return MemoryProviderHealth(self.name, False, "error", str(exc))
        return MemoryProviderHealth(self.name, True, "ok", "SQLite memory store is available")

    def remember(self, item: MemoryItem) -> dict:
        item.validate_for_write()
        timestamp = utc_now()
        source = item.source_metadata
        source_payload = source.to_json_dict()
        content_hash = source.content_hash or hashlib.sha256(item.content.encode("utf-8")).hexdigest()
        memory_id = item.id or _stable_id(
            "memory",
            item.scope,
            item.type,
            content_hash,
            source.source_kind,
            source.source_ref,
        )
        raw_attrs = {
            "source_kind": source.source_kind,
            "source_ref": source.source_ref,
            **source_payload,
        }
        repo_id = self._existing_id("repos", item.repo_id or source.repo_id)
        file_id = self._existing_id("files", item.file_id or source.file_id)
        session_id = self._existing_id("sessions", item.session_id or source.session_id)
        step_id = self._existing_id("steps", item.step_id or source.step_id)
        spec_id = self._existing_id("specs", item.spec_id or source.spec_id)
        self.conn.execute(
            """
            INSERT INTO memories(
              id, scope, type, repo_id, file_id, session_id, step_id, spec_id,
              content_hash, content_preview_redacted, reported_confidence, sensitivity, source,
              expires_at, last_seen_at, raw_attrs_json, provider, provider_memory_id,
              provider_status, validation_status, source_metadata_json, created_at, updated_at
            ) VALUES (?, ?, ?, NULLIF(?, ''), NULLIF(?, ''), NULLIF(?, ''), NULLIF(?, ''), NULLIF(?, ''),
              ?, ?, ?, ?, ?, NULLIF(?, ''), ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
              scope = excluded.scope,
              type = excluded.type,
              repo_id = excluded.repo_id,
              file_id = excluded.file_id,
              session_id = excluded.session_id,
              step_id = excluded.step_id,
              spec_id = excluded.spec_id,
              content_hash = excluded.content_hash,
              content_preview_redacted = excluded.content_preview_redacted,
              reported_confidence = excluded.reported_confidence,
              sensitivity = excluded.sensitivity,
              source = excluded.source,
              expires_at = excluded.expires_at,
              last_seen_at = excluded.last_seen_at,
              raw_attrs_json = excluded.raw_attrs_json,
              provider = excluded.provider,
              provider_memory_id = excluded.provider_memory_id,
              provider_status = excluded.provider_status,
              validation_status = excluded.validation_status,
              validated_at = CASE
                WHEN excluded.validation_status = 'validated' THEN COALESCE(memories.validated_at, excluded.updated_at)
                ELSE NULL
              END,
              validation_error = NULL,
              stale_reason = NULL,
              source_metadata_json = excluded.source_metadata_json,
              updated_at = excluded.updated_at
            """,
            (
                memory_id,
                item.scope,
                item.type,
                repo_id,
                file_id,
                session_id,
                step_id,
                spec_id,
                content_hash,
                item.content[:1000],
                item.reported_confidence,
                item.sensitivity,
                source.source_kind,
                item.expires_at,
                timestamp,
                json.dumps(raw_attrs, sort_keys=True),
                item.provider or self.name,
                memory_id,
                "stored",
                "validated" if source.manual_note else "unvalidated",
                json.dumps(source_payload, sort_keys=True),
                timestamp,
                timestamp,
            ),
        )
        self._upsert_fts(
            memory_id,
            content=item.content,
            type=item.type,
            scope=item.scope,
            source=source.source_kind,
            path=source.path,
        )
        self.conn.commit()
        return self.inspect(memory_id) or {"id": memory_id}

    def list(self, *, path: str = "", filters: dict | None = None, limit: int = 100) -> list[dict]:
        previous = self.conn.row_factory
        self.conn.row_factory = sqlite3.Row
        try:
            path_clause, path_params = _path_scope_clause(self.conn, path)
            filter_clause, filter_params = _filter_clause(filters)
            rows = self.conn.execute(
                f"""
                SELECT m.*
                FROM memories m
                WHERE 1 = 1
                  {path_clause}
                  {filter_clause}
                ORDER BY COALESCE(last_seen_at, updated_at, created_at) DESC, id ASC
                LIMIT ?
                """,
                [*path_params, *filter_params, limit],
            ).fetchall()
            return [_row_to_dict(row) for row in rows]
        finally:
            self.conn.row_factory = previous

    def search(
        self,
        query: str,
        *,
        path: str = "",
        filters: dict | None = None,
        limit: int = 20,
    ) -> list[MemorySearchResult]:
        use_fts = self.maintain_search_index
        if use_fts:
            if self.conn.in_transaction:
                # Guidance pins a read snapshot. Lazy index maintenance must
                # neither upgrade it to a writer nor commit the caller's reads.
                use_fts = self.conn.execute("SELECT 1 FROM memory_fts LIMIT 1").fetchone() is not None
            else:
                self.rebuild_fts_if_empty()
        previous = self.conn.row_factory
        self.conn.row_factory = sqlite3.Row
        try:
            path_clause, path_params = _path_scope_clause(self.conn, path)
            filter_clause, filter_params = _filter_clause(filters)
            if not (filters or {}).get("validation_status"):
                filter_clause += " AND m.validation_status <> 'needs_review'"
            rows = None
            if use_fts:
                try:
                    rows = self.conn.execute(
                        f"""
                        SELECT m.*, bm25(memory_fts) AS score
                        FROM memory_fts
                        JOIN memories m ON m.id = memory_fts.memory_id
                        WHERE memory_fts MATCH ?
                          {path_clause}
                          {filter_clause}
                        ORDER BY score ASC
                        LIMIT ?
                        """,
                        [query, *path_params, *filter_params, limit],
                    ).fetchall()
                except sqlite3.OperationalError:
                    rows = None
            if rows is None:
                like = f"%{query}%"
                rows = self.conn.execute(
                    f"""
                    SELECT m.*, 0.0 AS score
                    FROM memories m
                    WHERE (
                      content_preview_redacted LIKE ?
                      OR type LIKE ?
                      OR source LIKE ?
                      OR json_extract(raw_attrs_json, '$.path') LIKE ?
                    )
                      {path_clause}
                      {filter_clause}
                    ORDER BY COALESCE(last_seen_at, updated_at, created_at) DESC
                    LIMIT ?
                    """,
                    [like, like, like, like, *path_params, *filter_params, limit],
                ).fetchall()
            return [
                MemorySearchResult(
                    item=_row_to_dict(row),
                    score=float(row["score"] or 0),
                    provider=self.name,
                )
                for row in rows
            ]
        finally:
            self.conn.row_factory = previous

    def inspect(self, memory_id: str) -> dict | None:
        previous = self.conn.row_factory
        self.conn.row_factory = sqlite3.Row
        try:
            row = self.conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
            return _row_to_dict(row) if row else None
        finally:
            self.conn.row_factory = previous

    def forget(self, memory_id: str) -> bool:
        self.conn.execute("DELETE FROM memory_fts WHERE memory_id = ?", (memory_id,))
        cursor = self.conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        self.conn.commit()
        return cursor.rowcount > 0

    def validate(self, memory_id: str, *, persist_unchanged: bool = True) -> MemoryValidationResult:
        memory = self.inspect(memory_id)
        if not memory:
            return MemoryValidationResult(memory_id, "missing", error="Memory not found")
        if memory.get("stale_reason") == "ambiguous_candidate_scope":
            return MemoryValidationResult(
                memory_id, "needs_review", stale_reason="ambiguous_candidate_scope",
                error="Regenerate and review scoped evidence before reusing this memory",
            )
        result = self.check_source(memory)
        stale_reason = result.stale_reason
        status = result.status
        if (not persist_unchanged and memory.get('validated_at')
                and memory.get('validation_status') == status
                and (memory.get('stale_reason') or '') == (stale_reason or '')
                and memory.get('validation_error') is None):
            return result
        timestamp = utc_now()
        self.conn.execute(
            """
            UPDATE memories
            SET validation_status = ?,
                validated_at = ?,
                validation_error = NULL,
                stale_reason = NULLIF(?, ''),
                updated_at = ?
            WHERE id = ?
            """,
            (status, timestamp, stale_reason, timestamp, memory_id),
        )
        self.conn.commit()
        return MemoryValidationResult(memory_id, status, stale_reason=stale_reason)

    def check_source(self, memory: dict) -> MemoryValidationResult:
        """Check freshness without writes, including when called by read-only recall."""
        memory_id = str(memory.get("id") or "")
        source = memory.get("source_metadata") or {}
        raw = memory.get("raw_attrs") or {}
        reason = ""
        path = str(source.get("path") or raw.get("path") or "")
        if memory.get('source') == 'repository_symbol_index':
            from reflect.memory.repository_symbols import _read_source

            try:
                _, text = _read_source(Path(str(source.get('workspace_root') or '')), Path(path))
                actual = hashlib.sha256(text.encode('utf-8')).hexdigest()
            except (OSError, UnicodeError, ValueError, TypeError, NotImplementedError):
                reason = 'source_path_unreadable'
            else:
                expected = memory.get('content_hash') or source.get('content_hash')
                if not expected:
                    reason = 'source_hash_missing'
                elif actual != expected:
                    reason = 'source_hash_changed'
        elif path and not source.get("manual_note") and source.get("source_kind") != "manual":
            source_path = Path(path).expanduser().resolve()
            workspace = str(source.get("workspace_root") or "")
            if workspace and memory.get("scope") != "user" and not source_path.is_relative_to(Path(workspace).expanduser().resolve()):
                reason = "source_outside_scope"
            elif not source_path.is_file():
                reason = "source_path_missing"
            else:
                try:
                    actual = hashlib.sha256(source_path.read_text(encoding="utf-8").encode("utf-8")).hexdigest()
                except (OSError, UnicodeDecodeError):
                    reason = "source_path_unreadable"
                else:
                    expected = memory.get("content_hash") or source.get("content_hash")
                    if not expected:
                        reason = "source_hash_missing"
                    elif actual != expected:
                        reason = "source_hash_changed"
        expires_at = str(memory.get("expires_at") or "")
        if expires_at:
            try:
                expires = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
                if expires.tzinfo is None:
                    expires = expires.replace(tzinfo=UTC)
                if expires < datetime.now(tz=UTC):
                    reason = "expired"
            except ValueError:
                reason = "invalid_expiry"
        source_session = source.get("session_id")
        if source_session and not self.conn.execute("SELECT 1 FROM sessions WHERE id = ?", (source_session,)).fetchone():
            reason = "source_session_missing"
        if reason:
            return MemoryValidationResult(memory_id, "stale", stale_reason=reason)
        if memory.get("stale_reason") == "ambiguous_candidate_scope":
            return MemoryValidationResult(memory_id, "needs_review", stale_reason="ambiguous_candidate_scope")
        if memory.get("source") == "graph_candidate":
            return MemoryValidationResult(memory_id, "needs_review", stale_reason="generated_recommendation")
        if not path and not source.get("manual_note") and source.get("source_kind") != "manual":
            return MemoryValidationResult(memory_id, "unvalidated", stale_reason="source_not_locally_verifiable")
        return MemoryValidationResult(memory_id, "validated")

    def validate_sources(self) -> dict[str, int]:
        """Check every source; persist transitions without invalidating quiet snapshots."""
        counts: dict[str, int] = {}
        for (memory_id,) in self.conn.execute("SELECT id FROM memories").fetchall():
            result = self.validate(str(memory_id), persist_unchanged=False)
            counts[result.status] = counts.get(result.status, 0) + 1
        return counts

    def _existing_id(self, table: str, value: str) -> str:
        if not value:
            return ""
        row = self.conn.execute(f"SELECT 1 FROM {table} WHERE id = ? LIMIT 1", (value,)).fetchone()
        return value if row else ""

    def _upsert_fts(
        self,
        memory_id: str,
        *,
        content: str,
        type: str,
        scope: str,
        source: str,
        path: str,
    ) -> None:
        self.conn.execute("DELETE FROM memory_fts WHERE memory_id = ?", (memory_id,))
        self.conn.execute(
            """
            INSERT INTO memory_fts(memory_id, content, type, scope, source, path)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (memory_id, content, type, scope, source, path),
        )

    def rebuild_fts_if_empty(self) -> None:
        count = self.conn.execute("SELECT COUNT(*) FROM memory_fts").fetchone()[0]
        if count:
            return
        rows = self.conn.execute(
            """
            SELECT id, content_preview_redacted, type, scope, source, raw_attrs_json, source_metadata_json
            FROM memories
            """
        ).fetchall()
        for row in rows:
            raw_attrs = _json_dict(row[5])
            source_metadata = _json_dict(row[6])
            path = str(source_metadata.get("path") or raw_attrs.get("path") or "")
            self._upsert_fts(
                str(row[0]),
                content=str(row[1] or ""),
                type=str(row[2] or ""),
                scope=str(row[3] or ""),
                source=str(row[4] or ""),
                path=path,
            )
        self.conn.commit()
