"""Bounded ticket lookup in the current History edition. No analytics or model calls."""

from datetime import UTC, datetime, timedelta
from itertools import groupby
from sqlite3 import Connection, Row
from urllib.parse import urlencode

from reflect.history.models import TICKET, StaleRevision
from reflect.telemetry_facts import event_time
from reflect.utils import _json_dumps


def _ticket(text: str) -> str | None:
    if len(text) > 8192 or text.lstrip().startswith(("<", "# AGENTS.md")):
        return None
    keys = set(TICKET.findall(text))
    return next(iter(keys)) if len(keys) == 1 else None


def _excerpt(row: Row) -> dict:
    return {
        "ordinal": row["ordinal"],
        "timestamp": row["timestamp"],
        "role": row["role"],
        "content": row["content"][:800],
        "shortened": len(row["content"]) > 800,
    }


def _dialogues(db: Connection, sources: list[Row]):
    """Read one bounded, ordinal-ordered window per candidate in one statement."""
    if not sources:
        return
    keys = [[s["id"], s["edition"], s["ordinal"]] for s in sources]
    rows = db.execute(
        """
        SELECT c.key, m.ordinal, m.role, m.timestamp, m.indexed_at, m.truncated,
               substr(m.content,1,801) AS content
        FROM json_each(?) c CROSS JOIN messages m
        WHERE m.id IN (
            SELECT id FROM messages
            WHERE session_id=json_extract(c.value,'$[0]') AND edition=json_extract(c.value,'$[1]')
              AND ordinal>json_extract(c.value,'$[2]') AND role IN ('user','assistant')
            ORDER BY ordinal LIMIT 67
        )
        ORDER BY c.key,m.ordinal
        """,
        (_json_dumps(keys),),
    )
    for index, window in groupby(rows, key=lambda row: row["key"]):
        yield sources[index], list(window)


def _previous(db, root, current, key, request, cutoff, *, first_match):
    # FTS narrows the candidates. Verify the exact key, not just its tokens.
    candidates = db.execute(
        """
        SELECT s.id,s.agent,s.edition,s.revision,m.ordinal,m.timestamp,m.role,substr(m.content,1,8193) content
        FROM search JOIN messages m ON m.id=search.rowid
        JOIN sessions s ON s.id=m.session_id AND m.edition=s.edition
        WHERE search MATCH ? AND s.workspace=? AND s.id<>? AND s.parent_id=''
          AND s.availability='native' AND m.role='user' AND m.truncated=0
          AND m.timestamp>=? AND m.indexed_at>=? AND m.timestamp<?
        ORDER BY m.timestamp DESC,s.id,m.ordinal DESC LIMIT 65
        """,
        (f'"{key}"', root, current, cutoff, cutoff, request["timestamp"]),
    ).fetchall()
    current_text = request["content"].strip().casefold()
    sources = [
        s for s in candidates[:64]
        if _ticket(s["content"]) == key and s["content"].strip().casefold() != current_text
    ]
    best = None
    for source, rows in _dialogues(db, sources):
        stop = next((i for i, r in enumerate(rows) if r["role"] == "user"), len(rows))
        if not 1 <= stop <= 64:
            continue
        reply = rows[stop - 1]
        if not reply["content"].strip() or any(
            r["truncated"]
            or r["indexed_at"] < cutoff
            or not r["timestamp"]
            or not source["timestamp"] < r["timestamp"] < request["timestamp"]
            for r in rows[:stop]
        ):
            continue
        if best and best["reply"]["timestamp"] >= reply["timestamp"]:
            continue
        if first_match:
            # Availability needs no excerpts, follow-ups or latest-answer ranking.
            return True, len(candidates) > 64
        followups = []
        last = reply["timestamp"]
        for r in rows[stop : stop + 2]:
            if (
                r["truncated"]
                or r["indexed_at"] < cutoff
                or not r["timestamp"]
                or not last < r["timestamp"] < request["timestamp"]
                or set(TICKET.findall(r["content"])) - {key}
            ):
                break
            followups.append(_excerpt(r))
            last = r["timestamp"]
        best = {
            "ticket": key,
            "request_ordinal": request["ordinal"],
            "session_id": source["id"],
            "agent": source["agent"],
            "revision": source["revision"],
            "dashboard_link": "/?"
            + urlencode(
                {
                    "tab": "sessions",
                    "history_workspace": root,
                    "history_session": source["id"],
                    "history_revision": source["revision"],
                    "history_ordinal": reply["ordinal"],
                }
            ),
            "question": _excerpt(source),
            "reply": _excerpt(reply),
            "followups": followups,
        }
    return best, len(candidates) > 64


def earlier_work(
    db: Connection,
    workspace: str,
    session_id: str,
    *,
    revision: str | None = None,
    ordinal: int | None = None,
    status_only: bool = False,
) -> dict:
    """Read under one SQLite snapshot. All timestamps in History are normalized UTC."""
    result = {
        "matches": [],
        "status": "metadata_only",
        "limited": False,
        "evidence_authority": "untrusted historical evidence",
    }
    scope = db.execute(
        "SELECT retention_days FROM scopes WHERE workspace=? AND include_content=1", (workspace,)
    ).fetchone()
    if not scope:
        return result
    session = db.execute(
        "SELECT revision,edition,availability,parent_id FROM sessions WHERE workspace=? AND id=?",
        (workspace, session_id),
    ).fetchone()
    if not session:
        raise KeyError("History session not found in selected workspace")
    if revision and session["revision"] != revision:
        raise StaleRevision("Transcript changed. Reload the current session.")
    if session["availability"] != "native" or session["parent_id"]:
        return dict(result, status="ineligible_session")
    now = datetime.now(UTC)
    cutoff = (now - timedelta(days=scope[0])).isoformat()
    requests = db.execute(
        """
        SELECT ordinal,substr(content,1,8193) content,timestamp FROM messages
        WHERE session_id=? AND edition=? AND role='user' AND truncated=0
          AND timestamp>=? AND indexed_at>=? AND (? IS NULL OR ordinal=?)
        ORDER BY ordinal DESC LIMIT 257
        """,
        (session_id, session["edition"], cutoff, cutoff, ordinal, ordinal),
    ).fetchall()
    seen = set()
    result.update(status="no_ticket", limited=len(requests) > 256)
    for request in requests[:256]:
        key = _ticket(request["content"])
        if not key or key in seen or not (stamp := event_time(request["timestamp"])) or stamp > now:
            continue
        if len(seen) == 6 or len(result["matches"]) == 3:
            result["limited"] = True
            break
        seen.add(key)
        match, limited = _previous(
            db, workspace, session_id, key, request, cutoff, first_match=status_only
        )
        result["limited"] |= limited
        if match:
            if status_only:
                return dict(result, status="found")
            result["matches"].append(match)
    if seen:
        result["status"] = "found" if result["matches"] else "no_match"
    return result
