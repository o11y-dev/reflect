import json
import os
import shutil
import sqlite3

import pytest

from reflect.store.snapshots import PublishedSnapshotStore, SnapshotCapacityError
from reflect.store.sqlite import connect_sqlite, mark_snapshot


def store(tmp_path):
    from reflect.store.migrate import migrate

    path = tmp_path / 'reflect.db'
    conn = connect_sqlite(path)
    migrate(conn)
    conn.execute('CREATE TABLE facts(value TEXT)')
    conn.execute("INSERT INTO facts VALUES ('old')")
    mark_snapshot(conn, ready=True)
    conn.close()
    return path


def test_completed_generation_remains_readable_during_refresh(tmp_path):
    path = store(tmp_path)
    snapshots = PublishedSnapshotStore(path, reserve_bytes=0)
    first = snapshots.publish(evidence_revision='first')
    with snapshots.acquire() as pinned:
        writer = connect_sqlite(path)
        mark_snapshot(writer, ready=False)
        writer.execute("UPDATE facts SET value='new'")
        writer.commit()
        with pytest.raises(sqlite3.OperationalError):
            snapshots.publish(evidence_revision='first')
        assert snapshots.current() == first
        with sqlite3.connect(pinned.path.as_uri() + '?immutable=1', uri=True) as reader:
            assert reader.execute('SELECT value FROM facts').fetchone() == ('old',)
        mark_snapshot(writer, ready=True)
        writer.close()
        second = snapshots.publish(evidence_revision='second')
        assert second.generation != first.generation
        assert pinned.path.exists()
    assert snapshots.current() == second


def test_noop_publication_reuses_generation(tmp_path):
    snapshots = PublishedSnapshotStore(store(tmp_path), reserve_bytes=0)
    first = snapshots.publish(evidence_revision='first')
    writer = connect_sqlite(snapshots.db_path)
    mark_snapshot(writer, ready=True)
    writer.close()
    assert snapshots.publish(evidence_revision='first') == first


def test_low_disk_preserves_current_generation(tmp_path, monkeypatch):
    path = store(tmp_path)
    snapshots = PublishedSnapshotStore(path, reserve_bytes=0)
    first = snapshots.publish(evidence_revision='first')
    writer = connect_sqlite(path)
    mark_snapshot(writer, ready=True)
    writer.close()
    monkeypatch.setattr(snapshots, '_check_space', lambda additional=0: (_ for _ in ()).throw(SnapshotCapacityError('disk reserve')))
    with pytest.raises(SnapshotCapacityError):
        snapshots.publish(evidence_revision='second')
    assert snapshots.current() == first


def test_leased_generations_bound_publication(tmp_path):
    from contextlib import ExitStack
    path = store(tmp_path)
    snapshots = PublishedSnapshotStore(path, reserve_bytes=0)
    with ExitStack() as stack:
        for revision in range(3):
            writer = connect_sqlite(path)
            mark_snapshot(writer, ready=True)
            writer.close()
            snapshots.publish(evidence_revision=str(revision))
            stack.enter_context(snapshots.acquire())
        writer = connect_sqlite(path)
        mark_snapshot(writer, ready=True)
        writer.close()
        with pytest.raises(SnapshotCapacityError, match='leased'):
            snapshots.publish(evidence_revision='fourth')
    snapshots.publish(evidence_revision='fourth')


def test_interrupted_builds_are_reclaimed_before_publication(tmp_path):
    snapshots = PublishedSnapshotStore(store(tmp_path), reserve_bytes=0)
    snapshots.directory.mkdir()
    abandoned = snapshots.directory / '.generation.partial.backup.partial'
    abandoned.write_bytes(b'interrupted backup')
    snapshots.publish(evidence_revision='first')
    assert not abandoned.exists()


def test_generation_directory_is_durable_before_manifest_switch(tmp_path, monkeypatch):
    path = store(tmp_path)
    snapshots = PublishedSnapshotStore(path, reserve_bytes=0)
    first = snapshots.publish(evidence_revision='first')
    writer = connect_sqlite(path)
    mark_snapshot(writer, ready=True)
    writer.close()
    original = snapshots._sync_directory
    calls = []

    def sync():
        calls.append(snapshots.current())
        original()

    monkeypatch.setattr(snapshots, '_sync_directory', sync)
    second = snapshots.publish(evidence_revision='second')
    assert calls == [first, second]


def test_explicit_generation_can_be_acquired_after_new_publication(tmp_path):
    snapshots = PublishedSnapshotStore(store(tmp_path), reserve_bytes=0)
    first = snapshots.publish(evidence_revision='first')
    with snapshots.acquire(first):
        second = snapshots.publish(evidence_revision='second')
        with snapshots.acquire(first) as selected:
            assert selected.generation == first.generation
            assert selected.generation != second.generation


def test_nested_explicit_generation_mismatch_is_rejected(tmp_path):
    from reflect.store.snapshots import SnapshotReadContext

    path = store(tmp_path)
    snapshots = PublishedSnapshotStore(path, reserve_bytes=0)
    first = snapshots.publish(evidence_revision='first')
    with SnapshotReadContext(path, snapshot=first):
        second = snapshots.publish(evidence_revision='second')
        with pytest.raises(ValueError, match='same published generation'), SnapshotReadContext(path, snapshot=second):
            pass
        with SnapshotReadContext(path, snapshot=first) as nested:
            assert nested.snapshot == first


