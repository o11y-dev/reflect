"""Local initialization must finish before any invocation reservation or process."""

import sqlite3
import sys

import pytest

from reflect.evaluation.discovery import DiscoveryInvocation
from reflect.store.evaluations import EvaluationIndex


def test_discovery_initializes_fresh_index_before_reserving(tmp_path):
    index = EvaluationIndex(tmp_path / "fresh.db")
    reserved = []

    def reserve(receipt):
        with sqlite3.connect(index.path.as_uri() + "?mode=ro", uri=True) as conn:
            assert conn.execute("SELECT COUNT(*) FROM discovery_receipts").fetchone()[0] == 0
        reserved.append(receipt.id)

    invocation = DiscoveryInvocation(index, root=tmp_path / "receipts", requested_model=None,
                                     before_invocation=reserve)
    result = invocation.run([sys.executable, "-c", "print('[]')"], prompt="Local fixture only",
                            evidence={}, cwd=tmp_path, bounded=True, output_format="plain")
    assert result.returncode == 0
    assert reserved == [invocation.receipt_id]
    assert index.receipt(invocation.receipt_id).status == "completed"


def test_discovery_migration_failure_does_not_reserve_or_start(tmp_path, monkeypatch):
    index = EvaluationIndex(tmp_path / "fresh.db")
    reserved = []

    def unavailable():
        raise sqlite3.OperationalError("local setup unavailable")

    monkeypatch.setattr(index, "migrate", unavailable)
    invocation = DiscoveryInvocation(index, root=tmp_path / "receipts", requested_model=None,
                                     before_invocation=lambda receipt: reserved.append(receipt.id))
    with pytest.raises(sqlite3.OperationalError, match="local setup unavailable"):
        invocation.run([sys.executable, "-c", "print('[]')"], prompt="Local fixture only",
                       evidence={}, cwd=tmp_path, bounded=True, output_format="plain")
    assert reserved == []
    assert not invocation.directory.exists()


@pytest.mark.parametrize('receipt_id', ['../escape', '/absolute', '.', '..', 'nested/name',
                                       r'nested\name', 'bad\nname', 'x' * 129])
def test_discovery_rejects_unsafe_receipt_ids_before_any_io(tmp_path, receipt_id):
    index = EvaluationIndex(tmp_path / 'fresh.db')
    reserved = []
    with pytest.raises(ValueError, match='receipt ID'):
        DiscoveryInvocation(index, root=tmp_path / 'receipts', requested_model=None,
                            receipt_id=receipt_id, before_invocation=lambda receipt: reserved.append(receipt.id))
    assert reserved == []
    assert not index.path.exists()
    assert not (tmp_path / 'receipts').exists()


def test_discovery_preserves_a_valid_operator_receipt_id_without_io(tmp_path):
    invocation = DiscoveryInvocation(EvaluationIndex(tmp_path / 'fresh.db'),root=tmp_path / 'receipts',
                                     requested_model=None,receipt_id='discovery_a.1-b')
    assert invocation.directory == tmp_path / 'receipts/discovery_a.1-b'
    assert not invocation.directory.exists()
