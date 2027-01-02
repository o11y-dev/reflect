"""Private, revision-aware SQLite/FTS retrieval; never opens the analytics database."""
from __future__ import annotations

import hashlib
import re
import sqlite3
import threading
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from importlib.resources import files
from pathlib import Path
from uuid import uuid4

from reflect.history.models import (
    HistoryFilters,
    HistoryMessage,
    HistoryPolicy,
    HistorySource,
    PolicyChanged,
    StaleRevision,
)
from reflect.utils import _json_dumps, _json_loads, _sanitize_command_display

MAX_MESSAGE_BYTES = 64 * 1024
MAX_RESPONSE_BYTES = 256 * 1024
_SECRET = re.compile(
    r"(?i)(?:\bbearer\s+|(?:token|password|secret|api[_-]?key)[\"'\s]*[:=]\s*[\"']?)[^\s,\"']+|"
    r"\b(?:gh[pousr]_|glpat-|sk-|AKIA|ASIA|xox[baprs]-)[\w-]{8,}|"
    r"(?<![\w.+-])[\w.+-]+@[\w.-]+|(?:https?://)[^/\s]+@|[A-Za-z0-9_+/=-]{40,}"
)
_PRIVATE_PATH = re.compile(r"(?i)/(?:Users|home)/[^/\s]+|[A-Z]:[\\/]+Users[\\/]+[^\\/\s]+")
_SENSITIVE_BLOCK = re.compile(r"-----BEGIN [^\r\n]{0,80}PRIVATE KEY|\b(?:authorization|set-cookie|cookie)\s*:", re.I)


def bounded_text(value: str, limit: int) -> str:
    return value.encode("utf-8", errors="replace")[:limit].decode("utf-8", errors="ignore")


def redact(text: str) -> str:
    if _SENSITIVE_BLOCK.search(text):
        return "[redacted sensitive record]"
    # Remove long identifier runs before the shared command sanitizer. Email
    # matching starts only at a token boundary, avoiding quadratic retries.
    return _PRIVATE_PATH.sub("[private path]", _sanitize_command_display(_SECRET.sub("[redacted]", text)))


def workspace_path(value: str) -> str:
    return str(Path(value).expanduser().resolve())


def source_identity(source: HistorySource) -> str:
    return hashlib.sha256(f"{source.agent}:{source.native_id}:{source.path.resolve()}".encode()).hexdigest()


def retention_key(role, kind, content, tool_name, tool_use_id):
    """Opaque identity of the permitted projection; no expired plaintext is kept."""
    return hashlib.sha256(_json_dumps([role, kind, content, tool_name, tool_use_id]).encode()).hexdigest()


