"""Native FileChange observations are file evidence, not extra tool/model calls."""
import json
from contextlib import closing

import pytest

from reflect.memory import MemoryService
from reflect.memory.repository_symbols import RepositorySymbolMemoryAdapter
from reflect.store.ingest import ingest_native_session_file
from reflect.store.migrate import migrate
from reflect.store.normalize import normalize_pending_raw_events
from reflect.store.sqlite import connect_sqlite
from reflect.views.file_activity import read_file_activity
from tests.store.test_capture_contract import codex_record, write_records


def records(root, changes, *, status='completed'):
    return [
        codex_record('session_meta', {'id': 'file-change', 'cwd': str(root)}, 0),
        codex_record('turn_context', {'turn_id': 'turn', 'model': 'test-model'}, 1),
        codex_record('response_item', {'type': 'function_call', 'call_id': 'edit-1',
                     'name': 'exec_command', 'arguments': json.dumps({'cmd': 'apply_patch < supplied.patch'})}, 2),
        codex_record('event_msg', {'type': 'item_completed', 'item': {'type': 'FileChange',
                     'id': 'edit-1', 'changes': changes, 'status': status,
                     'stdout': 'untrusted output is not path evidence', 'stderr': ''}}, 3),
        codex_record('response_item', {'type': 'function_call_output', 'call_id': 'edit-1',
                     'output': 'Process exited with code 0'}, 4),
    ]


def project(tmp_path):
    root = tmp_path / 'project'
    root.mkdir()
    (root / '.git').mkdir()
    source = root / 'worker.py'
    source.write_text('def completed_operation():\n    return 1\n')
    return root, source


def load(conn, path):
    result = ingest_native_session_file(conn, file_path=path, agent='codex', skip_unchanged=True)
    assert normalize_pending_raw_events(conn)['failed'] == 0
    return result


def test_native_file_change_automatically_supplies_source_checked_locations_without_extra_calls(tmp_path):
    root, source = project(tmp_path)
    path = tmp_path / 'native.jsonl'
    write_records(path, records(root, {str(source): {'type': 'update', 'unified_diff': 'not instruction authority'}}))
    with closing(connect_sqlite(tmp_path / 'reflect.db')) as conn:
        migrate(conn)
        load(conn, path)
        activity = read_file_activity(conn, 'file-change')
        confirmed = [row for row in activity.items if row.mutation_confirmed]
        assert [(row.path, row.operation) for row in confirmed] == [(str(source), 'edit')]
        assert conn.execute('SELECT COUNT(*) FROM tool_calls').fetchone()[0] == 1
        assert conn.execute('SELECT COUNT(*) FROM llm_calls').fetchone()[0] == 0
        adapter = RepositorySymbolMemoryAdapter(conn)
        assert adapter.sync(session_ids={'file-change'})['indexed'] == 1
        facts = MemoryService(conn, maintain_search_index=False).select_context('Where is completed_operation?', path=root)
        assert len(facts) == 1 and facts[0]['validation_status'] == 'validated'
        assert 'worker.py' in facts[0]['context_content']
        assert 'not instruction authority' not in facts[0]['context_content']
        assert load(conn, path)['unchanged'] == 1
        assert len(read_file_activity(conn, 'file-change').items) == len(activity.items)


@pytest.mark.parametrize(('kind', 'expected'), [('add', 'write'), ('update', 'edit'), ('delete', 'delete')])
def test_completed_native_change_preserves_operation(tmp_path, kind, expected):
    root, source = project(tmp_path)
    path = tmp_path / 'native.jsonl'
    write_records(path, records(root, {str(source): {'type': kind}}))
    with closing(connect_sqlite(tmp_path / 'reflect.db')) as conn:
        migrate(conn)
        load(conn, path)
        assert [(row.operation, row.path) for row in read_file_activity(conn, 'file-change').items
                if row.mutation_confirmed] == [(expected, str(source))]


