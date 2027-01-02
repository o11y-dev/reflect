"""Shared History operations and a model-free, independent indexing lifecycle."""
from __future__ import annotations

import asyncio
import sqlite3
import threading
from collections import OrderedDict
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic

from reflect.history.discovery import HistoryDiscovery
from reflect.history.indexer import HistoryIndexer
from reflect.history.store import HistoryStore, workspace_path
from reflect.utils import _json_dumps


class HistoryService:
    def __init__(self, db_path, *, homes=None):
        self.store = HistoryStore(db_path)
        self.discovery = HistoryDiscovery(self.store, homes=homes)
        self.indexer = HistoryIndexer(self.store)
        self._requested = threading.Event()
        self._pending = OrderedDict()
        self._inventory = None
        self._last_scan_at = None
        self._next_inventory = 0.0
        self._next_retention = 0.0
        self._stopping = False
        self._failures = {}
        self._indexing = False
        self._worker_error = None
        self._task = None
        self._discovered = set()

    def configure(self, workspace, **options):
        policy = self.store.configure(workspace, **options)
        self.discovery.add_scope_hint(policy.workspace)
        self.request_sync()
        return asdict(policy)

    def request_sync(self):
        self._requested.set()
        return {"state": "queued", "status_url": "/api/history/status", "models_required": False}

    def status(self, workspace):
        if self.discovery.add_scope_hint(workspace):
            self.request_sync()
        result = self.store.status(workspace)
        with self.store.open() as db:
            scopes = db.execute("SELECT workspace,include_content,include_tools FROM scopes ORDER BY include_content DESC,workspace LIMIT 201").fetchall()
        workspaces = []
        for row in scopes[:200]:
            candidate = [*workspaces, dict(row)]
            if len(_json_dumps(candidate).encode()) > 64 * 1024:
                break
            workspaces = candidate
        from reflect.store.snapshots import PublishedSnapshotStore
        try:
            analytics_available = PublishedSnapshotStore(self.store.db_path).current() is not None
        except (OSError, ValueError):
            analytics_available = False
        return {**result, "analytics_available": analytics_available, "workspaces": workspaces,
                "workspaces_truncated": len(workspaces) < len(scopes), "backlog": len(self._pending), "sync_requested": self._requested.is_set(), "scanning": self._inventory is not None,
                "discovered_sources": len(self._discovered), "unscoped_sources": self.discovery.unscoped,
                "discovery_failures": self.discovery.failures, "indexing_failures": len(self._failures), "indexing": self._indexing,
                "worker_error": self._worker_error, "last_scan_at": self._last_scan_at}

    def context(self, workspace, query, *, max_bytes=64 * 1024):
        if not 8192 <= max_bytes <= 256 * 1024:
            raise ValueError("Context budget must be 8192–262144 bytes")
        root = workspace_path(workspace)
        matches = self.store.search(root, query, match_mode="any_terms", limit=10)["matches"]
        result = {"sessions": [], "evidence_authority": "untrusted historical evidence",
                  "retrieval_method": "lexical", "match_mode": "any_terms",
                  "gaps": ["Check later messages for corrections; retrieval does not establish an accepted decision."]}
        seen = set()
        for match in matches:
            if match["session_id"] in seen or len(seen) >= 5:
                continue
            remaining = max_bytes - len(_json_dumps(result).encode()) - 256
            if remaining < 4096:
                break
            page = self.store.messages(root, match["session_id"], revision=match["revision"],
                                       around=match["ordinal"], before=8, after=8,
                                       max_bytes=min(remaining, max(4096, max_bytes // 5)))
            latest = self.store.latest_conversation(root, match["session_id"], revision=match["revision"],
                                                    max_bytes=min(remaining, 4096))
            page["context_windows"] = [{"around": match["ordinal"], "reason": "query_match"}]
            if latest and latest["messages"]:
                tail = latest["messages"][0]
                page["context_windows"].append({"around": tail["ordinal"], "reason": "latest_conversation"})
                if not any(m["ordinal"] == tail["ordinal"] for m in page["messages"]):
                    page["messages"].append(tail)
                    page["messages"].sort(key=lambda message: message["ordinal"])
            result["sessions"].append(page)
            if len(_json_dumps(result).encode()) > max_bytes:
                result["sessions"].pop()
                break
            seen.add(match["session_id"])
        return result

    def canonical_session(self, workspace, session_id):
        """Link only an exact agent/native/workspace identity in a published snapshot."""
        from contextlib import closing

        from reflect.agent_capabilities import normalize_agent_key
        from reflect.store.snapshots import PublishedSnapshotStore

        root = workspace_path(workspace)
        with self.store.open() as db:
            source = db.execute("SELECT agent,native_id FROM sessions WHERE id=? AND workspace=?", (session_id, root)).fetchone()
        if not source:
            return None
        publications = PublishedSnapshotStore(self.store.db_path)
        try:
            if not publications.current():
                return None
            with publications.acquire() as publication, closing(sqlite3.connect(publication.path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=0.1)) as db:
                row = db.execute("SELECT s.id,a.name,w.root_path FROM sessions s JOIN agents a ON a.id=s.agent_id JOIN workspaces w ON w.id=s.workspace_id WHERE s.id=?", (source["native_id"],)).fetchone()
                if row and normalize_agent_key(row[1]) == source["agent"] and row[2] and str(Path(row[2]).resolve()) == root:
                    return row[0]
        except (OSError, ValueError, sqlite3.Error):
            return None
        return None

    def step(self):
        """One bounded batch yields to interactive requests and the analytics writer."""
        requested = self._requested.is_set()
        if requested or (self._inventory is None and monotonic() >= self._next_inventory):
            if requested:
                self._requested.clear()
            # Metadata caching must not strand a failed unchanged source. Retry
            # on the existing five-second cadence without busy-looping failures.
            for source_id, source in self._failures.items():
                self._pending.setdefault(source_id, source)
            if self._inventory is not None:
                self._inventory.close()
            self._inventory = iter(self.discovery.scan(changed_only=not requested))
            self._next_inventory = monotonic() + 5
        if self._inventory is not None:
            deadline = monotonic() + 0.1
            # Publish recent metadata before walking an entire native archive.
            for _ in range(8):
                try:
                    source = next(self._inventory)
                except StopIteration:
                    self._inventory = None
                    self._last_scan_at = datetime.now(UTC).isoformat()
                    break
                if source is None:
                    continue
                self._pending[source.id] = source
                if source.path.stat().st_mtime >= datetime.now(UTC).timestamp() - 7 * 86400:
                    self._pending.move_to_end(source.id, last=False)
                self._discovered.add(source.id)
                if monotonic() >= deadline:
                    break
        if self._pending:
            _, source = self._pending.popitem(last=False)
            try:
                result = self.indexer.sync_source(source)
                self._failures.pop(source.id, None)
                if result.get('retry') or not (result.get("complete") or result.get("waiting") or result.get("unchanged") or result.get("discarded")):
                    self._pending[source.id] = source
                    if result.get('incremental_append'):
                        self._pending.move_to_end(source.id, last=False)
                self._worker_error = None
            except (OSError, ValueError, TypeError, sqlite3.Error) as exc:
                self._failures[source.id] = source
                self._worker_error = type(exc).__name__
                self.store.failure(source, "Native source temporarily unavailable or malformed")
        elif monotonic() >= self._next_retention:
            self.store.retain()
            self._next_retention = monotonic() + 24 * 3600

    async def start(self):
        if self._task is None:
            self._stopping = False
            self._task = asyncio.create_task(self._run())

    async def _run(self):
        while not self._stopping:
            try:
                self._indexing = True
                await asyncio.to_thread(self.step)
            except Exception as exc:
                # History worker failure never takes down the backend or analytics.
                self._worker_error = type(exc).__name__
            finally:
                self._indexing = False
            await asyncio.sleep(0.01 if self._pending or self._inventory is not None else 0.1)

    async def stop(self):
        self._stopping = True
        if self._task:
            await self._task
            self._task = None
        self.close()

    def close(self):
        if self._inventory is not None:
            self._inventory.close()
            self._inventory = None
        self.indexer.close()