@pytest.mark.parametrize('copy_mode', ['backup', 'metadata_clone'])
def test_noop_reclaims_released_generation_and_abandoned_partial(tmp_path, monkeypatch, copy_mode):
    snapshots = PublishedSnapshotStore(store(tmp_path), reserve_bytes=0)
    if copy_mode == 'metadata_clone':
        def clone(target):
            # Model clonefile's preserved metadata without requiring a Mac.
            shutil.copy2(snapshots.db_path, target)
            return True

        monkeypatch.setattr(snapshots, '_clone', clone)
    first = snapshots.publish(evidence_revision='first')
    with snapshots.acquire(first):
        second = snapshots.publish(evidence_revision='second')
        current = snapshots.publish(evidence_revision='third')
        assert snapshots.publish(evidence_revision='third') == current
        assert first.path.exists()
        assert second.path.exists(), 'The immediate predecessor must survive an older lease'
    partial = snapshots.directory / 'interrupted.partial'
    partial.write_bytes(b'unfinished')
    assert snapshots.publish(evidence_revision='third') == current
    assert not partial.exists() and not first.path.exists()
    assert current.path.exists() and second.path.exists()


def test_retention_uses_publication_order_after_file_times_change(tmp_path):
    snapshots = PublishedSnapshotStore(store(tmp_path), reserve_bytes=0)
    first = snapshots.publish(evidence_revision='first')
    with snapshots.acquire(first):
        second = snapshots.publish(evidence_revision='second')
        current = snapshots.publish(evidence_revision='third')
    stamp = current.path.stat().st_mtime_ns
    os.utime(first.path, ns=(stamp + 60_000_000_000, stamp + 60_000_000_000))
    assert snapshots.publish(evidence_revision='third') == current
    assert not first.path.exists()
    assert second.path.exists() and current.path.exists()


def test_legacy_manifest_keeps_uncertain_predecessors_until_next_publication(tmp_path):
    snapshots = PublishedSnapshotStore(store(tmp_path), reserve_bytes=0)
    first = snapshots.publish(evidence_revision='first')
    with snapshots.acquire(first):
        second = snapshots.publish(evidence_revision='second')
        current = snapshots.publish(evidence_revision='third')
    data = json.loads(snapshots.manifest.read_text())
    data.pop('retained_generations', None)
    snapshots.manifest.write_text(json.dumps(data))
    for path in (first.path, second.path, current.path):
        os.utime(path, ns=(1_000_000_000, 1_000_000_000))
    assert snapshots.publish(evidence_revision='third') == current
    assert all(path.exists() for path in (first.path, second.path, current.path))
    upgraded = snapshots.manifest.read_bytes()
    assert snapshots.publish(evidence_revision='third') == current
    assert snapshots.manifest.read_bytes() == upgraded, 'Upgrade runs once, without renewing publication'
    newest = snapshots.publish(evidence_revision='fourth')
    assert not first.path.exists() and not second.path.exists()
    assert current.path.exists() and newest.path.exists()


def test_legacy_manifest_upgrade_failure_preserves_readable_generations(tmp_path, monkeypatch):
    snapshots = PublishedSnapshotStore(store(tmp_path), reserve_bytes=0)
    first = snapshots.publish(evidence_revision='first')
    current = snapshots.publish(evidence_revision='second')
    data = json.loads(snapshots.manifest.read_text())
    data.pop('retained_generations', None)
    snapshots.manifest.write_text(json.dumps(data))

    def fail_sync():
        raise OSError('directory sync failed')

    monkeypatch.setattr(snapshots, '_sync_directory', fail_sync)
    with pytest.raises(OSError, match='directory sync failed'):
        snapshots.publish(evidence_revision='second')
    assert snapshots.current() == current
    assert not (snapshots.directory / 'current.partial').exists()
    for path in (first.path, current.path):
        with sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True) as reader:
            assert reader.execute('SELECT value FROM facts').fetchone() == ('old',)


@pytest.mark.parametrize('invalid', [None, 'not-a-list', ['../unexpected']])
def test_invalid_retention_manifest_does_not_collect_generations(tmp_path, invalid):
    snapshots = PublishedSnapshotStore(store(tmp_path), reserve_bytes=0)
    first = snapshots.publish(evidence_revision='first')
    current = snapshots.publish(evidence_revision='second')
    data = json.loads(snapshots.manifest.read_text())
    data['retained_generations'] = invalid
    snapshots.manifest.write_text(json.dumps(data))
    with pytest.raises(ValueError, match='retained generations'):
        snapshots.publish(evidence_revision='second')
    assert first.path.exists() and current.path.exists()


def test_legacy_upgrade_validates_references_before_persisting(tmp_path):
    snapshots = PublishedSnapshotStore(store(tmp_path), reserve_bytes=0)
    first = snapshots.publish(evidence_revision='first')
    current = snapshots.publish(evidence_revision='second')
    data = json.loads(snapshots.manifest.read_text())
    data.pop('retained_generations')
    snapshots.manifest.write_text(json.dumps(data))
    original_manifest = snapshots.manifest.read_bytes()
    unexpected = snapshots.directory / 'unexpected.db'
    unexpected.write_bytes(b'unknown artifact')
    with pytest.raises(ValueError, match='retained generations'):
        snapshots.publish(evidence_revision='second')
    assert snapshots.manifest.read_bytes() == original_manifest
    assert first.path.exists() and current.path.exists() and unexpected.exists()
    unexpected.unlink()
    assert snapshots.publish(evidence_revision='second') == current