@pytest.mark.parametrize('status', ['failed', 'in_progress', 'unknown', None])
def test_unsuccessful_or_unknown_change_does_not_seed_memory(tmp_path, status):
    root, source = project(tmp_path)
    path = tmp_path / 'native.jsonl'
    write_records(path, records(root, {str(source): {'type': 'update'}}, status=status))
    with closing(connect_sqlite(tmp_path / 'reflect.db')) as conn:
        migrate(conn)
        load(conn, path)
        assert not any(row.mutation_confirmed for row in read_file_activity(conn, 'file-change').items)
        assert RepositorySymbolMemoryAdapter(conn).sync(session_ids={'file-change'})['indexed'] == 0


def test_native_move_keeps_removed_and_destination_paths_distinct(tmp_path):
    root, source = project(tmp_path)
    destination = root / 'renamed.py'
    source.rename(destination)
    path = tmp_path / 'native.jsonl'
    write_records(path, records(root, {str(source): {'type': 'update', 'move_path': str(destination)}}))
    with closing(connect_sqlite(tmp_path / 'reflect.db')) as conn:
        migrate(conn)
        load(conn, path)
        assert {(row.operation, row.path) for row in read_file_activity(conn, 'file-change').items
                if row.mutation_confirmed} == {('delete', str(source)), ('write', str(destination))}
        adapter = RepositorySymbolMemoryAdapter(conn)
        assert adapter.sync(session_ids={'file-change'})['indexed'] == 1
        facts = MemoryService(conn, maintain_search_index=False).select_context('Where is completed_operation?', path=root)
        assert 'renamed.py' in facts[0]['context_content']


@pytest.mark.parametrize('change', [None, {'type': []}, {'type': {}}, {'type': 'unknown'},
                                    {'type': 'update', 'move_path': []}])
def test_malformed_native_change_metadata_is_ignored(change):
    from reflect.parsing import _codex_file_change_attrs

    assert list(_codex_file_change_attrs({'type': 'FileChange', 'status': 'completed',
                                        'changes': {'worker.py': change}})) == []


def test_untrusted_file_operation_hint_cannot_break_file_activity(tmp_path):
    root, source = project(tmp_path)
    path = tmp_path / 'native.jsonl'
    write_records(path, records(root, {str(source): {'type': 'update'}}))
    with closing(connect_sqlite(tmp_path / 'reflect.db')) as conn:
        migrate(conn)
        load(conn, path)
        conn.execute('''UPDATE steps SET raw_attrs_json=json_set(raw_attrs_json,
                     '$."reflect.file.operation"',json('[]'))
                     WHERE json_extract(raw_attrs_json,'$."gen_ai.client.hook.event"')='AfterFileEdit' ''')
        assert any(row.operation == 'edit' for row in read_file_activity(conn, 'file-change').items)


def test_file_changes_outside_workspace_do_not_supply_repository_facts(tmp_path):
    root, _ = project(tmp_path)
    outside = tmp_path / 'outside.py'
    outside.write_text('def outside_operation(): pass\n')
    path = tmp_path / 'native.jsonl'
    write_records(path, records(root, {str(outside): {'type': 'update'}}))
    with closing(connect_sqlite(tmp_path / 'reflect.db')) as conn:
        migrate(conn)
        load(conn, path)
        adapter = RepositorySymbolMemoryAdapter(conn)
        assert adapter.sync(session_ids={'file-change'})['indexed'] == 0
        assert adapter.recall('Where is outside_operation?', path=root) == []


def test_mutation_hint_does_not_reclassify_a_read_hook(tmp_path):
    from reflect.store.ingest import _ingest_spans

    root, source = project(tmp_path)
    with closing(connect_sqlite(tmp_path / 'reflect.db')) as conn:
        migrate(conn)
        _ingest_spans(conn, source='read-hook', source_type='hook_jsonl', spans=[{
            'name': 'BeforeReadFile', 'traceId': 'trace', 'spanId': 'read',
            'start_time_ns': 1793527200000000000, 'end_time_ns': 1793527200000000000,
            'attributes': {'gen_ai.client.name': 'codex', 'session.id': 'read-session',
                           'gen_ai.client.hook.event': 'BeforeReadFile', 'code.workspace.root': str(root),
                           'gen_ai.client.file_path': str(source), 'reflect.file.operation': 'delete'},
        }])
        normalize_pending_raw_events(conn)
        row = read_file_activity(conn, 'read-session').items[0]
        assert row.operation == 'read' and not row.mutation_confirmed


