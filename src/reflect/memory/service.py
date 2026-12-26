from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from pathlib import Path
from typing import Any

from reflect.context_artifacts import context_artifact_id
from reflect.improvements.models import ImprovementScope
from reflect.improvements.scope import ImprovementScopeResolver, session_scope_predicate
from reflect.memory.models import MemoryItem, MemorySourceMetadata, utc_now
from reflect.memory.registry import MemoryProviderRegistry
from reflect.memory.sqlite_provider import LocalSQLiteMemoryProvider
from reflect.store.instruction_memory import _classify_instruction, discover_instruction_files


class MemoryService:
    def __init__(
        self,
        conn: sqlite3.Connection,
        *,
        maintain_search_index: bool = True,
    ):
        self.conn = conn
        self.local = LocalSQLiteMemoryProvider(
            conn,
            maintain_search_index=maintain_search_index,
        )
        self.registry = MemoryProviderRegistry(self.local)

    def provider_health(self) -> list[dict[str, Any]]:
        return [health.__dict__ for health in self.registry.health()]

    def remember(
        self,
        item: MemoryItem,
        *,
        semantic_domain: str = "reflect_operational",
        provider: str | None = None,
    ) -> dict:
        item.validate_for_write()
        target = provider or self._route_provider(semantic_domain, item)
        if target == "local_sqlite":
            return self.local.remember(item)
        remote = self.registry.get(target)
        try:
            health = remote.health()
            if not health.available:
                raise RuntimeError(health.detail or health.status)
            remote_result = remote.remember(item)
            mirrored = self.local.remember(item)
            self.conn.execute(
                """
                UPDATE memories
                SET provider = ?,
                    provider_memory_id = COALESCE(NULLIF(?, ''), provider_memory_id),
                    provider_status = 'mirrored',
                    validation_error = NULL,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    target,
                    str(remote_result.get("id") or remote_result.get("memory_id") or ""),
                    utc_now(),
                    mirrored["id"],
                ),
            )
            self.conn.commit()
            return self.local.inspect(str(mirrored["id"])) or mirrored
        except Exception as exc:  # noqa: BLE001 - remote adapters must not block local memory
            mirrored = self.local.remember(item)
            self.conn.execute(
                """
                UPDATE memories
                SET provider = ?,
                    provider_status = 'local_fallback',
                    validation_error = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (target, str(exc), utc_now(), mirrored["id"]),
            )
            self.conn.commit()
            return self.local.inspect(str(mirrored["id"])) or mirrored

    def list_memories(
        self,
        *,
        path: Path | None,
        all_memories: bool = False,
        filters: dict | None = None,
        limit: int = 100,
    ) -> list[dict]:
        scoped_path = "" if all_memories else str((path or Path.cwd()).expanduser().resolve())
        return self.local.list(path=scoped_path, filters=filters, limit=limit)

    def search(
        self,
        query: str,
        *,
        path: Path | None,
        filters: dict | None = None,
        provider: str = "local_sqlite",
        limit: int = 20,
    ) -> list[dict]:
        scoped_path = str((path or Path.cwd()).expanduser().resolve()) if path is not None else ""
        results = self.registry.get(provider).search(query, path=scoped_path, filters=filters, limit=limit)
        return [{"score": result.score, "provider": result.provider, **result.item} for result in results]

    def select_context(
        self,
        query: str,
        *,
        path: Path,
        provider: str = "local_sqlite",
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Return semantic matches plus always-applicable project instructions."""

        bounded_limit = max(1, min(limit, 20))
        matches = self.search(
            query,
            path=path,
            provider=provider,
            limit=bounded_limit,
        )
        if provider != "local_sqlite":
            return matches
        from reflect.memory.repository_symbols import SOURCE_KIND, RepositorySymbolMemoryAdapter

        matches = [row for row in matches if row.get("source") != SOURCE_KIND]
        matches = RepositorySymbolMemoryAdapter(self.conn).recall(
            query, path=path, limit=bounded_limit,
        ) + matches
        applicable = [
            {"score": 0.0, "provider": "local_sqlite", **row}
            for row in self.local.list(
                path=str(path.expanduser().resolve()),
                filters={"validated": True},
                limit=50,
            )
            if _project_instruction_applies(row, path)
        ]
        merged: list[dict[str, Any]] = []
        seen: set[str] = set()
        for row in [*applicable, *matches]:
            source = row.get("source_metadata") or {}
            if (
                source.get("source_kind") == "filesystem_instruction_scan"
                and row.get("scope") in {"project", "project_local"}
                and not _project_instruction_applies(row, path)
            ):
                continue
            memory_id = str(row.get("id") or row.get("memory_id") or "")
            if not memory_id or memory_id in seen:
                continue
            seen.add(memory_id)
            merged.append(row)
            if len(merged) >= bounded_limit:
                break
        selected: list[dict[str, Any]] = []
        for row in merged:
            provider_name = str(row.get("provider") or provider)
            if provider_name == "local_sqlite":
                fresh = self.local.check_source(row)
                row = {**row, "validation_status": fresh.status, "stale_reason": fresh.stale_reason}
            content, source, truncated, status = _context_content(
                row,
                provider=provider_name,
                requested_path=path,
            )
            selected.append(
                {
                    **row,
                    "validation_status": status,
                    "context_content": content,
                    "context_content_source": source,
                    "context_content_truncated": truncated,
                }
            )
        return selected

    def sync_path(self, path: Path, *, home_root: Path | None = None) -> dict[str, int]:
        workspace_root = path.expanduser().resolve()
        files = discover_instruction_files(workspace_root, home_root=home_root or Path.home())
        inserted = 0
        updated = 0
        for source_path in files:
            try:
                text = source_path.read_text(encoding="utf-8")
                stat = source_path.stat()
            except (OSError, UnicodeDecodeError):
                continue
            kind, scope = _classify_instruction(source_path, workspace_root, home_root=home_root or Path.home())
            content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
            memory_id = context_artifact_id(source_path)
            existed = self.local.inspect(memory_id) is not None
            attrs = {
                "path": str(source_path),
                "name": source_path.name,
                "kind": kind,
                "scope": scope,
                "workspace_root": str(workspace_root),
                "size": stat.st_size,
            }
            source = MemorySourceMetadata.from_path(
                source_path,
                workspace_root=workspace_root,
                source_kind="filesystem_instruction_scan",
                content_hash=content_hash,
                attrs=attrs,
            )
            self.remember(
                MemoryItem(
                    id=memory_id,
                    content=_redacted_preview(source_path, text),
                    type=kind,
                    scope=scope,
                    source_metadata=source,
                    sensitivity="private" if scope == "user" else "unknown",
                ),
                semantic_domain="reflect_operational",
                provider="local_sqlite",
            )
            if existed:
                updated += 1
            else:
                inserted += 1
        return {"discovered": len(files), "inserted": inserted, "updated": updated}

    def inspect(self, memory_id: str) -> dict | None:
        return self.local.inspect(memory_id)

    def forget(self, memory_id: str) -> bool:
        return self.local.forget(memory_id)

    def validate(self, memory_id: str) -> dict:
        return self.local.validate(memory_id).__dict__

    def candidates(self, *, path: Path | None = None, session_id: str = "", limit: int = 50, generate: bool = True) -> list[dict]:
        scope = ImprovementScopeResolver(self.conn).path(path)
        if not scope.matched:
            return []
        predicate, params = session_scope_predicate(scope)
        if session_id and not self.conn.execute(
            f"SELECT 1 FROM sessions s WHERE s.id = ? AND {predicate}",
            [session_id, *params],
        ).fetchone():
            return []
        limit = max(1, min(limit, 100))
        if generate:
            self._generate_candidates(scope=scope, session_id=session_id, limit=limit)
        rows = self.conn.execute(
            """
            SELECT id, scope, type, content_preview_redacted, rule_score,
                   source_metadata_json, evidence_json, status, promoted_memory_id,
                   scope_kind, scope_id
            FROM memory_candidates
            WHERE status = 'candidate' AND scope_kind = ? AND scope_id = ?
              AND (? = '' OR EXISTS (
                SELECT 1 FROM json_each(evidence_json, '$.session_ids') WHERE value = ?
              ))
            ORDER BY rule_score DESC, updated_at DESC, id
            LIMIT ?
            """,
            ("repo" if scope.repo_id else "workspace", scope.repo_id or scope.workspace_id,
             session_id, session_id, limit),
        ).fetchall()
        candidates: list[dict] = []
        for row in rows:
            candidates.append(
                {
                    "id": row[0],
                    "scope": row[1],
                    "type": row[2],
                    "content": row[3],
                    "rule_score": row[4],
                    "score_basis": "uncalibrated_rule_weight",
                    "source_metadata": _loads(row[5]),
                    "evidence": _loads(row[6]),
                    "status": row[7],
                    "promoted_memory_id": row[8] or "",
                    "scope_kind": row[9],
                    "scope_id": row[10],
                }
            )
        return candidates

    def promote_candidate(self, candidate_id: str) -> dict:
        row = self.conn.execute(
            """
            SELECT id, scope, type, content_preview_redacted, rule_score,
                   source_metadata_json, evidence_json, status, promoted_memory_id
            FROM memory_candidates
            WHERE id = ?
            """,
            (candidate_id,),
        ).fetchone()
        if not row:
            raise KeyError(f"Memory candidate not found: {candidate_id}")
        if row[7] == "invalidated":
            raise ValueError("Candidate scope is unverified; regenerate candidates for the repository")
        if row[7] == "promoted":
            remembered = self.local.inspect(str(row[8]))
            if remembered is None:
                raise ValueError("Promoted memory no longer exists")
            return remembered
        source_payload = _loads(row[5])
        source = MemorySourceMetadata(
            source_kind=str(source_payload.get("source_kind") or "graph_candidate"),
            source_ref=str(source_payload.get("source_ref") or candidate_id),
            path=str(source_payload.get("path") or ""),
            workspace_root=str(source_payload.get("workspace_root") or ""),
            session_id=str(source_payload.get("session_id") or ""),
            repo_id=str(source_payload.get("repo_id") or ""),
            attrs={**source_payload, "candidate_rule_score": row[4]},
        )
        remembered = self.remember(
            MemoryItem(
                content=str(row[3]),
                type=str(row[2]),
                scope=str(row[1]),
                source_metadata=source,
            ),
            semantic_domain="reflect_operational",
            provider="local_sqlite",
        )
        self.conn.execute(
            """
            UPDATE memory_candidates
            SET status = 'promoted', promoted_memory_id = ?, updated_at = ?
            WHERE id = ?
            """,
            (remembered["id"], utc_now(), candidate_id),
        )
        self.conn.commit()
        return remembered

    def _route_provider(self, semantic_domain: str, item: MemoryItem) -> str:
        if semantic_domain == "generic_agent_session" and _env_enabled(
            "REFLECT_OMEGA_MEMORY_ENABLED"
        ):
            return "omega"
        if semantic_domain == "generic_agent_session" and os.environ.get("AGENTMEMORY_URL"):
            return "agentmemory"
        if semantic_domain == "generic_agent_session" and (
            os.environ.get("LITELLM_MEMORY_URL") or os.environ.get("REFLECT_LITELLM_MEMORY_URL")
        ):
            return "litellm"
        if semantic_domain == "generic_agent_session" and os.environ.get("MEMORYPALACE_URL"):
            return "memorypalace"
        return "local_sqlite"

    def _generate_candidates(self, *, scope: ImprovementScope, session_id: str, limit: int) -> None:
        timestamp = utc_now()
        predicate, scope_params = session_scope_predicate(scope)
        rows = self.conn.execute(
            f"""
            SELECT
              ge.kind,
              tn.kind,
              tn.label,
              CASE WHEN ge.kind = 'addressed_spec' THEN tn.id ELSE tn.label END AS target_identity,
              COUNT(*) AS occurrences,
              COUNT(DISTINCT ge.session_id) AS session_support,
              GROUP_CONCAT(DISTINCT ge.session_id) AS session_ids
            FROM graph_edges ge
            JOIN sessions s ON s.id = ge.session_id
            JOIN graph_nodes tn ON tn.id = ge.target_node_id
            WHERE ge.kind IN ('used_skill', 'touched_folder', 'addressed_spec')
              AND {predicate}
              AND NULLIF(trim(tn.label), '') IS NOT NULL
              AND (ge.kind <> 'touched_folder' OR (tn.label NOT LIKE '/%' AND tn.label NOT IN ('.', '/')))
            GROUP BY ge.kind, tn.kind, tn.label, target_identity
            HAVING COUNT(DISTINCT ge.session_id) >= CASE WHEN ? <> '' THEN 1 ELSE 2 END
              AND (? = '' OR SUM(ge.session_id = ?) > 0)
            ORDER BY session_support DESC, occurrences DESC, target_identity
            LIMIT ?
            """,
            [*scope_params, session_id, session_id, session_id, limit],
        ).fetchall()
        scope_kind = "repo" if scope.repo_id else "workspace"
        scope_id = scope.repo_id or scope.workspace_id
        for row in rows:
            edge_kind, node_kind, label, target_identity, occurrences, support, session_ids_csv = row
            observation = {"touched_folder": "Work touched folder", "used_skill": "Skill observed",
                           "addressed_spec": "Task contract addressed"}[edge_kind]
            content = f"{observation}: {label} in {support} session(s) in this {scope_kind}."
            identity = json.dumps(
                {
                    "edge_kind": edge_kind,
                    "target_kind": node_kind,
                    "target_identity": target_identity,
                    "scope_kind": scope_kind,
                    "scope_id": scope_id,
                },
                sort_keys=True,
            )
            candidate_id = f"candidate_{hashlib.sha1(identity.encode('utf-8')).hexdigest()}"
            source_metadata = {
                "source_kind": "graph_candidate",
                "source_ref": candidate_id,
                "scope_kind": scope_kind,
                "scope_id": scope_id,
                "repo_id": scope.repo_id or "",
            }
            evidence = {
                "edge_kind": edge_kind,
                "target_kind": node_kind,
                "target_label": label,
                "occurrences": int(occurrences or 0),
                "session_support": int(support or 0),
                "session_ids": sorted(sid for sid in str(session_ids_csv or "").split(",") if sid),
            }
            self.conn.execute(
                """
                INSERT INTO memory_candidates(
                  id, scope, type, content_preview_redacted, rule_score,
                  source_metadata_json, evidence_json, status, created_at, updated_at,
                  scope_kind, scope_id
                ) VALUES (?, 'project', 'graph_pattern', ?, ?, ?, ?, 'candidate', ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                  content_preview_redacted = excluded.content_preview_redacted,
                  rule_score = excluded.rule_score,
                  evidence_json = excluded.evidence_json,
                  updated_at = excluded.updated_at
                """,
                (
                    candidate_id,
                    content,
                    min(0.95, 0.5 + (float(support or 0) * 0.1)),
                    json.dumps(source_metadata, sort_keys=True),
                    json.dumps(evidence, sort_keys=True),
                    timestamp,
                    timestamp,
                    scope_kind,
                    scope_id,
                ),
            )
        self.conn.commit()


def _project_instruction_applies(row: dict[str, Any], requested_path: Path) -> bool:
    """Only inherit project instructions down their source directory tree."""
    source = row.get("source_metadata") or {}
    if (
        source.get("source_kind") != "filesystem_instruction_scan"
        or row.get("scope") not in {"project", "project_local"}
        or not source.get("path")
    ):
        return False
    source_path = Path(source["path"]).expanduser().resolve()
    root = source_path.parent
    if source_path.name == "copilot-instructions.md" and root.name == ".github":
        root = root.parent
    return requested_path.expanduser().resolve().is_relative_to(root)


def _redacted_preview(path: Path, text: str, *, max_chars: int = 360) -> str:
    try:
        path.relative_to(Path.home())
        return f"[user config: {path.name}]"
    except ValueError:
        cleaned = " ".join(line.strip() for line in text.splitlines() if line.strip())
        return cleaned[:max_chars]


def _context_content(
    row: dict[str, Any],
    *,
    provider: str,
    requested_path: Path,
    max_chars: int = 4_000,
) -> tuple[str, str, bool, str]:
    """Resolve current local instruction text without weakening stored privacy."""

    preview = str(row.get("content_preview_redacted") or row.get("content") or "")
    source = row.get("source_metadata") or {}
    validation_status = str(row.get("validation_status") or "")
    try:
        source_size = int(source.get("size") or 0)
    except (TypeError, ValueError):
        source_size = 0
    preview_truncated = len(preview) > max_chars or source_size > len(preview)
    fallback = (
        preview[:max_chars] if validation_status not in {"stale", "needs_review"} else "",
        "redacted_preview",
        preview_truncated,
        validation_status,
    )
    if (
        provider != "local_sqlite"
        or validation_status != "validated"
        or str(row.get("scope") or "") == "user"
        or str(source.get("source_kind") or "") != "filesystem_instruction_scan"
    ):
        return fallback

    source_path_text = str(source.get("path") or "")
    workspace_root_text = str(source.get("workspace_root") or "")
    expected_hash = str(row.get("content_hash") or source.get("content_hash") or "")
    if not source_path_text or not workspace_root_text or not expected_hash:
        return fallback
    source_path = Path(source_path_text).expanduser().resolve()
    workspace_root = Path(workspace_root_text).expanduser().resolve()
    requested_path = requested_path.expanduser().resolve()
    try:
        source_path.relative_to(workspace_root)
        requested_path.relative_to(workspace_root)
    except ValueError:
        return fallback
    if not source_path.is_file():
        return "", fallback[1], fallback[2], "stale"
    try:
        text = source_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return "", fallback[1], fallback[2], "stale"
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != expected_hash:
        return "", fallback[1], fallback[2], "stale"
    return text[:max_chars], "validated_source_file", len(text) > max_chars, validation_status


def _env_enabled(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _loads(value: object) -> dict[str, Any]:
    if not isinstance(value, str) or not value.strip():
        return {}
    try:
        payload = json.loads(value)
    except json.JSONDecodeError:
        return {}
    return payload if isinstance(payload, dict) else {}
