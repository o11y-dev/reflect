"""Offline retrieval diagnostic. Never print prompts, references or session identities."""
from __future__ import annotations

import argparse
import re
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from reflect.evaluation.preflight import ContextPreflight
from reflect.history.store import HistoryStore
from reflect.store.snapshots import PublishedSnapshotStore
from reflect.utils import _json_dumps

# Only explicit workflow markers. A mention does not establish task completion.
_PCR = re.compile(r"\bpcr(?:-\d+)?\b", re.I)
_REVIEW = re.compile(r"\b(?:review|check|inspect|assess)\b", re.I)
_MR = re.compile(r"\b(?:mr|pr|merge request|pull request)\b|/(?:merge_requests|pull)/\d+", re.I)
_REFERENCE = re.compile(r"\b[a-z][a-z0-9]+-\d+\b|\b[\w.-]+(?:/[\w.-]+)+\.(?:tf|py|go|ya?ml|md|json)\b", re.I)
_WORD = re.compile(r"[a-z0-9_][a-z0-9_-]{3,}", re.I)


@dataclass(frozen=True)
class Review:
    workflow: str
    start: float
    end: float
    question: str
    references: frozenset[str]


def sample(db: sqlite3.Connection, root: Path, limit: int) -> list[Review]:
    """First retained exchange per root session, ending before any follow-up."""
    scope = str(root.resolve())
    policy = db.execute("SELECT retention_days FROM scopes WHERE workspace=? AND include_content=1",
                        (scope,)).fetchone()
    if not policy:
        raise ValueError("History content consent is required for this workspace")
    rows = db.execute("""
        SELECT s.id,s.edition FROM sessions s
        WHERE s.workspace=? AND s.availability='native' AND coalesce(s.parent_id,'')=''
        ORDER BY s.updated_at DESC,s.id LIMIT ?
    """, (scope, limit))
    reviews = []
    for sid, edition in rows:
        exchange = db.execute("""
            SELECT role,substr(content,1,16000),julianday(timestamp),truncated,
                   min(julianday(timestamp),julianday(indexed_at)) >= julianday('now') - ?
            FROM messages WHERE session_id=? AND edition=? AND role IN ('user','assistant')
            ORDER BY ordinal LIMIT 65
        """, (policy[0], sid, edition)).fetchall()
        if not exchange or exchange[0][0] != 'user':
            continue
        stop = next((i for i, row in enumerate(exchange[1:], 1) if row[0] == 'user'), len(exchange))
        if not 2 <= stop <= 64:
            continue
        first, reply = exchange[0], exchange[stop - 1]
        if any(not r[4] or r[3] for r in (first, reply)) or first[2] >= reply[2]:
            continue
        question = first[1].strip()
        if _PCR.search(question):
            workflow = 'pcr'
        elif _MR.search(question) and _REVIEW.search(question):
            workflow = 'change_review'
        else:
            continue
        refs = frozenset(_REFERENCE.findall(reply[1].casefold()))
        reviews.append(Review(workflow, first[2], reply[2], question, refs))
    return sorted(reviews, key=lambda r: r.start)


def evaluate(reviews: list[Review], preflight: ContextPreflight, root: Path) -> dict:
    """Freeze the older half per workflow. Rank by request words only."""
    results = {}
    for workflow in ('pcr', 'change_review'):
        cases = sorted((r for r in reviews if r.workflow == workflow), key=lambda r: r.start)
        split = len(cases) // 2
        counts = Counter(training=split, targets=len(cases)-split, prior_available=0,
                         scorable=0, any_prior_hits=0, recent_hits=0, matched_hits=0)
        for target in cases[split:]:
            # Current facts are a separate readiness check, never historical input.
            status = preflight.inspect(target.question, path=root).status
            counts['current_context_' + status] += 1
            query = target.question.casefold()
            eligible = [r for r in cases[:split] if r.end < target.start
                        and r.question.casefold() != query]
            if not eligible:
                continue
            counts['prior_available'] += 1
            expected = {ref for ref in target.references if ref not in query}
            if not expected:
                continue
            counts['scorable'] += 1
            counts['any_prior_hits'] += any(expected & r.references for r in eligible)
            words = set(_WORD.findall(query))
            recent = max(eligible, key=lambda r: r.end)
            matched = max(eligible, key=lambda r: (len(words.intersection(
                _WORD.findall(r.question.casefold()))), r.end))
            counts['recent_hits'] += bool(expected & recent.references)
            counts['matched_hits'] += bool(expected & matched.references)
        results[workflow] = dict(counts)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', type=Path, required=True)
    parser.add_argument('--db', type=Path, default=Path.home()/'.reflect/state/reflect.db')
    args = parser.parse_args()
    history = HistoryStore(args.db).path
    with closing(sqlite3.connect(history.as_uri()+'?mode=ro', uri=True)) as db:
        db.execute('BEGIN')
        reviews = sample(db, args.workspace, 1000)
    with PublishedSnapshotStore(args.db.resolve()).acquire() as snapshot, closing(
        sqlite3.connect(snapshot.path.as_uri()+'?mode=ro&immutable=1', uri=True)
    ) as analytics:
        analytics.row_factory = sqlite3.Row
        print(_json_dumps(evaluate(reviews, ContextPreflight(analytics), args.workspace)))


if __name__ == '__main__':
    main()