def test_decoder_upgrade_repairs_only_codex_and_then_returns_to_idle(tmp_path, monkeypatch):
    import reflect.parsing as parsing
    import reflect.store.ingest as ingestion

    root, source = project(tmp_path)
    path = tmp_path / 'native.jsonl'
    write_records(path, records(root, {str(source): {'type': 'update'}}))
    with closing(connect_sqlite(tmp_path / 'reflect.db')) as conn:
        migrate(conn)
        with monkeypatch.context() as old:
            old.setattr(ingestion, 'NATIVE_DECODER_VERSION', 8)
            old.setattr(parsing, '_codex_file_change_attrs', lambda _item: iter(()), raising=False)
            load(conn, path)
        assert not read_file_activity(conn, 'file-change').items
        repaired = load(conn, path)
        assert repaired.get('replaced_native_events', 0) == 0
        assert repaired['inserted'] == 1
        assert repaired['skipped'] > 0
        assert any(row.mutation_confirmed for row in read_file_activity(conn, 'file-change').items)
        assert conn.execute('SELECT COUNT(*) FROM tool_calls').fetchone()[0] == 1
        assert load(conn, path)['unchanged'] == 1
        for agent in ('claude', 'cursor', 'gemini', 'opencode'):
            assert ingestion._source_decoder_version(f'native_session:{agent}:other', 'native_session') == 5
        assert ingestion._source_decoder_version('native_session:copilot:other', 'native_session') == 7


def test_scoped_capture_publishes_decoder_repair_without_changed_recording_hash(tmp_path, monkeypatch):
    import hashlib

    from reflect.application import ReflectApplication
    from reflect.evaluation.native import CapturedCodexSessions
    from reflect.evaluation.preflight import ContextPreflight

    root, source = project(tmp_path)
    capture = CapturedCodexSessions(tmp_path / 'captured')
    capture.root.mkdir()
    path = capture.root / 'native.jsonl'
    write_records(path, records(root, {str(source): {'type': 'update'}}))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    capture.manifest.write_text(json.dumps({'file-change': [{'path': str(path), 'sha256': digest}]}))
    monkeypatch.setattr('reflect.pricing._fetch_json_url', lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError('offline test')))
    db = tmp_path / 'reflect.db'
    with monkeypatch.context() as old:
        old.setattr('reflect.store.ingest.NATIVE_DECODER_VERSION', 8)
        old.setattr('reflect.parsing._codex_file_change_attrs', lambda _item: iter(()))
        before = capture.refresh(db)
    after = capture.refresh(db)
    assert after['generation'] != before['generation']
    with ReflectApplication(db).read() as service:
        result = ContextPreflight(service.conn).inspect('Where is completed_operation?', path=root)
        assert result.status == 'available' and len(result.memories) == 1
    assert capture.refresh(db)['generation'] == after['generation']
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest


def test_additive_upgrade_resumes_after_interruption_without_retiring_existing_steps(tmp_path, monkeypatch):
    import reflect.store.ingest as ingestion

    root, source = project(tmp_path)
    path = tmp_path / 'session.jsonl'
    changes = {str(source): {'type': 'update'}}
    write_records(path, records(root, {}))
    with closing(connect_sqlite(tmp_path / 'reflect.db')) as conn:
        migrate(conn)
        with monkeypatch.context() as old:
            old.setattr(ingestion, 'NATIVE_DECODER_VERSION', 8)
            load(conn, path)
        original = conn.execute('SELECT id,created_at FROM steps ORDER BY id').fetchall()
        write_records(path, records(root, changes))

        def interrupt(*args, **kwargs):
            raise InterruptedError

        with monkeypatch.context() as interrupted:
            interrupted.setattr(ingestion.SourceIngestionState, 'record', interrupt)
            with pytest.raises(InterruptedError):
                load(conn, path)
        assert conn.execute('SELECT decoder_version FROM source_ingestion_state').fetchone()[0] == 8
        assert load(conn, path)['inserted'] == 0
        assert set(original) < set(conn.execute('SELECT id,created_at FROM steps'))
        assert len(read_file_activity(conn, 'file-change').items) == 1
        assert load(conn, path)['unchanged'] == 1
