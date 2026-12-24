"""Checkpointed, bounded native conversation indexing; no analytics or model calls."""
from __future__ import annotations

import hashlib
import sqlite3
from collections import OrderedDict
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from reflect.conversation_adapters import DEFAULT_CONVERSATION_ADAPTERS, _millisecond_timestamp
from reflect.history.json_stream import JsonArrayBatch
from reflect.history.models import HistoryMessage, HistorySource
from reflect.history.store import HistoryStore, source_identity, workspace_path
from reflect.opencode_store import OpenCodeSessionStore
from reflect.utils import _json_loads, open_jsonl_bytes

DECODER_VERSION = 1
DECODER_VERSIONS = {'gemini': 2, 'opencode': 2, 'cursor': 2, 'claude': 2}
MAX_RECORD_BYTES = 1024 * 1024
# Native JSONL envelopes can carry multiple screenshots alongside a short
# message. Keep the projection and non-JSONL limits independent of this bound.
MAX_JSONL_BYTES = 8 * 1024 * 1024


class HistoryIndexer:
    """Own native stream lifetimes; progress and publication share a transaction."""

    def __init__(self, store: HistoryStore, *, batch_records=25, batch_bytes=128 * 1024):
        self.store = store
        self.batch_records = batch_records
        self.batch_bytes = batch_bytes
        self._streams = OrderedDict()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        for stream in self._streams.values():
            stream.close()
        self._streams.clear()

    def _close_source(self, source):
        stream = self._streams.pop(source_identity(source), None)
        if stream:
            stream.close()

    def _signature(self, source):
        stat = source.path.stat()
        decoder = DECODER_VERSIONS.get(source.agent, DECODER_VERSION)
        if source.agent == "opencode" and source.updated_at:
            # OpenCode updates the owning session's revision on native message/part writes.
            return {"inode": stat.st_ino, "native_updated": source.updated_at, "decoder": decoder,
                    'batch_records': self.batch_records}
        signature = {"inode": stat.st_ino, "size": stat.st_size, "mtime": stat.st_mtime_ns, "decoder": decoder}
        if source.agent == 'gemini':
            signature['max_item_bytes'] = min(MAX_RECORD_BYTES, self.batch_bytes)
        if source.agent == 'opencode':
            signature['batch_records'] = self.batch_records
            wal = source.path.with_name(source.path.name + '-wal')
            if wal.exists():
                stat = wal.stat()
                signature['wal'] = [stat.st_ino, stat.st_size, stat.st_mtime_ns]
        return signature

    @staticmethod
    def _sqlite_source(source, db=None):
        if db is None:
            with closing(sqlite3.connect(source.path.resolve().as_uri() + '?mode=ro', uri=True, timeout=.1)) as connection:
                return HistoryIndexer._sqlite_source(source, connection)
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 2 * MAX_RECORD_BYTES)
        row = db.execute('SELECT directory,substr(title,1,512),parent_id,time_created,time_updated FROM session WHERE id=?',
                         (source.native_id,)).fetchone()
        if not row or not isinstance(row[0], str) or not Path(row[0]).is_absolute() or workspace_path(row[0]) != workspace_path(source.workspace):
            raise ValueError('Native session identity is unavailable in its declared workspace')
        return replace(source, title=row[1] or '', parent_id=f'opencode:{row[2]}' if row[2] else '',
                       started_at=_millisecond_timestamp(row[3]) or None,
                       updated_at=_millisecond_timestamp(row[4]) or None)

    @staticmethod
    def _fingerprint(stream, offset, size):
        stream.seek(max(0, offset - size))
        return hashlib.sha256(stream.read(min(offset, size))).hexdigest()

    def project(self, source, records, start):
        # Native assistant analysis and harness-injected policy text are not user history.
        if source.agent == "codex":
            records = [record for record in records if not (
                isinstance(record.get("payload"), dict)
                and record["payload"].get("type") == "message"
                and record["payload"].get("channel") == "analysis"
            )]
        transcript = DEFAULT_CONVERSATION_ADAPTERS.load(source.native_id, source.agent, source.path, records=records)
        return [HistoryMessage(
            ordinal=start + i, role={"prompt": "user", "response": "assistant"}.get(event.type, "tool"),
            kind=event.type, content=event.content, timestamp=event.timestamp,
            tool_name=event.tool_name, tool_use_id=event.tool_use_id, truncated=event.truncated,
        ) for i, event in enumerate(transcript.events)]

    def sync_source(self, source: HistorySource):
        if source.agent == 'opencode':
            source = self._sqlite_source(source)
        policy = self.store.policy(source.workspace)
        previous = self.store.source_state(source)
        signature = self._signature(source)
        if not policy.include_content and source.agent in ("cursor", "claude"):
            # Block ordering changes only affect opted-in transcript projections.
            signature["decoder"] = DECODER_VERSION
        # Earlier checkpoints did not distinguish oversized lines from corrupt
        # ones. Replay only JSONL sources with a skip under the smaller bound.
        if (source.agent not in {"gemini", "opencode"}
                and (previous.get("skipped_records") or previous.get("discarding"))
                and previous.get("jsonl_limit", MAX_RECORD_BYTES) < MAX_JSONL_BYTES):
            self._close_source(source)
            previous = {}
        same = previous.get("signature") == signature
        # Older JSONL checkpoints waited on every missing newline. Recheck only
        # those tails once, resuming from their last committed byte.
        pending = previous.get("waiting") if source.agent == "gemini" else previous.get("partial_json")
        if same and (previous.get("complete") or pending):
            self.store.clear_failure(source)
            return {"records": 0, "bytes_read": 0, "complete": previous.get("complete", False), "unchanged": True}
        if not policy.include_content:
            accepted = self.store.publish(source, [], epoch=policy.epoch,
                                          checkpoint={"signature": signature, "complete": True})
            return {"records": 0, "bytes_read": 0, "complete": True, "discarded": not accepted}
        if source.agent == "opencode":
            return self._sqlite_batch(source, policy, previous, signature)
        if source.agent == "gemini":
            return self._json_batch(source, policy, previous, signature)
        return self._jsonl_batch(source, policy, previous, signature)

    def _jsonl_batch(self, source, policy, previous, signature):
        compressed = source.path.suffix == ".zst"
        old_signature = previous.get("signature", {})
        rewritten = bool(previous and not same_identity(signature, old_signature))
        if previous and not rewritten and not compressed:
            with source.path.open("rb") as check:
                offset = previous.get("offset", 0)
                rewritten = (signature["size"] < offset or
                             (previous.get("complete") and signature["size"] == old_signature.get("size") and signature != old_signature) or
                             previous.get("tail") != self._fingerprint(check, offset, 512) or
                             previous.get("head") != self._fingerprint(check, previous.get("head_size", 0), 256))
        if compressed and previous and signature != old_signature:
            rewritten = True
        if rewritten:
            self._close_source(source)
            previous = {}
        state = dict(previous)
        replacing = not previous or previous.get("replacing", False)
        offset = state.get("offset", 0)
        identity = source_identity(source)
        stream = self._streams.pop(identity, None)
        if stream is None:
            stream = open_jsonl_bytes(source.path)
        self._streams[identity] = stream
        while len(self._streams) > 8:
            _, old = self._streams.popitem(last=False)
            old.close()
        stream.seek(offset)
        records, read_bytes, waiting, complete = [], 0, False, False
        skipped = state.get("skipped_records", 0)
        while len(records) < self.batch_records and read_bytes < self.batch_bytes:
            line = stream.readline(MAX_JSONL_BYTES + 1)
            read_bytes += len(line)
            if not line:
                complete = True
                break
            if state.get("discarding") or len(line) > MAX_JSONL_BYTES:
                # Count once, even if the oversized last line has no delimiter.
                skipped += not state.get("discarding", False)
                state["discarding"] = not line.endswith(b"\n")
                offset = stream.tell()
                continue
            # A native writer may append the delimiter in a later sync.
            if not line.strip():
                offset = stream.tell()
                continue
            try:
                record = _json_loads(line)
                if isinstance(record, dict):
                    records.append(record)
                else:
                    skipped += 1
            except ValueError:
                if not line.endswith(b"\n"):
                    waiting = True
                    break
                skipped += 1
            offset = stream.tell()
        if not compressed and not waiting and offset == signature["size"]:
            complete = True
        if not compressed:
            state["head_size"] = min(signature["size"], 256)
            state["head"] = self._fingerprint(stream, state["head_size"], 256)
            state["tail"] = self._fingerprint(stream, offset, 512)
        messages = self.project(source, records, state.get("ordinal", 0))
        current = self._signature(source)
        changed = current != signature
        invalid = changed and (compressed or current['inode'] != signature['inode'] or
                               current['size'] <= signature['size'])
        if changed and not invalid:
            # Appending during a batch is safe only while its indexed boundary
            # still belongs to the same file. Rotation/rewrite keeps the old revision.
            with source.path.open('rb') as check:
                invalid = (self._fingerprint(check, state['head_size'], 256) != state['head'] or
                           self._fingerprint(check, offset, 512) != state['tail'])
        if invalid:
            self._close_source(source)
            return {'records': len(records), 'bytes_read': read_bytes, 'complete': False, 'discarded': True}
        observed = [message.timestamp for message in messages if message.timestamp]
        if observed:
            source = replace(source, started_at=source.started_at or min(observed), updated_at=max(observed))
        state.pop("waiting", None)
        state.update(signature=signature, offset=offset, ordinal=state.get("ordinal", 0) + len(messages),
                     complete=complete, replacing=replacing and not complete, partial_json=waiting,
                     skipped_records=skipped, jsonl_limit=MAX_JSONL_BYTES)
        accepted = self.store.publish(source, messages, epoch=policy.epoch, checkpoint=state,
                                      replace=replacing, complete=complete)
        if complete or waiting or not accepted:
            self._close_source(source)
        return {"records": len(records), "bytes_read": read_bytes, "complete": complete,
                "discarded": not accepted, "skipped_records": skipped, "waiting": waiting,
                "incremental_append": not replacing}

    def _json_batch(self, source, policy, previous, signature):
        if previous.get("signature") != signature:
            previous = {}
        state = dict(previous)
        reader = JsonArrayBatch(source.path, state.get('json', {}), max_item_bytes=min(MAX_RECORD_BYTES, self.batch_bytes))
        records = reader.read(records=self.batch_records, budget=self.batch_bytes)
        complete = bool(reader.state.get('done'))
        messages = self.project(source, [r for r in records if isinstance(r, dict)], state.get("ordinal", 0))
        read_bytes = reader.bytes_read
        state.update(signature=signature, record_index=state.get("record_index", 0) + len(records),
                     ordinal=state.get("ordinal", 0) + len(messages), complete=complete,
                     json=reader.state, waiting=bool(reader.state.get('waiting')),
                     skipped_records=state.get('skipped_records', 0) + sum(record is None for record in records))
        if self._signature(source) != signature:
            return {"records": len(records), "bytes_read": read_bytes, "complete": False, "discarded": True}
        accepted = self.store.publish(source, messages, epoch=policy.epoch, checkpoint=state,
                                      replace=True, complete=complete)
        return {"records": len(records), "bytes_read": read_bytes, "complete": complete,
                "waiting": state['waiting'], "discarded": not accepted}

    def _sqlite_batch(self, source, policy, previous, signature):
        if previous.get("signature") != signature:
            previous = {}
        state = dict(previous)
        cursor = state.get("cursor", [-1, "", -1, ""])
        uri = source.path.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=0.1)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute('BEGIN')
            snapshot_source = self._sqlite_source(source, db)
            if self._signature(snapshot_source) != signature:
                return {'records': 0, 'bytes_read': 0, 'complete': False, 'discarded': True, 'retry': True}
            rows = db.execute("""
                SELECT s.id AS session_id,coalesce(s.parent_id,'') AS parent_id,
                  s.directory,s.title,s.time_created AS session_created_ms,s.time_updated AS session_updated_ms,
                  m.id AS message_id,m.time_created AS message_created_ms,
                  CASE WHEN length(m.data)<=? THEN m.data ELSE '{}' END AS message_data,
                  p.id AS part_id,p.time_created AS part_created_ms,
                  CASE WHEN length(p.data)<=? THEN p.data ELSE '{}' END AS part_data
                FROM session s JOIN message m ON m.session_id=s.id
                LEFT JOIN part p ON p.message_id=m.id
                WHERE s.id=? AND (m.time_created,m.id,coalesce(p.time_created,-1),coalesce(p.id,''))>(?,?,?,?)
                ORDER BY m.time_created,m.id,coalesce(p.time_created,-1),coalesce(p.id,'') LIMIT ?
                """, (MAX_RECORD_BYTES, MAX_RECORD_BYTES, source.native_id, *cursor, self.batch_records + 1)).fetchall()
        complete = len(rows) <= self.batch_records
        rows = rows[:self.batch_records]
        messages = self.project(source, OpenCodeSessionStore._records(rows), state.get("ordinal", 0)) if rows else []
        if self._signature(self._sqlite_source(source)) != signature:
            return {'records': len(rows), 'bytes_read': 0, 'complete': False, 'discarded': True, 'retry': True}
        if rows:
            row = rows[-1]
            state["cursor"] = [row["message_created_ms"], row["message_id"], row["part_created_ms"] if row["part_created_ms"] is not None else -1, row["part_id"] or ""]
        state.update(signature=signature, ordinal=state.get("ordinal", 0) + len(messages), complete=complete)
        accepted = self.store.publish(source, messages, epoch=policy.epoch, checkpoint=state,
                                      replace=True, complete=complete)
        return {"records": len(rows), "bytes_read": sum(len(r["part_data"] or "") for r in rows),
                "complete": complete, "discarded": not accepted}


def same_identity(current, previous):
    return current.get("inode") == previous.get("inode") and current.get("decoder") == previous.get("decoder")