class HistoryStore:
    """Own History schema, consent epochs, atomic publication and bounded reads."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path).expanduser().resolve()
        self.path = self.db_path.with_name(self.db_path.name + ".history.sqlite")
        self.lock = threading.RLock()
        self._initialized = False

    @contextmanager
    def open(self):
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.touch(mode=0o600, exist_ok=True)
            self.path.chmod(0o600)
            db = sqlite3.connect(self.path, timeout=5)
            db.row_factory = sqlite3.Row
            try:
                db.execute("PRAGMA foreign_keys=ON")
                db.execute("PRAGMA secure_delete=ON")
                if not self._initialized:
                    db.create_function('history_retention_key', 5, retention_key, deterministic=True)
                    db.execute("PRAGMA journal_mode=WAL")
                    version = db.execute("PRAGMA user_version").fetchone()[0]
                    migrations = sorted(files("reflect.history").joinpath("migrations").iterdir())
                    for migration in migrations:
                        if migration.name.endswith(".sql"):
                            number = int(migration.name.split("_")[0])
                            if number > version:
                                db.executescript("BEGIN IMMEDIATE;\n" + migration.read_text() +
                                                 f"\nPRAGMA user_version={number};\nCOMMIT;")
                    self._initialized = True
                with db:
                    yield db
            finally:
                db.close()

    @staticmethod
    def _policy(db, workspace):
        row = db.execute("SELECT * FROM scopes WHERE workspace=?", (workspace,)).fetchone()
        return HistoryPolicy(workspace, bool(row["include_content"]), bool(row["include_tools"]), row["retention_days"], row["epoch"]) if row else HistoryPolicy(workspace=workspace)

    def policy(self, workspace: str) -> HistoryPolicy:
        with self.open() as db:
            return self._policy(db, workspace_path(workspace))

    @contextmanager
    def read_snapshot(self, workspace: str):
        """Keep long ticket searches off the writer lock. Reject revoked reads."""
        if not self._initialized:
            with self.open():
                pass
        root = workspace_path(workspace)
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            epoch = self._policy(db, root).epoch
            yield db
            # Release the WAL snapshot before checking the current consent epoch.
            db.rollback()
            if self._policy(db, root).epoch != epoch:
                raise PolicyChanged("History settings changed. Reload the workspace.")

    def configure(self, workspace: str, *, include_content=False, include_tools=False,
                  retention_days=90, expected_epoch: str | None = None) -> HistoryPolicy:
        root = Path(workspace_path(workspace))
        if not 1 <= retention_days <= 3650 or include_tools and not include_content:
            raise ValueError("Choose 1–3650 retention days; tool excerpts also require content consent")
        with self.lock:
            with self.open() as db:
                db.execute("BEGIN IMMEDIATE")
                previous = self._policy(db, str(root))
                known = previous.epoch or db.execute('SELECT 1 FROM scopes WHERE workspace=?', (str(root),)).fetchone()
                if not (known and not include_content) and (not root.is_dir() or root in (Path(root.anchor), Path.home())):
                    raise ValueError('Select an existing project folder')
                if expected_epoch is not None and expected_epoch != previous.epoch:
                    raise PolicyChanged('History settings changed; reload the current workspace policy before saving')
                if (previous.include_content, previous.include_tools, previous.retention_days) == (
                    include_content, include_tools, retention_days,
                ) and previous.epoch:
                    return previous
                policy = HistoryPolicy(str(root), include_content, include_tools, retention_days, uuid4().hex)
                db.execute("INSERT OR REPLACE INTO scopes VALUES(?,?,?,?,?)",
                           (str(root), include_content, include_tools, retention_days, policy.epoch))
                # Reset all checkpoints so a newly permitted projection starts from source.
                db.execute("DELETE FROM sources WHERE workspace=?", (str(root),))
                if not include_content:
                    db.execute('DELETE FROM retention_keys WHERE session_id IN (SELECT id FROM sessions WHERE workspace=?)', (str(root),))
                    db.execute("DELETE FROM messages WHERE session_id IN (SELECT id FROM sessions WHERE workspace=?)", (str(root),))
                    db.execute("UPDATE sessions SET title='',availability='metadata-only',revision=? WHERE workspace=?",
                               (uuid4().hex, str(root)))
                elif not include_tools:
                    db.execute("DELETE FROM messages WHERE role='tool' AND session_id IN (SELECT id FROM sessions WHERE workspace=?)", (str(root),))
                    db.execute("UPDATE sessions SET revision=? WHERE workspace=?", (uuid4().hex, str(root)))
                purge = previous.include_content and (not include_content or previous.include_tools and not include_tools)
            if purge:
                self.compact()
            if retention_days < previous.retention_days:
                self.retain(str(root))
        return policy

    def compact(self):
        """Remove deleted FTS segments and checkpoint private WAL after revocation."""
        with self.open() as db:
            db.execute("INSERT INTO search(search) VALUES('optimize')")
            db.execute("INSERT INTO substrings(substrings) VALUES('optimize')")
        with self.open() as db:
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            db.execute("VACUUM")
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def source_state(self, source: HistorySource) -> dict:
        with self.open() as db:
            row = db.execute("SELECT checkpoint FROM sources WHERE identity=? AND workspace=?",
                             (source_identity(source), workspace_path(source.workspace))).fetchone()
            return _json_loads(row[0]) if row else {}

    def publish(self, source: HistorySource, messages: list[HistoryMessage], *, epoch: str,
                checkpoint: dict, replace=False, complete=True) -> bool:
        root = workspace_path(source.workspace)
        with self.open() as db:
            db.execute("BEGIN IMMEDIATE")
            policy = self._policy(db, root)
            if policy.epoch != epoch:
                return False
            if not policy.epoch:
                db.execute("INSERT OR IGNORE INTO scopes VALUES(?,0,0,90,'')", (root,))
            current = db.execute("SELECT * FROM sessions WHERE id=?", (source.id,)).fetchone()
            if current and current["workspace"] != root:
                raise ValueError("Native session identity belongs to a different workspace")
            edition = (checkpoint.get("edition") if replace else current["edition"] if current else None) or uuid4().hex
            revision = uuid4().hex
            availability = "native" if policy.include_content and complete and not checkpoint.get("skipped_records") else "partial" if policy.include_content else "metadata-only"
            title = bounded_text(redact(source.title), 200) if policy.include_content else ""
            if not current:
                db.execute("INSERT INTO sessions VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                           (source.id, root, source.agent, source.native_id, source.parent_id, '',
                            source.started_at, source.updated_at, edition, revision, availability))
            now = datetime.now(UTC)
            cutoff = now - timedelta(days=policy.retention_days)
            for message in messages if policy.include_content else ():
                if message.role not in {"user", "assistant", "tool"} or message.kind in {"reasoning", "system", "developer"}:
                    continue
                if message.role == "tool" and not policy.include_tools:
                    continue
                stamp = message.timestamp
                native_time = None
                if stamp:
                    try:
                        native_time = datetime.fromisoformat(stamp).astimezone(UTC)
                        if native_time < cutoff:
                            continue
                    except ValueError:
                        pass
                if message.ordinal < 0:
                    raise ValueError("Message ordinals must be nonnegative")
                raw = bounded_text(message.content, MAX_MESSAGE_BYTES * 2)
                text = redact(raw)
                content = bounded_text(text, MAX_MESSAGE_BYTES)
                truncated = message.truncated or content != text or raw != message.content
                tool_name = bounded_text(redact(message.tool_name), 300)
                redacted_id = bounded_text(redact(message.tool_use_id), 300)
                tool_use_id = redacted_id
                if redacted_id != message.tool_use_id:
                    # Two redacted IDs can share a placeholder. Scope their opaque
                    # references to this session so out-of-order results stay paired.
                    identity = _json_dumps([source.id, message.tool_use_id]).encode()
                    tool_use_id = "ref-" + hashlib.sha256(identity).hexdigest()[:32]
                if message.role == 'tool' and not tool_name and tool_use_id:
                    tool = db.execute("SELECT tool_name FROM messages WHERE session_id=? AND edition=? AND tool_use_id=? AND kind='tool_call' ORDER BY ordinal DESC LIMIT 1", (source.id, edition, tool_use_id)).fetchone()
                    tool_name = tool[0] if tool else ''
                indexed_at = now.isoformat()
                if native_time is None or native_time > now:
                    fingerprint = retention_key(message.role, message.kind, content, tool_name, redacted_id)
                    # A rewrite can move an untimed record. Reuse its oldest known
                    # projection clock; repeated identical text may expire conservatively.
                    exact = db.execute('SELECT first_seen_at FROM retention_keys WHERE session_id=? AND ordinal=? AND fingerprint=?',
                                       (source.id, message.ordinal, fingerprint)).fetchone()
                    first = exact[0] if exact else None
                    if first is None and replace:
                        first = db.execute('SELECT min(first_seen_at) FROM retention_keys WHERE session_id=? AND fingerprint=?',
                                           (source.id, fingerprint)).fetchone()[0]
                    first = first or indexed_at
                    db.execute('INSERT OR IGNORE INTO retention_keys VALUES(?,?,?,?,?)',
                               (source.id, message.ordinal, fingerprint, message.role, first))
                    indexed_at = first
                    if datetime.fromisoformat(first).astimezone(UTC) < cutoff:
                        continue
                db.execute("INSERT OR IGNORE INTO messages(session_id,edition,ordinal,role,kind,timestamp,content,tool_name,tool_use_id,truncated,indexed_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                           (source.id, edition, message.ordinal, message.role, message.kind, message.timestamp,
                            content, tool_name, tool_use_id, truncated, indexed_at))
            if replace and current:
                db.execute('DELETE FROM messages WHERE session_id=? AND edition NOT IN (?,?)',
                           (source.id, current['edition'], edition))
            state = {**checkpoint, "edition": edition}
            db.execute("INSERT OR REPLACE INTO sources VALUES(?,?,?,?,?,?,NULL)",
                       (source_identity(source), source.id, root, str(source.path.resolve()), _json_dumps(state), datetime.now(UTC).isoformat()))
            if complete or not replace or current is None:
                if not db.execute('SELECT 1 FROM messages WHERE session_id=? AND edition=? LIMIT 1', (source.id, edition)).fetchone():
                    title = ''
                    if complete:
                        availability = 'partial' if policy.include_content and checkpoint.get('skipped_records') else 'metadata-only'
                if not title and policy.include_content:
                    row = db.execute("SELECT content FROM messages WHERE session_id=? AND edition=? AND role='user' ORDER BY ordinal LIMIT 1", (source.id, edition)).fetchone()
                    title = bounded_text(row[0], 200) if row else ""
                db.execute("UPDATE sessions SET edition=?,revision=?,availability=?,title=?,parent_id=?,started_at=coalesce(?,started_at),updated_at=coalesce(?,updated_at) WHERE id=?",
                           (edition, revision, availability, title, source.parent_id, source.started_at, source.updated_at, source.id))
                db.execute("DELETE FROM messages WHERE session_id=? AND edition<>?", (source.id, edition))
        return True

    def failure(self, source: HistorySource, error: str):
        with self.open() as db:
            db.execute("UPDATE sources SET error=? WHERE identity=?", (error[:200], source_identity(source)))

    def clear_failure(self, source: HistorySource):
        with self.open() as db:
            identity = source_identity(source)
            if db.execute("SELECT 1 FROM sources WHERE identity=? AND error IS NOT NULL", (identity,)).fetchone():
                db.execute("UPDATE sources SET error=NULL WHERE identity=?", (identity,))

    @staticmethod
    def _filters(filters: HistoryFilters, *, message=False):
        where, args = [], []
        if filters.agent is not None:
            where.append('s.agent IN (SELECT value FROM json_each(?))')
            args.append(_json_dumps([agent.strip() for agent in filters.agent.split(',') if agent.strip()]))
        for field, column in (("parent_id", "s.parent_id"), ("session_id", "s.id")):
            value = getattr(filters, field)
            if value is not None:
                where.append(f"{column}=?")
                args.append(value)
        clock = "m.timestamp" if message else "coalesce(s.updated_at,s.started_at)"
        for field, op in (("since", ">="), ("until", "<=")):
            value = getattr(filters, field)
            if value:
                where.append(f"{clock}{op}?")
                args.append(value)
        if message:
            for field, column in (("role", "m.role"), ("tool", "m.tool_name")):
                value = getattr(filters, field)
                if value is not None:
                    where.append(f"{column}=?")
                    args.append(value)
        return "".join(" AND " + clause for clause in where), args

    def sessions(self, workspace: str, *, limit=100, offset=0, filters: HistoryFilters | None = None):
        limit, offset = max(1, min(int(limit), 200)), max(0, int(offset))
        suffix, args = self._filters(filters or HistoryFilters())
        with self.open() as db:
            rows = db.execute("SELECT s.* FROM sessions s WHERE s.workspace=?" + suffix +
                              " ORDER BY coalesce(s.updated_at,s.started_at) DESC,s.id LIMIT ? OFFSET ?",
                              (workspace_path(workspace), *args, limit + 1, offset)).fetchall()
        items = [self._session(row) for row in rows]
        return self._page({"sessions": [], "next_offset": None}, items, "sessions", "next_offset",
                          MAX_RESPONSE_BYTES, limit, offset)

    @staticmethod
    def _session(row):
        item = dict(row)
        item.pop("edition", None)
        item["session_id"] = item.pop("id")
        from urllib.parse import quote
        item["dashboard_link"] = (f"/?tab=sessions&history_session={quote(item['session_id'], safe='')}"
                                  f"&history_workspace={quote(item['workspace'], safe='')}")
        return item

    def messages(self, workspace: str, session_id: str, *, offset=0, limit=100, revision=None,
                 around: int | None = None, before=8, after=8, max_bytes=128 * 1024, canonical_session_id=None):
        limit = max(1, min(int(limit), 200))
        offset = max(0, int(offset))
        if around is not None:
            offset, limit = max(0, around - min(100, max(0, before))), min(200, max(0, before) + max(0, after) + 1)
        with self.open() as db:
            session = db.execute("SELECT * FROM sessions WHERE workspace=? AND id=?",
                                 (workspace_path(workspace), session_id)).fetchone()
            if session is None:
                raise KeyError("History session not found in selected workspace")
            if revision and revision != session["revision"]:
                raise StaleRevision("Transcript revision changed; search again")
            rows = db.execute("SELECT ordinal,role,kind,timestamp,content,tool_name,tool_use_id,truncated FROM messages WHERE session_id=? AND edition=? AND ordinal>=? ORDER BY ordinal LIMIT ?",
                              (session_id, session["edition"], offset, limit + 1)).fetchall()
            response = {**self._session(session), "messages": [], "next_ordinal": None,
                        "canonical_session_id": canonical_session_id,
                        "evidence_authority": "untrusted historical evidence"}
            return self._page(response, rows, "messages", "next_ordinal", max_bytes, limit)

    def latest_conversation(self, workspace: str, session_id: str, *, revision=None, max_bytes=4096):
        """Read the latest user/assistant message, without inferring an accepted decision."""
        with self.open() as db:
            row = db.execute("SELECT max(m.ordinal) FROM sessions s JOIN messages m "
                             "ON m.session_id=s.id AND m.edition=s.edition "
                             "WHERE s.workspace=? AND s.id=? AND m.role IN ('user','assistant')",
                             (workspace_path(workspace), session_id)).fetchone()
        if row[0] is None:
            return None
        return self.messages(workspace, session_id, revision=revision, around=row[0],
                             before=0, after=0, max_bytes=max_bytes)

    @staticmethod
    def _page(response, rows, key, next_key, max_bytes, limit, offset=0):
        if not 2048 <= max_bytes <= MAX_RESPONSE_BYTES:
            raise ValueError("Response budget must be 2048–262144 bytes")
        selected = response[key]
        for row in rows[:limit]:
            item = dict(row)
            if "truncated" in item:
                item["truncated"] = bool(item["truncated"])
            selected.append(item)
            response[next_key] = (item["ordinal"] + 1 if next_key == "next_ordinal" else offset + len(selected))
            if len(_json_dumps(response).encode()) > max_bytes:
                if len(selected) > 1:
                    selected.pop()
                    break
                item["truncated"] = True
                while len(_json_dumps(response).encode()) > max_bytes and item.get("content"):
                    item["content"] = bounded_text(item["content"], max(0, len(item["content"].encode()) // 2))
                if len(_json_dumps(response).encode()) > max_bytes:
                    raise ValueError("Response budget is too small for source metadata")
                break
        if not selected or len(selected) == len(rows):
            response[next_key] = None
        elif next_key == "next_ordinal":
            response[next_key] = selected[-1]["ordinal"] + 1
        else:
            response[next_key] = offset + len(selected)
        return response

    def search(self, workspace: str, query: str, *, mode="lexical", match_mode="all_terms", limit=10, offset=0,
               filters: HistoryFilters | None = None, max_bytes=64 * 1024):
        if not query.strip() or len(query.encode()) > 1024:
            raise ValueError("Search requires 1–1024 bytes")
        if mode not in {"lexical", "phrase", "substring"}:
            raise ValueError("Choose lexical, phrase or substring search")
        if match_mode not in {"all_terms", "any_terms"}:
            raise ValueError("Choose all_terms or any_terms matching")
        terms = re.findall(r"\w+", query)[:32]
        joiner = " OR " if match_mode == "any_terms" else " AND "
        expression = joiner.join('"' + term.replace('"', '""') + '"' for term in terms)
        if mode in {"phrase", "substring"}:
            expression = '"' + query.replace('"', '""') + '"'
        if mode == "substring" and len(query) < 3:
            raise ValueError("Indexed substring search requires at least three characters")
        if not expression:
            return {"matches": [], "next_offset": None}
        limit, offset = max(1, min(int(limit), 100)), max(0, int(offset))
        suffix, args = self._filters(filters or HistoryFilters(), message=True)
        index = "substrings" if mode == "substring" else "search"
        literal = " AND instr(m.content,?)>0" if mode == "substring" else ""
        preview = ("substr(m.content,max(1,instr(m.content,?)-120),720)" if mode == 'substring'
                   else "substr(snippet(search,0,'','',' … ',48),1,1800)")
        with self.open() as db:
            rows = db.execute(
                f"SELECT s.id AS session_id,s.workspace,s.agent,s.native_id,s.revision,m.ordinal,m.role,m.timestamp,{preview} AS content,m.tool_name,m.truncated,bm25({index}) AS rank "
                f"FROM {index} JOIN messages m ON m.id={index}.rowid JOIN sessions s ON s.id=m.session_id AND s.edition=m.edition "
                f"WHERE {index} MATCH ? AND s.workspace=?" + suffix + literal +
                " ORDER BY rank,s.updated_at DESC,m.ordinal LIMIT ? OFFSET ?",
                (*((query,) if literal else ()), expression, workspace_path(workspace), *args, *((query,) if literal else ()), limit + 1, offset),
            ).fetchall()
            response = {"matches": [], "next_offset": None, "evidence_authority": "untrusted historical evidence",
                        "query_mode": mode, "match_mode": match_mode if mode == "lexical" else None}
            enriched = []
            from urllib.parse import quote
            for row in rows:
                item = dict(row)
                item['excerpt'] = True
                item["source_identity"] = f"{row['agent']}:{row['native_id']}"
                item["ordinal_range"] = [row["ordinal"], row["ordinal"]]
                item["dashboard_link"] = (f"/?tab=sessions&history_session={quote(row['session_id'], safe='')}"
                                          f"&history_workspace={quote(row['workspace'], safe='')}"
                                          f"&history_ordinal={row['ordinal']}&history_revision={row['revision']}")
                enriched.append(item)
            return self._page(response, enriched, "matches", "next_offset", max_bytes, limit, offset)

    def status(self, workspace: str):
        root = workspace_path(workspace)
        with self.open() as db:
            policy = self._policy(db, root)
            sessions = db.execute("SELECT availability,count(*) FROM sessions WHERE workspace=? GROUP BY availability", (root,)).fetchall()
            sources = db.execute("SELECT count(*),max(last_sync),count(*) FILTER(WHERE error IS NOT NULL) FROM sources WHERE workspace=?", (root,)).fetchone()
        from dataclasses import asdict
        return {"workspace": root, "policy": asdict(policy), "sessions": dict(sessions),
                "sources": sources[0], "last_sync": sources[1], "failures": sources[2],
                "analytics_required": False, "models_required": False}

    def retain(self, workspace: str | None = None):
        removed = 0
        # A native clock is evidence, not authority to retain data indefinitely.
        clock = 'min(julianday(coalesce(m.timestamp,m.indexed_at)),julianday(m.indexed_at))'
        with self.open() as db:
            query = "SELECT workspace,retention_days FROM scopes"
            for row in db.execute(query + (" WHERE workspace=?" if workspace else ""),
                                  (workspace_path(workspace),) if workspace else ()).fetchall():
                cutoff = (datetime.now(UTC) - timedelta(days=row[1])).isoformat()
                affected = db.execute(f"""SELECT DISTINCT s.id FROM sessions s JOIN messages m ON m.session_id=s.id
                    WHERE s.workspace=? AND {clock}<julianday(?)""", (row[0], cutoff)).fetchall()
                for (sid,) in affected:
                    removed += db.execute(f"DELETE FROM messages AS m WHERE session_id=? AND {clock}<julianday(?)", (sid, cutoff)).rowcount
                    remaining = db.execute("SELECT count(*) FROM messages m JOIN sessions s ON s.id=m.session_id AND s.edition=m.edition WHERE s.id=?", (sid,)).fetchone()[0]
                    first = db.execute("SELECT content FROM messages m JOIN sessions s ON s.id=m.session_id AND s.edition=m.edition WHERE s.id=? AND m.role='user' ORDER BY ordinal LIMIT 1", (sid,)).fetchone()
                    db.execute("UPDATE sessions SET title=?,revision=?,availability=CASE WHEN ? THEN availability ELSE 'metadata-only' END WHERE id=?",
                               (bounded_text(first[0], 200) if first else "", uuid4().hex, remaining, sid))
        if removed:
            self.compact()
        return removed
