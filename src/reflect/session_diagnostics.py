"""Compare native day evidence with the published default Sessions navigation."""

from __future__ import annotations

import sqlite3
from collections import Counter
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

from reflect.config import analysis_window_days
from reflect.native_session_titles import cursor_chat_metadata
from reflect.parsing import _configured_agent_home, _parse_timestamp_to_ns
from reflect.store.snapshots import PublishedSnapshotStore
from reflect.utils import _json_dumps, _json_loads, _load_json_lines
from reflect.views.sessions import list_sessions, select_session_scope, session_navigation_parents

DAY_EVIDENCE = {
    "codex": "Codex rollout creation and thread creation/latest update. Intermediate historical activity can be absent.",
    "cursor": "Cursor chat creation/latest update and timestamped transcript messages. Undated transcripts cannot establish a day.",
}


@dataclass
class NativeSession:
    created_ms: int | None = None
    first_seen_ms: int | None = None
    day_activity_ms: int | None = None
    sources: set[str] = field(default_factory=set)


class NativeDay:
    def __init__(self, day: date):
        self.start = datetime.combine(day, time.min).astimezone()
        self.end = datetime.combine(day + timedelta(days=1), time.min).astimezone()
        self.start_ms = int(self.start.timestamp() * 1000)
        self.end_ms = int(self.end.timestamp() * 1000)
        self.records: dict[str, NativeSession] = {}
        self.warnings: list[str] = []

    def observe(self, sid: str, source: str, stamp_ms: object, *, created: bool = False) -> None:
        if not isinstance(sid, str) or not sid:
            return
        record = self.records.setdefault(sid, NativeSession())
        if type(stamp_ms) is not int or stamp_ms <= 0:
            return
        record.first_seen_ms = min(record.first_seen_ms or stamp_ms, stamp_ms)
        if created:
            record.created_ms = min(record.created_ms or stamp_ms, stamp_ms)
        if self.start_ms <= stamp_ms < self.end_ms:
            record.day_activity_ms = max(record.day_activity_ms or stamp_ms, stamp_ms)
            record.sources.add(source)


