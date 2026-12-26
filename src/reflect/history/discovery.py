"""Provider metadata supplies identity and scope; prompt text never supplies consent."""
from __future__ import annotations

import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path

import yaml

from reflect.conversation_adapters import _millisecond_timestamp
from reflect.history.cursor_scope import CursorWorkspaceResolver
from reflect.history.models import HistorySource
from reflect.parsing import _discover_rich_session_files
from reflect.store.snapshots import PublishedSnapshotStore
from reflect.utils import _json_loads, open_jsonl_bytes

METADATA_BYTES = 256 * 1024


def text(value):
    return value if isinstance(value, str) else ""


class HistoryDiscovery:
    """Reuse native inventory, with bounded metadata reads and exact telemetry links."""

    def __init__(self, store, *, homes: dict[str, Path] | None = None, cursor_resolver=None):
        self.store = store
        self.homes = homes
        self.unscoped = 0
        self.failures = 0
        self._cache = {}
        self.cursor_resolver = cursor_resolver or CursorWorkspaceResolver()
        self._scope_hints = set()
        self._workspace_hashes = {}

    def add_scope_hint(self, workspace):
        root = Path(workspace).expanduser().resolve()
        if not root.is_dir() or root in (Path(root.anchor), Path.home()) or str(root) in self._scope_hints:
            return False
        self._scope_hints.add(str(root))
        self._cache = {key: value for key, value in self._cache.items() if all(source is not None for source in value[1])}
        return True

    def discover(self):
        for source in self.scan():
            if source is not None:
                yield source

    def scan(self, *, changed_only=False):
        self.unscoped = self.failures = 0
        seen = set()
        with self.store.open() as db:
            roots = {row[0] for row in db.execute('SELECT workspace FROM scopes')}
        self._workspace_hashes = {hashlib.sha256(root.encode()).hexdigest(): root for root in roots | self._scope_hints}
        # Metadata remains available even before any content permissions exist.
        for agent, path in sorted(_discover_rich_session_files(homes=self.homes, include_archived=True),
                                  key=lambda item: item[1].stat().st_mtime_ns if item[1].exists() else 0,
                                  reverse=True):
            try:
                stat = path.stat()
                wal = path.with_name(path.name + '-wal')
                wal_stat = wal.stat() if agent == 'opencode' and wal.exists() else None
                signature = (stat.st_ino, stat.st_size, stat.st_mtime_ns,
                             (wal_stat.st_size, wal_stat.st_mtime_ns) if wal_stat else None)
                key = (agent, path)
                cached = self._cache.get(key)
                if cached and cached[0] == signature:
                    if changed_only:
                        # Published metadata is a fallback even on incremental scans.
                        seen.update(source.id for source in cached[1] if source is not None)
                        self.unscoped += sum(source is None for source in cached[1])
                        continue
                    sources = cached[1]
                else:
                    sources = list(self._sqlite_sources(path)) if agent == "opencode" else [self._file_source(agent, path)]
                    self._cache[key] = (signature, sources)
                for source in sources:
                    if source is None:
                        self.unscoped += 1
                        yield None
                    elif source.id not in seen:
                        seen.add(source.id)
                        yield source
            except (OSError, ValueError, TypeError, sqlite3.Error):
                self.failures += 1
                yield None
        # A published native/canonical link can supply metadata absent in old formats.
        # Missing, corrupt or migrating analytics never prevents native discovery.
        for source in self._published_sources():
            if source.id not in seen:
                seen.add(source.id)
                yield source

    def _file_source(self, agent, path):
        metadata = {}
        native_id, parent = "", ""
        if agent == "gemini":
            import ijson

            from reflect.history.json_stream import metadata_events
            try:
                for prefix, event, value in metadata_events(path):
                    if prefix == "messages":
                        break
                    if prefix in {'sessionId', 'projectHash', 'timestamp', 'title', 'name', 'startTime', 'lastUpdated'} and event == "string":
                        metadata[prefix] = value
            except ijson.JSONError:
                pass  # Only known fields completed inside the capped header count.
            native_id = text(metadata.get("sessionId"))
        else:
            with open_jsonl_bytes(path) as stream:
                consumed = 0
                for _ in range(64):
                    line = stream.readline(METADATA_BYTES + 1)
                    consumed += len(line)
                    if not line or consumed > METADATA_BYTES:
                        break
                    try:
                        record = _json_loads(line)
                    except ValueError:
                        continue
                    if not isinstance(record, dict):
                        continue
                    payload = record.get("payload") if agent == "codex" else record.get("data") if agent == "copilot" else record
                    if not isinstance(payload, dict):
                        continue
                    # Only the native metadata envelope carries workspace identity.
                    if agent == "codex" and record.get("type") != "session_meta":
                        continue
                    if agent == "copilot" and record.get("type") != "session.start":
                        continue
                    for key in ("cwd", "directory", "projectRoot", "workingDirectory", "sessionId", "id", "timestamp", "title", "parentSessionId"):
                        if isinstance(payload.get(key), str):
                            metadata.setdefault(key, payload[key])
                    # Codex/Copilot put the native start clock on the envelope.
                    if not metadata.get('timestamp') and isinstance(record.get('timestamp'), str):
                        metadata['timestamp'] = record['timestamp']
                    if agent == "codex":
                        native_id = text(payload.get("id"))
                        spawn = payload.get("source", {})
                        if isinstance(spawn, dict):
                            spawn = spawn.get("subagent", {})
                            spawn = spawn.get("thread_spawn", {}) if isinstance(spawn, dict) else {}
                            parent = text(spawn.get("parent_thread_id")) if isinstance(spawn, dict) else ""
                    if metadata.get("cwd") or metadata.get("directory") or metadata.get("projectRoot"):
                        break
        if agent == "copilot":
            config = path.parent / "workspace.yaml"
            if config.is_file():
                with config.open("rb") as stream:
                    raw = stream.read(METADATA_BYTES + 1)
                if len(raw) <= METADATA_BYTES:
                    workspace = yaml.safe_load(raw)
                    if isinstance(workspace, dict) and workspace.get("id") == path.parent.name:
                        metadata = {**metadata, **{k: v for k, v in workspace.items() if isinstance(v, str)}}
        root = next((text(metadata.get(key)) for key in ("cwd", "directory", "projectRoot", "workingDirectory") if text(metadata.get(key))), "")
        if agent == 'gemini' and not root:
            native_hash = text(metadata.get('projectHash')) or path.parent.parent.name
            root = self._workspace_hashes.get(native_hash, '')
        if agent == 'cursor':
            marker = next((i for i in range(len(path.parts) - 1, 0, -1) if path.parts[i] == 'agent-transcripts'), None)
            if marker is None:
                return None
            layout = path.parts[marker + 1:]
            if len(layout) == 3 and layout[1] == 'subagents':
                parent = layout[0]
            elif not (len(layout) == 1 or len(layout) == 2 and layout[0] == path.stem):
                return None
            if not root:
                resolved = self.cursor_resolver.resolve(path.parts[marker - 1])
                root = str(resolved) if resolved else ''
        if not root or not Path(root).is_absolute():
            return None
        native_id = native_id or text(metadata.get("sessionId")) or (path.parent.name if agent == "copilot" else path.stem.removesuffix(".jsonl"))
        if agent == "claude" and path.parent.name == "subagents":
            # Claude's sidechain envelope repeats the root session ID; its native
            # subagent filename is the child identity rather than another root copy.
            parent = text(metadata.get("sessionId"))
            native_id = path.stem
        parent = parent or text(metadata.get("parentSessionId"))
        return HistorySource(agent, native_id, path, str(Path(root).resolve()),
                             parent_id=f"{agent}:{parent}" if parent else "",
                             title=text(metadata.get("title") or metadata.get("name")),
                             started_at=text(metadata.get("timestamp")) or None)

    @staticmethod
    def _sqlite_sources(path):
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.1)) as db:
            rows = db.execute("SELECT id,parent_id,directory,title,time_created,time_updated FROM session ORDER BY time_updated DESC,id")
            for sid, parent, directory, title, created, updated in rows:
                if not isinstance(directory, str) or not Path(directory).is_absolute():
                    continue
                yield HistorySource("opencode", str(sid), path, str(Path(directory).resolve()),
                                    parent_id=f"opencode:{parent}" if parent else "", title=text(title),
                                    started_at=_millisecond_timestamp(created) or None,
                                    updated_at=_millisecond_timestamp(updated) or None)

    def _published_sources(self):
        if self.homes is not None:
            return
        publications = PublishedSnapshotStore(self.store.db_path)
        try:
            if not publications.current():
                return
            with publications.acquire() as publication, closing(sqlite3.connect(publication.path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=0.1)) as db:
                rows = db.execute("""SELECT s.id,a.name,w.root_path,s.source_ref,s.parent_session_id,
                                      s.started_at,s.last_observed_at
                    FROM sessions s JOIN agents a ON a.id=s.agent_id JOIN workspaces w ON w.id=s.workspace_id
                    WHERE s.source_kind='native_session' AND w.root_path IS NOT NULL""")
                for sid, agent, root, ref, parent, started, updated in rows:
                    prefix = f"native_session:{agent}:"
                    if not isinstance(ref, str) or not ref.startswith(prefix) or not Path(root).is_absolute():
                        continue
                    path = Path(ref[len(prefix):]).expanduser()
                    if path.suffix == ".jsonl" and not path.is_file():
                        path = path.with_suffix(".jsonl.zst")
                    if path.is_file():
                        yield HistorySource(agent, sid, path, root, parent_id=f"{agent}:{parent}" if parent else "",
                                            started_at=started, updated_at=updated)
        except (OSError, ValueError, sqlite3.Error):
            return
