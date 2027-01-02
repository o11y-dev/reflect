from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from reflect.history.models import HistoryMessage, HistorySource
from reflect.history.store import HistoryStore
from scripts.evaluate_project_knowledge import Review, evaluate, sample


def test_exchange_respects_scope_consent_and_followups(tmp_path):
    store = HistoryStore(tmp_path / 'analytics.db')
    now = datetime.now(UTC)
    for name in ('first', 'other'):
        root = tmp_path / name
        root.mkdir()
        policy = store.configure(str(root), include_content=True)
        for parent in ('', 'parent'):
            source = HistorySource('codex', name + parent, root / 'a.jsonl', str(root), parent_id=parent)
            messages = [
                ('user', 'Please review this MR'), ('assistant', 'Checking'),
                ('assistant', 'See lib/worker.py'), ('user', 'And now?'), ('assistant', 'See lib/later.py'),
            ]
            store.publish(source, [
                HistoryMessage(i, role, text, (now - timedelta(minutes=10-i)).isoformat())
                for i, (role, text) in enumerate(messages)
            ], epoch=policy.epoch, checkpoint={})
    with store.open() as db:
        reviews = sample(db, root, 100)
        assert len(reviews) == 1
        assert reviews[0].references == {'lib/worker.py'}
        assert reviews[0].workflow == 'change_review'
    store.configure(str(root), include_content=False)
    with store.open() as db, pytest.raises(ValueError, match='consent'):
        sample(db, root, 100)


def test_retrieval_compares_against_recent_without_future_or_supplied_answers(tmp_path):
    def case(start, end, question, reference):
        return Review('pcr', start, end, question, frozenset([reference]))

    reviews = [
        case(1, 2, 'PCR ingress', 'src/routes.py'),
        case(3, 4, 'PCR billing', 'src/pay.py'),
        case(5, 20, 'PCR ingress change', 'src/leak.py'),
        case(6, 7, 'PCR ingress change now', 'src/routes.py'),
        case(8, 9, 'PCR ingress change next', 'src/leak.py'),
        case(10, 11, 'PCR billing src/pay.py', 'src/pay.py'),
    ]
    preflight = SimpleNamespace(inspect=lambda *a, **kw: SimpleNamespace(status='empty'))
    result = evaluate(reviews, preflight, tmp_path)
    assert result['pcr'] == {
        'training': 3, 'targets': 3, 'prior_available': 3, 'scorable': 2,
        'any_prior_hits': 1, 'matched_hits': 1, 'recent_hits': 0, 'current_context_empty': 3,
    }
    assert 'src/' not in str(result)