def _codex_day(home: Path, day: NativeDay) -> None:
    path = home / "state_5.sqlite"
    if path.is_file():
        try:
            uri = path.resolve().as_uri() + "?mode=ro"
            if not path.with_name(path.name + "-wal").exists():
                uri += "&immutable=1"
            with closing(sqlite3.connect(uri, uri=True)) as conn:
                columns = {row[1] for row in conn.execute("PRAGMA table_info(threads)")}
                def timestamp(column: str) -> str:
                    if column + "_ms" in columns:
                        return f"COALESCE(NULLIF({column}_ms, 0), {column} * 1000)"
                    return f"{column} * 1000"
                rows = conn.execute(f"SELECT id, {timestamp('created_at')}, {timestamp('updated_at')} FROM threads")
                for sid, created, updated in rows:
                    day.observe(sid, "threads.created_at", created, created=True)
                    day.observe(sid, "threads.updated_at", updated)
        except sqlite3.Error as exc:
            day.warnings.append(f"Could not read Codex threads: {exc}")
    else:
        day.warnings.append("Codex thread database unavailable. Resumed threads require update metadata.")

    root = home / "sessions"
    if not root.is_dir():
        day.warnings.append("Codex rollout directory unavailable.")
        return
    # Rollouts are sharded by date. Include adjacent shards for timezone boundaries.
    failures = 0
    for delta in (-1, 0, 1):
        shard = (day.start.date() + timedelta(days=delta)).strftime("%Y/%m/%d")
        for path in (root / shard).glob("*.jsonl"):
            try:
                with path.open("rb") as stream:
                    header = _json_loads(stream.readline(1024 * 1024))
                if not isinstance(header, dict) or header.get("type") != "session_meta":
                    raise ValueError("Missing rollout header")
                meta = header["payload"]
                stamp = _parse_timestamp_to_ns(meta.get("timestamp") or header.get("timestamp"))
                day.observe(meta["id"], "rollout.session_meta", stamp // 1_000_000, created=True)
            except (AttributeError, KeyError, TypeError, ValueError, OSError):
                failures += 1
    if failures:
        day.warnings.append(f"Could not read {failures} rollout headers in the inspected date shards.")


def _cursor_day(home: Path, day: NativeDay) -> None:
    chats, projects = home / "chats", home / "projects"
    if not chats.is_dir():
        day.warnings.append("Cursor chats directory unavailable.")
    for directory in chats.glob("*/*"):
        if not directory.is_dir():
            continue
        day.records.setdefault(directory.name, NativeSession())
        for _, created, updated in cursor_chat_metadata(directory):
            day.observe(directory.name, "chat.created_at", created, created=True)
            day.observe(directory.name, "chat.updated_at", updated)
    if not projects.is_dir():
        day.warnings.append("Cursor project transcripts directory unavailable.")
    failures = 0
    for path in projects.glob("**/agent-transcripts/**/*.jsonl"):
        day.records.setdefault(path.stem, NativeSession())
        try:
            for row in _load_json_lines(path):
                if row.get("role") in ("user", "assistant") and row.get("timestamp"):
                    stamp = _parse_timestamp_to_ns(row["timestamp"])
                    day.observe(path.stem, "transcript.timestamp", stamp // 1_000_000)
        except (OSError, ValueError):
            failures += 1
    if failures:
        day.warnings.append(f"Could not read {failures} Cursor transcripts.")


def _timestamp(ms: int | None) -> str | None:
    return datetime.fromtimestamp(ms / 1000, UTC).isoformat() if ms is not None else None


@contextmanager
def _published_read(store: PublishedSnapshotStore):
    # Immutable generations stay readable through their open SQLite descriptor.
    # Retry a manifest switch if garbage collection wins the race to open it.
    publication = store.current()
    for attempt in range(2):
        if publication is None:
            yield None, None
            return
        try:
            conn = sqlite3.connect(publication.path.as_uri() + "?mode=ro&immutable=1", uri=True)
        except sqlite3.OperationalError:
            current = store.current()
            if attempt or current == publication:
                raise
            publication = current
        else:
            with closing(conn):
                yield publication, conn
            return


class SessionDiagnosticError(Exception):
    """An expected failure reading local session evidence."""


def diagnose_sessions(db_path: Path, agent: str, day: date, *, now: datetime | None = None) -> dict:
    try:
        return _session_report(db_path, agent, day, now=now)
    except (OSError, sqlite3.Error, ValueError, KeyError) as exc:
        raise SessionDiagnosticError(f"Could not inspect session evidence: {exc}") from exc


def _session_report(db_path: Path, agent: str, day: date, *, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    days = analysis_window_days()
    inventory = NativeDay(day)
    {"codex": _codex_day, "cursor": _cursor_day}[agent](_configured_agent_home(agent), inventory)
    native = {sid: rec for sid, rec in inventory.records.items() if rec.day_activity_ms is not None}
    report = {
        "agent": agent, "date": day.isoformat(), "day_start": inventory.start.isoformat(),
        "day_end": inventory.end.isoformat(), "day_evidence": DAY_EVIDENCE[agent],
        "native_count": len(native),
        "undated_native_count": sum(rec.first_seen_ms is None for rec in inventory.records.values()),
        "warnings": inventory.warnings, "publication": None, "dashboard": None,
    }
    rows = {}
    for sid, record in sorted(native.items()):
        rows[sid] = {
            "session_id": sid, "created_at": _timestamp(record.created_ms),
            "native_day_activity_at": _timestamp(record.day_activity_ms), "sources": sorted(record.sources),
            "status": "no_publication",
        }
    with _published_read(PublishedSnapshotStore(db_path)) as (publication, conn):
        if publication:
            report["publication"] = {"generation": publication.generation, "completed_at": publication.completed_at}
            published_ms = datetime.fromisoformat(publication.completed_at).timestamp() * 1000
            since = now - timedelta(days=days)
            matching = {row["id"] for row in select_session_scope(
                conn, date_from=since.isoformat(), date_to=now.isoformat(), ids_only=True)}
            page = list_sessions(conn, session_ids=matching, limit=50)
            page_ids = {row.session_id for row in page.rows}
            ancestors = session_navigation_parents(conn, page_ids)
            navigation = {row.session_id: row for row in [*page.rows, *ancestors]}
            parents = {row.parent_session_id for row in navigation.values()}
            stored_agents = dict(conn.execute("""
                SELECT s.id, COALESCE(a.name, sr.agent, 'unknown')
                FROM sessions s LEFT JOIN agents a ON a.id=s.agent_id
                LEFT JOIN session_rollups sr ON sr.session_id=s.id
                WHERE s.id IN (SELECT value FROM json_each(?))
            """, (_json_dumps(sorted(native)),)))
            report["dashboard"] = {
                "range_days": days, "from": since.isoformat(), "to": now.isoformat(), "agents": "all",
                "page_limit": page.limit, "total_matching": page.total, "page_rows": len(page_ids),
                "ancestor_rows": len(ancestors),
            }
            excluded = {sid for sid in native if stored_agents.get(sid) == agent} - matching - navigation.keys()
            eligible = ({row["id"] for row in select_session_scope(conn, agents={agent}, ids_only=True)}
                        if excluded else set())
            for sid, row in rows.items():
                record = native[sid]
                row["day_activity_after_publication"] = record.day_activity_ms > published_ms
                if sid not in stored_agents:
                    if record.created_ms is not None and record.created_ms > published_ms:
                        row["status"] = "created_after_publication"
                    elif record.first_seen_ms is not None and record.first_seen_ms > published_ms:
                        row["status"] = "only_observed_after_publication"
                    else:
                        row["status"] = "missing_from_snapshot"
                elif stored_agents[sid] != agent:
                    row.update(status="agent_mismatch", published_agent=stored_agents[sid])
                elif sid in navigation:
                    entry = navigation[sid]
                    parent = entry.parent_session_id
                    row.update(parent_session_id=parent, navigation_context=sid not in page_ids)
                    if parent and parent != sid and parent in navigation:
                        row["status"] = "nested"
                    elif entry.runtime_only and sid not in parents:
                        row["status"] = "transport_group"
                    else:
                        row["status"] = "visible"
                elif sid in matching:
                    row["status"] = "paginated"
                else:
                    row.update(status="excluded_from_default_scope",
                               reason="outside_activity_window" if sid in eligible else "context_only")
    report["sessions"] = list(rows.values())
    report["counts"] = dict(sorted(Counter(row["status"] for row in rows.values()).items()))
    return report
