import asyncio
import json
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from click.testing import CliRunner
from test_dashboard_sql_api import _seed_sql_report_db

from reflect.backend_api import install_backend
from reflect.backend_client import API_VERSION, BackendClient, BackendEndpoint
from reflect.backend_lifecycle import BackendLocator
from reflect.backend_runtime import BackendJobRunner, action_store_path
from reflect.core import main
from reflect.dashboard_server import build_dashboard_app
from reflect.jobs import JobRegistry
from reflect.store.snapshots import PublishedSnapshotStore
from reflect.store.sqlite import connect_sqlite, mark_snapshot
from reflect.store.user_state import UserStateStore
from reflect.store.user_state_migration import UserStateMigration


@pytest.fixture
def product_backend(tmp_path, monkeypatch):
    db = tmp_path / 'reflect.db'
    _seed_sql_report_db(db)
    UserStateMigration(db, UserStateStore(action_store_path(db))).run()
    with closing(connect_sqlite(db)) as conn:
        mark_snapshot(conn, ready=True)
    PublishedSnapshotStore(db, reserve_bytes=0).publish(evidence_revision='first')
    runner = BackendJobRunner(db, refresh_arguments={'otlp_traces': None, 'include_native_sessions': False})
    runner.initialize_local_state()
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db)
    install_backend(app, runner, token='test', port=8765)
    transport = httpx.ASGITransport(app=app)
    endpoint = BackendEndpoint('http://127.0.0.1:8765', 'test', str(db))
    async def ensure(self):
        assert self.db_path == db.resolve()
        return endpoint
    monkeypatch.setattr(BackendLocator, 'ensure', ensure)
    original = BackendClient.__init__
    def client_init(self, target, **kwargs):
        original(self, target, transport=transport)
    monkeypatch.setattr(BackendClient, '__init__', client_init)
    monkeypatch.setenv('REFLECT_DB_PATH', str(db))
    return db, runner, BackendClient(endpoint)


def test_running_backend_can_be_read_without_writable_state(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from reflect.report_server import ReportServerDaemon

    monkeypatch.setenv('REFLECT_HOME', str(tmp_path))
    state = tmp_path / 'state'
    state.mkdir()
    db = state / 'reflect.db'
    lock = state / 'backend-start.lock'
    lock.touch()
    (state / 'backend.token').write_text('test-token')
    monkeypatch.setattr(ReportServerDaemon, 'status', lambda self: SimpleNamespace(
        running=True, db_path=db, url='http://127.0.0.1:8765/'))
    original_open = Path.open
    def read_only(path, mode='r', *args, **kwargs):
        if path.parent == state:
            assert mode in {'rb', 'r'}
        return original_open(path, mode, *args, **kwargs)
    monkeypatch.setattr(Path, 'open', read_only)
    monkeypatch.setattr('reflect.backend_lifecycle.instance_token', lambda *args: pytest.fail('write attempt'))
    async def identity(self, endpoint):
        assert endpoint.token == 'test-token'
    monkeypatch.setattr(BackendLocator, '_await_identity', identity)
    assert asyncio.run(BackendLocator(db).ensure()).database == str(db)


@pytest.mark.parametrize(('error', 'message'), [
    (PermissionError('permission denied'), 'permission denied'),
    (httpx.ReadTimeout(''), 'timed out (POST /api/usage)'),
])
def test_usage_cli_reports_backend_failure_without_traceback(monkeypatch, error, message):
    async def unavailable(self):
        raise error
    monkeypatch.setattr(BackendLocator, 'ensure', unavailable)
    result = CliRunner().invoke(main, ['usage', '--session', 'example', '--json'])
    assert result.exit_code == 1
    assert message in result.stderr
    assert not result.stdout


@pytest.mark.parametrize("view", ["applicability", "instructions"])
def test_compact_skill_views_share_one_read_model_across_api_mcp_and_cli(product_backend, view):
    import json

    from reflect.application import ReflectApplication
    from reflect.mcp import reflect_explain

    db, _, client = product_backend
    application = ReflectApplication(db)
    candidate = application.create_workflow(content={
        "slug": "bounded-check", "description": "Check the requested boundary",
        "steps": ["Inspect the boundary", "Run its check"],
        "verification": ["Inspect the actual result"], "abstain_when": ["The target differs"],
    })
    with application.read() as service:
        skill = service.skills.skill_for_candidate(candidate["id"])
        version = service.skills.show(skill.id).versions[0].id
    expected = asyncio.run(client.request("GET", f"/api/entities/{version}", params={"view": view}))
    assert expected["found"] is True
    assert asyncio.run(reflect_explain(version, view=view)) == expected
    cli = CliRunner().invoke(main, [
        "skills", "show", version, "--view", view, "--json", "--db-path", str(db),
    ])
    assert cli.exit_code == 0, cli.output
    assert json.loads(cli.output) == expected


def test_partial_skill_search_is_shared_by_api_cli_and_mcp_without_selecting(product_backend):
    from reflect.application import ReflectApplication
    from reflect.inspection import SkillMatchMode
    from reflect.mcp import reflect_skills

    db, _, client = product_backend
    application = ReflectApplication(db)
    application.create_workflow(content={
        'slug': 'preserve-literal-fields', 'description': 'Preserve literal field whitespace',
        'steps': ['Do not trim the input'], 'verification': ['Check the round trip'], 'abstain_when': [],
    })
    query = 'pydantic preserve whitespace literal instructions envelope validation JSON roundtrip'
    strict = asyncio.run(client.request('GET', '/api/skill-search', params={'query': query}))
    assert strict['count'] == 0
    expected = asyncio.run(client.request('GET', '/api/skill-search', params={
        'query': query, 'match_mode': 'any_terms', 'lifecycle': 'pending',
    }))
    from reflect.backend_client import BackendError
    with pytest.raises(BackendError) as rejected:
        asyncio.run(client.request('GET', '/api/skill-search', params={'query': query, 'match_mode': 'semantic'}))
    assert rejected.value.status_code == 422
    assert expected['count'] == 1
    assert expected['applicability_state'] == 'unassessed'
    assert expected['matched_query_terms'] == {expected['skills'][0]['id']: ['preserve', 'whitespace', 'literal']}
    assert 'content_markdown' not in json.dumps(expected)
    assert asyncio.run(reflect_skills(query=query, match_mode=SkillMatchMode.ANY_TERMS, lifecycle='pending')) == expected
    arguments = ['skills', '--query', query, '--match-mode', 'any_terms', '--status', 'pending', '--db-path', str(db)]
    cli = CliRunner().invoke(main, [*arguments, '--json'])
    assert cli.exit_code == 0, cli.output
    assert json.loads(cli.output) == expected
    human = CliRunner().invoke(main, arguments)
    assert human.exit_code == 0, human.output
    assert 'applicability unassessed' in human.output
    assert 'matched terms: preserve, whitespace, literal' in human.output
    with application.read() as service:
        assert service.conn.execute('SELECT COUNT(*) FROM mcp_task_runs').fetchone()[0] == 0
        assert service.conn.execute('SELECT COUNT(*) FROM skill_usage').fetchone()[0] == 0


def test_usage_cli_mcp_and_api_share_evidence_during_writer(product_backend):
    from reflect.mcp import reflect_usage
    db, _, client = product_backend
    with closing(connect_sqlite(db)) as writer:
        writer.execute('BEGIN IMMEDIATE')
        expected = asyncio.run(client.request('POST', '/api/usage', body={'global_scope': True, 'period': 'all'}))
        mcp = asyncio.run(reflect_usage(global_scope=True, period='all'))
        cli = CliRunner().invoke(main, ['usage', '--global', '--period', 'all', '--json', '--db-path', str(db)])
        assert cli.exit_code == 0, cli.output
        import json
        actual = json.loads(cli.output)
        assert actual['totals'] == expected['totals'] == mcp['totals']
        writer.rollback()


def test_refresh_cli_waits_for_durable_job_by_default(product_backend, monkeypatch):
    from reflect.backend_runtime import _execute_job
    from reflect.mcp import reflect_jobs
    db, runner, _ = product_backend
    spool = db.parent / 'otlp'
    spool.mkdir()
    traces = spool / 'otel-traces.active.jsonl'
    traces.touch()
    spans = db.parent / 'spans'
    spans.mkdir()

    def execute_waiting_job(_db, job_id):
        assert runner.jobs.claim(job_id, owner='test')
        _execute_job(db, runner.jobs.path, job_id, 'test')
        return runner.jobs.get(job_id).response()

    monkeypatch.setattr('reflect.cli.backend.wait_for_job', execute_waiting_job)
    result = CliRunner().invoke(main, [
        'refresh', '--no-native-sessions', '--json', '--db-path', str(db),
        '--otlp-traces', str(traces), '--spans-dir', str(spans),
    ])
    assert result.exit_code == 0, result.output
    import json
    payload = json.loads(result.output)
    assert payload['state'] == 'succeeded'
    assert JobRegistry(runner.jobs.path).get(payload['job_id']).kind == 'refresh'
    inspected = asyncio.run(reflect_jobs(payload['job_id']))
    assert inspected['job_id'] == payload['job_id']
    assert inspected['state'] == 'succeeded'


def test_refresh_cli_can_return_queued_job_without_waiting(product_backend):
    from reflect.mcp import reflect_jobs
    db, runner, _ = product_backend
    result = CliRunner().invoke(main, ['refresh', '--no-wait', '--no-native-sessions', '--json', '--db-path', str(db)])
    assert result.exit_code == 0, result.output
    import json
    payload = json.loads(result.output)
    assert payload['state'] == 'queued'
    assert JobRegistry(runner.jobs.path).get(payload['job_id']).kind == 'refresh'
    inspected = asyncio.run(reflect_jobs(payload['job_id']))
    assert inspected['state'] == 'queued'


def test_invalid_long_operation_arguments_never_queue(product_backend):
    db, runner, client = product_backend
    from reflect.backend_client import BackendError
    with pytest.raises(BackendError) as exc:
        asyncio.run(client.request('POST', '/api/refresh', body={'execute': 'arbitrary shell'}))
    assert exc.value.status_code == 422
    assert runner.jobs.list() == []


def test_product_clients_do_not_open_sqlite():
    import ast
    root = Path(__file__).parents[1] / 'src/reflect'
    paths = [root / name for name in ('core.py', 'mcp.py', 'shell_completion.py')]
    paths.extend((root / 'cli').glob('*.py'))
    prohibited = ('sqlite3', 'reflect.store', 'reflect.application', 'reflect.preparation_pipeline')
    for path in paths:
        tree = ast.parse(path.read_text())
        imports = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                imports.append(node.module or '')
            elif isinstance(node, ast.Import):
                imports.extend(alias.name for alias in node.names)
        assert not [module for module in imports if module.startswith(prohibited)], path



def test_created_workflow_can_be_applied_then_measured_after_refresh(product_backend, tmp_path):
    import subprocess

    from reflect.backend_runtime import _execute_job
    db, runner, client = product_backend
    root = tmp_path / 'project'
    root.mkdir()
    subprocess.run(['git', 'init', '-q', str(root)], check=True)
    created = asyncio.run(client.request('POST', '/api/workflows', body={'content': {
        'slug':'measure-saved-work', 'description':'Verify changed work', 'steps':['Run checks'],
        'verification':['Tests pass'], 'abstain_when':[]}}))
    with closing(connect_sqlite(db)) as writer:
        writer.execute('BEGIN IMMEDIATE')
        applied = asyncio.run(client.request('POST', f"/api/workflows/{created['id']}/apply", body={'project_root':str(root)}))
        assert Path(applied['target_path']).exists()
        writer.rollback()
    job = runner.jobs.submit('refresh', {'otlp_traces': None, 'include_native_sessions': False})
    runner.jobs.claim(job.job_id, owner='test-writer')
    _execute_job(db, runner.jobs.path, job.job_id, 'test-writer')
    assert runner.jobs.get(job.job_id).state == 'succeeded', runner.jobs.get(job.job_id).error
    payload = asyncio.run(client.request('GET', '/api/impact-checks', params={'workflow_id': created['id']}))
    assert payload['count'] >= 1
    assert all(check['verdict'] != 'improved' for check in payload['impact_checks'])


def test_task_events_remain_durable_until_published(product_backend, tmp_path):
    from reflect.backend_runtime import _execute_job
    from reflect.mcp import reflect_complete, reflect_context, reflect_task_status
    from reflect.task_inbox import TaskEventInbox
    db, runner, _ = product_backend
    started = asyncio.run(reflect_context('Inspect current source and verify changes', path=str(tmp_path)))
    task_id = started['task_run_id']
    with closing(connect_sqlite(db)) as writer:
        writer.execute('BEGIN IMMEDIATE')
        completed = asyncio.run(reflect_complete(task_id, outcome='success', verification_passed=True))
        assert completed['tracking_state'] == 'accepted_pending'
        writer.rollback()
    inbox = TaskEventInbox(db)
    inbox.drain()
    assert inbox._path(task_id).exists()
    assert asyncio.run(reflect_task_status(task_id))['tracking_state'] == 'accepted_pending'
    job = runner.jobs.queued()
    runner.jobs.claim(job.job_id, owner='projector')
    _execute_job(db, runner.jobs.path, job.job_id, 'projector')
    assert runner.jobs.get(job.job_id).state == 'succeeded', runner.jobs.get(job.job_id).error
    assert not inbox._path(task_id).exists()
    assert asyncio.run(reflect_task_status(task_id))['status'] == 'completed'


def test_exact_skill_choice_is_shared_by_cli_api_and_mcp_without_implicit_use(product_backend, tmp_path):
    from reflect.application import ReflectApplication
    from reflect.backend_runtime import _execute_job
    from reflect.mcp import reflect_complete, reflect_context, reflect_explain, reflect_skills

    db, runner, client = product_backend
    app = ReflectApplication(db)
    candidate = app.create_workflow(content={
        'slug': 'chosen-boundary-check', 'description': 'Check input boundaries',
        'steps': ['Preserve the contract'],
        'verification': ['Run the contract check'], 'abstain_when': ['The input is already correct'],
    })['id']
    with app.workflow_action(candidate, action_kind='apply') as service:
        service.workflows.apply(candidate, project_root=tmp_path)
        service.skills.sync_workflow_candidates([candidate])
    registry = asyncio.run(reflect_skills(query='chosen-boundary-check'))
    version = registry['skills'][0]['current_version_id']
    preview = asyncio.run(reflect_explain(version, view='applicability'))['entity']
    assert preview['applicability_state'] == 'unassessed'
    assert preview['preconditions'] == []
    assert preview['abstain_when'] == ['The input is already correct']
    expected = asyncio.run(reflect_explain(version, view='instructions'))['entity']['version']
    with app.read() as read:
        assert read.conn.execute('SELECT COUNT(*) FROM mcp_task_runs').fetchone()[0] == 0
        session = read.conn.execute('SELECT id FROM sessions ORDER BY id LIMIT 1').fetchone()[0]
    unselected = asyncio.run(reflect_context('Check input boundaries', path=str(tmp_path), runtime_session_id=session))
    assert unselected['selected_skills'] == unselected['guidance'] == []
    asyncio.run(reflect_complete(unselected['task_run_id'], outcome='success', verification_passed=True))
    job = runner.jobs.queued()
    assert runner.jobs.claim(job.job_id, owner='selection-test')
    _execute_job(db, runner.jobs.path, job.job_id, 'selection-test')
    assert runner.jobs.get(job.job_id).state == 'succeeded'
    with app.read() as read:
        assert read.conn.execute('SELECT COUNT(*) FROM skill_usage').fetchone()[0] == 0
        assert read.conn.execute('SELECT COUNT(*) FROM mcp_task_runs').fetchone()[0] == 1
    body = {'question': 'ZXQ', 'path': str(tmp_path), 'skill_version_id': version, 'memory_limit': 0}
    api = asyncio.run(client.request('POST', '/api/answers', body=body))
    cli = CliRunner().invoke(main, ['ask', 'ZXQ', '--path', str(tmp_path), '--skill-version', version,
                                  '--db-path', str(db), '--json'])
    assert cli.exit_code == 0, cli.output
    mcp = asyncio.run(reflect_context('ZXQ', path=str(tmp_path), skill_version_id=version,
                                    memory_limit=0, runtime_session_id=session))
    for answer in (api, json.loads(cli.output), mcp):
        assert answer['workflow_id'] == candidate
        assert answer['guidance'] == []
        assert len(answer['selected_skills']) == 1
        selected = answer['selected_skills'][0]
        assert selected['version_id'] == version
        assert selected['content_hash'] == expected['content_hash']
        assert selected['instructions'] == expected['content_markdown']
        assert selected['applicability_basis'] == 'caller_selected'
    asyncio.run(reflect_complete(mcp['task_run_id'], outcome='success', verification_passed=True,
                                runtime_session_id=session))
    job = runner.jobs.queued()
    assert runner.jobs.claim(job.job_id, owner='selection-test')
    _execute_job(db, runner.jobs.path, job.job_id, 'selection-test')
    assert runner.jobs.get(job.job_id).state == 'succeeded'
    with app.read() as read:
        row = read.conn.execute('SELECT selected_skills_json FROM mcp_task_runs WHERE id=?', (mcp['task_run_id'],)).fetchone()
        assert json.loads(row[0])[0]['applicability_basis'] == 'caller_selected'
        usage = read.conn.execute('SELECT state, evidence_json FROM skill_usage').fetchall()
        assert len(usage) == 1 and usage[0][0] == 'reported'
        assert json.loads(usage[0][1])['applicability_basis'] == 'caller_selected'


def test_mcp_reviewed_rollback_of_active_workflow(product_backend, tmp_path):
    import subprocess

    from reflect.mcp import reflect_apply_change, reflect_review_change
    db, _, client = product_backend
    root = tmp_path / 'rollback-project'
    root.mkdir()
    subprocess.run(['git', 'init', '-q', str(root)], check=True)
    created = asyncio.run(client.request('POST', '/api/workflows', body={'content': {
        'slug':'review-rollback', 'description':'Review rollback', 'steps':['Verify rollback'],
        'verification':[], 'abstain_when':[]}}))
    applied = asyncio.run(client.request('POST', f"/api/workflows/{created['id']}/apply", body={'project_root':str(root)}))
    review = asyncio.run(reflect_review_change('rollback_workflow', created['id'], project_root=str(root)))
    assert review['action'] == 'rollback_workflow'
    assert review['target_path'] == applied['target_path']
    rolled_back = asyncio.run(reflect_apply_change(review['approval_token']))
    assert rolled_back['state'] == 'applied'
    assert not Path(applied['target_path']).exists()


def test_successive_task_projections_publish_each_receipt(product_backend, tmp_path):
    from reflect.backend_runtime import _execute_job
    from reflect.mcp import reflect_complete, reflect_context, reflect_task_status
    from reflect.task_inbox import TaskEventInbox
    db, runner, _ = product_backend
    started = asyncio.run(reflect_context('Verify task projection generations', path=str(tmp_path)))
    first = runner.jobs.queued()
    runner.jobs.claim(first.job_id, owner='projector')
    _execute_job(db, runner.jobs.path, first.job_id, 'projector')
    generation = PublishedSnapshotStore(db).current().generation
    asyncio.run(reflect_complete(started['task_run_id'], outcome='success', verification_passed=True))
    second = runner.jobs.queued()
    runner.jobs.claim(second.job_id, owner='projector')
    _execute_job(db, runner.jobs.path, second.job_id, 'projector')
    assert runner.jobs.get(second.job_id).state == 'succeeded', runner.jobs.get(second.job_id).error
    assert PublishedSnapshotStore(db).current().generation != generation
    assert not TaskEventInbox(db)._path(started['task_run_id']).exists()
    assert asyncio.run(reflect_task_status(started['task_run_id']))['status'] == 'completed'


def test_completion_arriving_after_drain_gets_successor(product_backend, tmp_path, monkeypatch):
    from reflect.backend_runtime import _execute_job
    from reflect.mcp import reflect_complete, reflect_context, reflect_task_status
    from reflect.task_inbox import TaskEventInbox
    db, runner, _ = product_backend
    started = asyncio.run(reflect_context('Task projection race', path=str(tmp_path)))
    original = TaskEventInbox.drain
    injected = False
    def drain(inbox, **kwargs):
        nonlocal injected
        original(inbox, **kwargs)
        if not injected:
            injected = True
            asyncio.run(reflect_complete(started['task_run_id'], outcome='success'))
    monkeypatch.setattr(TaskEventInbox, 'drain', drain)
    first = runner.jobs.queued()
    runner.jobs.claim(first.job_id, owner='projector')
    _execute_job(db, runner.jobs.path, first.job_id, 'projector')
    successor = runner.jobs.queued()
    assert successor is not None and successor.job_id != first.job_id
    runner.jobs.claim(successor.job_id, owner='projector')
    _execute_job(db, runner.jobs.path, successor.job_id, 'projector')
    assert runner.jobs.get(successor.job_id).state == 'succeeded'
    assert asyncio.run(reflect_task_status(started['task_run_id']))['status'] == 'completed'
    assert not TaskEventInbox(db)._path(started['task_run_id']).exists()


def test_projection_backlog_over_batch_limit_finishes(product_backend, tmp_path):
    from uuid import uuid4

    from reflect.application import ReflectApplication
    from reflect.backend_resources import ProductResources
    from reflect.backend_runtime import _execute_job
    from reflect.task_inbox import TaskEventInbox
    db, runner, _ = product_backend
    resources = ProductResources(ReflectApplication(db), runner)
    with resources.context() as service:
        _, start = service.prepare_task(question='Batch projection', path=tmp_path)
    inbox = TaskEventInbox(db)
    identifiers = []
    for _ in range(101):
        identifier = 'mcp_task_' + uuid4().hex
        identifiers.append(identifier)
        inbox.start(start.model_copy(update={'task_run_id': identifier}))
    runner.jobs.submit('task_projection', {})
    for _ in range(2):
        job = runner.jobs.queued()
        assert job is not None
        runner.jobs.claim(job.job_id, owner='projector')
        _execute_job(db, runner.jobs.path, job.job_id, 'projector')
        assert runner.jobs.get(job.job_id).state == 'succeeded', runner.jobs.get(job.job_id).error
    assert runner.jobs.queued() is None
    assert inbox.health()['pending_count'] == 0
    assert all(not inbox._path(identifier).exists() for identifier in identifiers)


def test_product_usage_never_infers_backend_session(product_backend, monkeypatch):
    from reflect.backend_client import BackendError
    _, _, client = product_backend
    monkeypatch.setenv('CODEX_THREAD_ID', 'backend-is-not-the-caller')
    with pytest.raises(BackendError) as exc:
        asyncio.run(client.request('POST', '/api/usage', body={}))
    assert exc.value.status_code == 422


@pytest.mark.parametrize('maintenance', [False, True])
def test_skill_discovery_maintenance_option_queues_exact_mode(product_backend, tmp_path, maintenance):
    _, runner, client = product_backend
    response = asyncio.run(client.request('POST', '/api/skills/discover', body={
        'agent': 'claude', 'project_root': str(tmp_path), 'maintenance': maintenance,
    }))
    job = runner.jobs.get(response['job_id'])
    assert ('maintenance' in job.arguments) is maintenance
    assert job.arguments.get('maintenance', False) is maintenance
    assert job.state.value == 'queued'


def test_skill_maintenance_import_rejected_before_a_job_is_queued(product_backend, tmp_path):
    from reflect.backend_client import BackendError
    _, runner, client = product_backend
    with pytest.raises(BackendError) as exc:
        asyncio.run(client.request('POST', '/api/skills/discover', body={
            'agent': 'claude', 'project_root': str(tmp_path), 'maintenance': True, 'demo': True,
        }))
    assert exc.value.status_code == 422
    assert runner.jobs.queued(agent=True) is None


def test_automatic_learning_receipt_shared_by_mcp_api_and_cli(product_backend, tmp_path, monkeypatch):
    from reflect.mcp import reflect_complete, reflect_context, reflect_explain, reflect_task_status
    from tests.backend_helpers import execute_job

    db, runner, client = product_backend
    def forbidden(*args, **kwargs):
        raise AssertionError('Completion must not invoke a model')
    monkeypatch.setattr('reflect.evaluation.discovery.DiscoveryInvocation.run', forbidden)
    started = asyncio.run(reflect_context('Inspect local evidence.', path=str(tmp_path),
        runtime_session_id='unobserved-session', runtime_agent='codex'))
    task_id = started['task_run_id']
    asyncio.run(reflect_complete(task_id, 'success', verification_passed=True))
    job = runner.jobs.queued()
    assert job.kind == 'task_projection'
    execute_job(runner, job.job_id)
    status = asyncio.run(reflect_task_status(task_id))
    receipt_id = status['learning_assessment_id']
    assert receipt_id.startswith('skill_learning_')
    from_task = asyncio.run(reflect_explain(task_id))['entity']['learning']
    from_receipt = asyncio.run(reflect_explain(receipt_id))['entity']
    direct = asyncio.run(client.request('GET', '/api/entities/' + receipt_id))['entity']
    assert from_task == from_receipt == direct
    assert direct['decisions'][0]['action'] == 'abstain' and direct['authoring_started'] is False
    assert direct['independent_acceptance'] == 'unknown' and direct['instruction_authority'] == 'none'
    jobs_before = len(runner.jobs.list())
    cli = CliRunner().invoke(main, ['skills', 'learning', task_id, '--json', '--db-path', str(db)])
    assert cli.exit_code == 0, cli.output
    assert json.loads(cli.output) == direct
    assert len(runner.jobs.list()) == jobs_before
    assert not any(job.kind == 'skill_discovery' for job in runner.jobs.list())


@pytest.mark.parametrize('mutate_source', [False, True])
def test_text_only_ai_diagnosis_is_shared_by_backend_cli_mcp_and_agent_queue(product_backend, tmp_path, monkeypatch, mutate_source):
    from reflect.diagnostics.client import TextDiagnosticClient
    from reflect.mcp import reflect_diagnostics
    from reflect.store.evidence_revision import install_evidence_revision_tracking
    from tests.backend_helpers import execute_job
    from tests.improvements.test_procedures import seed_execution

    db, runner, client = product_backend
    with closing(connect_sqlite(db)) as conn:
        install_evidence_revision_tracking(conn)
        conn.execute("INSERT OR IGNORE INTO agents(id,name,created_at,updated_at) VALUES('agent','codex','2026-11-08','2026-11-08')")
        conn.execute("INSERT OR IGNORE INTO repos(id,full_name,created_at,updated_at) VALUES('repo','example/diagnostic','2026-11-08','2026-11-08')")
        conn.execute("INSERT OR IGNORE INTO task_archetypes(id,name,description,created_at,updated_at) VALUES('implementation','implementation','Fixture task','2026-11-08','2026-11-08')")
        conn.execute("INSERT INTO workspaces(id,root_path,path_hash,label,repo_id,source_key,confidence,raw_json,created_at,updated_at) VALUES('diagnostic-workspace',?,'diagnostic','Diagnostic fixture','repo','fixture',1,'{}','2026-11-08','2026-11-08')", (str(tmp_path),))
        for index in range(100, 103):
            uid = seed_execution(conn, index)
            conn.execute("UPDATE sessions SET workspace_id='diagnostic-workspace' WHERE id=?", (f'session-{index}',))
            conn.execute("UPDATE execution_units SET workspace_id='diagnostic-workspace' WHERE id=?", (uid,))
        mark_snapshot(conn, ready=True)
        conn.commit()
    PublishedSnapshotStore(db, reserve_bytes=0).publish(evidence_revision='scripted-ai-source')
    monkeypatch.setenv('OPENAI_API_KEY', 'scripted-key')
    calls = []
    async def complete(self, prompt):
        packet = json.loads(prompt)['evidence']
        ids = [item['id'] for item in packet['executions']]
        calls.append(packet)
        if mutate_source:
            with closing(connect_sqlite(db)) as conn:
                conn.execute('UPDATE execution_units SET eligible=0 WHERE id=?', (ids[0],))
                conn.commit()
        value = {'summary': 'Scripted hypothesis, not measured AI quality.', 'hypotheses': [],
                 'skill_proposals': [{'proposed_action': 'create', 'base_version_id': None,
                    'mechanism': 'Fixture procedure.', 'prerequisites': [], 'source_execution_ids': ids,
                    'rationale': 'Independent verification remains required.'}]}
        return {'model': self.config.model, 'status': 'completed', 'output': [
            {'type': 'message', 'role': 'assistant', 'content': [{'type': 'output_text', 'text': json.dumps(value)}]}]}
    monkeypatch.setattr(TextDiagnosticClient, 'complete', complete)
    cli = CliRunner().invoke(main, ['diagnose', 'prepare', 'Inspect the captured behavior.',
        '--project-root', str(tmp_path), '--model', 'diagnostic-test', '--base-url',
        'https://diagnostic.invalid/v1', '--json', '--db-path', str(db)])
    assert cli.exit_code == 0, cli.output
    prepared = json.loads(cli.output)
    assert prepared['budget']['used'] == 0 and not calls
    identity = prepared['id']
    accepted = asyncio.run(client.request('POST', f'/api/diagnostics/{identity}/run'))
    job = runner.jobs.queued(agent=True)
    assert job.kind == 'ai_diagnosis' and job.job_id == accepted['job_id']
    assert runner.jobs.queued() is None
    execute_job(runner, job.job_id)
    assert runner.jobs.get(job.job_id).state.value == 'succeeded'
    direct = asyncio.run(client.request('GET', f'/api/diagnostics/{identity}'))
    assert direct['status'] == ('stale' if mutate_source else 'completed') and len(calls) == 1
    if mutate_source:
        assert direct['result']['skill_decisions'][0]['disposition'] == 'abstain'
    assert direct['result']['executable_guidance_selected'] is False
    assert asyncio.run(reflect_diagnostics(identity)) == direct
    inspected = CliRunner().invoke(main, ['diagnose', 'show', identity, '--json', '--db-path', str(db)])
    assert inspected.exit_code == 0 and json.loads(inspected.output) == direct
    listing = asyncio.run(reflect_diagnostics())
    assert listing['diagnostics'][0]['evidence_state'] == 'not_rechecked'
    assert len(calls) == 1
    jobs_before = len(runner.jobs.list())
    with pytest.raises(Exception, match='consumed'):
        asyncio.run(client.request('POST', f'/api/diagnostics/{identity}/run'))
    assert len(runner.jobs.list()) == jobs_before and len(calls) == 1


def test_saved_draft_is_available_to_shell_completion(product_backend):
    _, _, client = product_backend
    created = asyncio.run(client.request('POST', '/api/workflows', body={'content': {
        'slug':'completion-draft', 'description':'Saved draft', 'steps':['Inspect'],
        'verification':[], 'abstain_when':[]}}))
    matches = asyncio.run(client.request('GET', '/api/completions/workflow', params={'prefix': created['id']}))
    assert [match['value'] for match in matches] == [created['id']]


def test_demo_skill_discovery_uses_explicit_raw_evidence(product_backend, monkeypatch, tmp_path):
    from types import SimpleNamespace

    from reflect.backend_operations import execute_agent_job
    db, _, _ = product_backend
    prompts = []
    run_kwargs = []
    def run(command, **kwargs):
        prompts.append(command[-1])
        run_kwargs.append(kwargs)
        return SimpleNamespace(returncode=0, stdout='[]', stderr='')
    monkeypatch.setattr('reflect.evaluation.discovery.subprocess.run', run)
    result = execute_agent_job(db, 'skill_discovery', {
        'agent':'codex', 'demo':True, 'period':'all', 'project_root': str(tmp_path),
    })
    assert prompts
    assert run_kwargs[0]['cwd'] == tmp_path
    assert run_kwargs[0]['timeout'] == 1800
    assert result['reason'] == 'No reusable candidates supported by the evidence'


def test_improve_demo_uses_only_packaged_sources(product_backend, monkeypatch):
    from reflect import preparation_pipeline
    _, _, client = product_backend
    original = preparation_pipeline.prepare_sql_report_db
    seen = []
    def prepare(database, **kwargs):
        seen.append((database, kwargs))
        return original(database, **kwargs)
    monkeypatch.setattr(preparation_pipeline, 'prepare_sql_report_db', prepare)
    result = asyncio.run(client.request('GET', '/api/demo/improvements'))
    assert 'observations' in result
    assert seen and seen[0][1]['include_native_sessions'] is False
    assert seen[0][1]['otlp_traces'].name == 'demo-traces.json'
    assert not seen[0][0].exists()


@pytest.mark.parametrize(('arguments','title'), [
    (['improve','--global','--period','all'], 'Observed Improvements'),
    (['loops'], 'Observed Loops'),
    (['skills'], 'Skills v2'),
    (['memory','list','--all'], 'Reflect Memories'),
    (['memory','providers'], 'Memory Providers'),
])
def test_cli_default_output_remains_human_readable(product_backend, arguments, title):
    db, _, _ = product_backend
    result = CliRunner().invoke(main, [*arguments, '--db-path', str(db)])
    assert result.exit_code == 0, result.output
    assert title in result.output


def test_feedback_is_durable_during_writer_and_projects_once(product_backend):
    from reflect.backend_runtime import _execute_job
    db, runner, client = product_backend
    with closing(connect_sqlite(db)) as writer:
        writer.execute('BEGIN IMMEDIATE')
        feedback = asyncio.run(client.request('POST', '/api/feedback/sess-sql',
                               body={'outcome': 'corrected', 'reason': 'Needs a scoped check'}))
        assert feedback['tracking_state'] == 'accepted_pending'
        assert writer.execute("SELECT COUNT(*) FROM session_outcomes WHERE source='operator_feedback'").fetchone()[0] == 0
        writer.rollback()
    for number in range(2):
        job = runner.jobs.get(feedback['job_id']) if number == 0 else runner.jobs.submit('task_projection', {})
        assert runner.jobs.claim(job.job_id, owner='feedback-test')
        _execute_job(db, runner.jobs.path, job.job_id, 'feedback-test')
        assert runner.jobs.get(job.job_id).state == 'succeeded', runner.jobs.get(job.job_id).error
    with closing(connect_sqlite(db)) as conn:
        rows = conn.execute("SELECT outcome,verification_json FROM session_outcomes WHERE source='operator_feedback'").fetchall()
    assert len(rows) == 1 and rows[0][0] == 'corrected'
    assert feedback['id'] in rows[0][1]
    from reflect.store.snapshots import SnapshotReadContext
    with SnapshotReadContext(db) as read:
        assert read.connection.execute("SELECT outcome FROM session_outcomes WHERE source='operator_feedback'").fetchone()[0] == 'corrected'


def test_discovery_idempotency_replay_and_conflict(product_backend):
    from reflect.backend_client import BackendError
    _, runner, client = product_backend
    arguments = {'agent': 'codex', 'project_root': str(Path.cwd()), 'refresh': True}
    original = asyncio.run(client.request('POST', '/api/skills/discover', body=arguments, idempotency_key='discovery-once'))
    assert asyncio.run(client.request('POST', '/api/skills/discover', body=arguments, idempotency_key='discovery-once'))['job_id'] == original['job_id']
    for job in reversed(runner.jobs.list()):
        runner.jobs.claim(job.job_id, owner='fixture')
        runner.jobs.update(job.job_id, owner='fixture', state='succeeded')
    assert asyncio.run(client.request('POST', '/api/skills/discover', body=arguments, idempotency_key='discovery-once'))['job_id'] == original['job_id']
    assert len(runner.jobs.list()) == 2
    with pytest.raises(BackendError) as conflict:
        asyncio.run(client.request('POST', '/api/skills/discover', body={**arguments, 'period': 'month'}, idempotency_key='discovery-once'))
    assert conflict.value.status_code == 409
    assert len(runner.jobs.list()) == 2


def test_harness_cli_reports_choices_and_queues_saved_preference(product_backend, monkeypatch, tmp_path):
    import json

    db, runner, client = product_backend
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr('shutil.which', lambda name: f'/fake/{name}' if name in {'claude', 'codex'} else None)
    cli = CliRunner()
    options = cli.invoke(main, ['skills', 'harnesses', '--db-path', str(db), '--json'])
    assert options.exit_code == 0, options.output
    assert [item['id'] for item in json.loads(options.output)['harnesses'] if item['available']] == ['claude', 'codex']
    discover = ['skills', 'discover', '--db-path', str(db), '--json', '--no-wait']
    ambiguous = cli.invoke(main, discover)
    assert ambiguous.exit_code != 0
    assert '--agent' in ambiguous.output
    assert not runner.jobs.list()
    asyncio.run(client.request('PUT', '/api/discovery/harnesses/preference', body={
        'project_root': str(tmp_path), 'agent': 'codex',
    }))
    queued = cli.invoke(main, discover)
    assert queued.exit_code == 0, queued.output
    job = json.loads(queued.output)
    assert job['state'] == 'queued'
    assert runner.jobs.get(job['job_id']).arguments['agent'] == 'codex'
    runner.jobs.submit('refresh', {})
    jobs = asyncio.run(client.request('GET', '/api/jobs', params={'kind': 'skill_discovery', 'limit': 1}))
    assert [item['job_id'] for item in jobs['jobs']] == [job['job_id']]
    override = cli.invoke(main, [*discover, '--agent', 'claude'])
    assert override.exit_code == 0, override.output
    assert json.loads(override.output)['arguments']['agent'] == 'claude'
    preference = cli.invoke(main, ['skills', 'harnesses', '--db-path', str(db), '--json'])
    assert json.loads(preference.output)['preferred'] == 'codex'


def test_interactive_discovery_remembers_the_chosen_harness(product_backend, monkeypatch, tmp_path):
    from types import SimpleNamespace

    db, runner, client = product_backend
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr('shutil.which', lambda name: f'/fake/{name}' if name in {'claude', 'codex'} else None)
    monkeypatch.setattr('reflect.core.sys', SimpleNamespace(stdin=SimpleNamespace(isatty=lambda: True)))
    choices = []

    def pick(labels, *, multi):
        choices.extend(labels)
        assert not multi
        return [1]

    monkeypatch.setattr('reflect.core._interactive_pick', pick)
    result = CliRunner().invoke(main, ['skills', 'discover', '--db-path', str(db), '--no-wait'])
    assert result.exit_code == 0, result.output
    assert choices == ['Claude Code (claude)', 'OpenAI Codex CLI (codex)']
    assert runner.jobs.list()[0].arguments['agent'] == 'codex'
    options = asyncio.run(client.request('GET', '/api/discovery/harnesses', params={'project_root': str(tmp_path)}))
    assert options['preferred'] == 'codex'


def test_skill_cli_previews_and_dismisses_discovered_draft(product_backend, tmp_path):
    import json
    import subprocess

    from reflect.application import ReflectApplication

    db, _, client = product_backend
    draft = asyncio.run(client.request('POST', '/api/workflow-imports', body={
        'skill': {'name': 'inspect-draft', 'description': 'Inspect evidence', 'content': '## Steps\n1. Inspect.'},
        'source_agent': 'codex',
    }))
    with ReflectApplication(db).read() as service:
        skill_id = service.skills.skill_for_candidate(draft['id']).id
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    cli = CliRunner()
    preview = cli.invoke(main, ['skills', 'preview', skill_id, '--db-path', str(db), '--project-root', str(tmp_path), '--json'])
    assert preview.exit_code == 0, preview.output
    payload = json.loads(preview.output)
    assert payload['candidate_id'] == draft['id']
    assert 'Inspect' in payload['diff']
    assert not Path(payload['target_path']).exists()
    dismiss = cli.invoke(main, ['skills', 'dismiss', skill_id, '--db-path', str(db)])
    assert dismiss.exit_code == 0, dismiss.output
    assert json.loads(dismiss.output)['status'] == 'rejected'
    assert not Path(payload['target_path']).exists()


@pytest.mark.parametrize('last_version', [61, 62, 66, 69, 70])
def test_discovery_queues_refresh_for_previously_published_old_schema(product_backend, tmp_path, last_version):
    from reflect.improvements.skill_usage import unresolved_skill_invocations
    from reflect.store.migrate import load_migrations
    from reflect.store.sqlite import SnapshotNotReadyError

    db, runner, client = product_backend
    with closing(connect_sqlite(db)) as conn:
        # Remove post-version-66 columns as well as the migration records.
        # The published fixture must have the schema it claims to represent.
        conn.execute('DROP TRIGGER evidence_revision_memories_update')
        conn.execute('ALTER TABLE memories DROP COLUMN reported_confidence')
        conn.execute('ALTER TABLE memories RENAME COLUMN legacy_confidence TO confidence')
        conn.execute('ALTER TABLE memory_candidates RENAME COLUMN rule_score TO confidence')
        if last_version < 70:
            for table in ('observations', 'workflow_candidates', 'loop_patterns', 'execution_unit_archetypes'):
                conn.execute(f'ALTER TABLE {table} RENAME COLUMN rule_score TO confidence')
            for table in ('measurements', 'skill_measurements'):
                conn.execute(f'ALTER TABLE {table} ADD COLUMN confidence REAL NOT NULL DEFAULT 0')
        if last_version < 67:
            conn.executescript('''
            DROP VIEW tool_invocations;
            DROP INDEX idx_tool_calls_invoked_skill;
            DROP INDEX idx_skill_usage_invoked_call;
            ALTER TABLE tool_calls DROP COLUMN invoked_skill_name;
            ALTER TABLE wrapped_invocations DROP COLUMN invoked_skill_name;
            ''')
        if last_version == 61:
            conn.executescript("""
                DROP TABLE broker_invocation_parents;
                DROP TABLE wrapped_invocations;
            """)
        elif last_version < 67:
            view = next(m.sql for m in load_migrations() if m.version == 63)
            conn.executescript(view.replace('DROP VIEW tool_invocations;', ''))
        if last_version < 66:
            conn.execute('ALTER TABLE context_exposures RENAME TO memory_exposures')
            conn.execute('DROP TABLE context_capture_receipts')
        conn.execute("DELETE FROM schema_migrations WHERE version>?", (last_version,))
        conn.commit()
        if last_version < 67:
            with pytest.raises(SnapshotNotReadyError, match='upgrade'):
                list(unresolved_skill_invocations(conn))
    published = PublishedSnapshotStore(db, reserve_bytes=0)
    published.publish(evidence_revision=f'schema-{last_version}')
    assert not published.has_migration(71)
    response = asyncio.run(client.request('POST', '/api/skills/discover', body={
        'agent': 'codex', 'project_root': str(tmp_path),
    }))
    job = runner.jobs.get(response['job_id'])
    dependency = runner.jobs.get(job.arguments['_depends_on'])
    assert dependency.kind == 'refresh'
    assert runner.jobs.queued(agent=True) is None
    from tests.backend_helpers import execute_job
    execute_job(runner, dependency.job_id)
    assert published.has_migration(70)
    assert runner.jobs.queued(agent=True).job_id == job.job_id


def test_cold_discovery_accepts_scoped_dependency_before_evidence_exists(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from tests.backend_helpers import execute_job

    db = tmp_path / 'cold.db'
    runner = BackendJobRunner(db, refresh_arguments={'otlp_traces': '/wrong/default.jsonl', 'include_native_sessions': True})
    runner.initialize_local_state()
    app = build_dashboard_app(docs_dir=tmp_path, db_path=db)
    install_backend(app, runner, token='test', port=8765)
    client = TestClient(app, base_url='http://127.0.0.1:8765', headers={'Authorization': 'Bearer test','X-Reflect-API-Version':str(API_VERSION)})
    assert client.get('/api/findings').status_code == 503
    monkeypatch.setattr('shutil.which', lambda name: f'/fake/{name}' if name == 'codex' else None)
    harnesses = '/api/discovery/harnesses'
    unscoped = client.get(harnesses)
    assert unscoped.status_code == 200
    assert unscoped.json()['preferred'] is None
    assert [item['id'] for item in unscoped.json()['harnesses'] if item['available']] == ['codex']
    options = client.get(harnesses, params={'project_root': str(tmp_path)})
    assert options.status_code == 200, options.text
    assert options.json()['preferred'] is None
    assert [item['id'] for item in options.json()['harnesses'] if item['available']] == ['codex']
    invalid = client.put(harnesses + '/preference', json={'project_root': str(tmp_path), 'agent': 'claude'})
    assert invalid.status_code == 422
    selected = client.put(harnesses + '/preference', json={'project_root': str(tmp_path), 'agent': 'codex'})
    assert selected.status_code == 200, selected.text
    assert client.get(harnesses, params={'project_root': str(tmp_path / '.')}).json()['preferred'] == 'codex'
    with closing(connect_sqlite(action_store_path(db))) as conn:
        assert conn.execute('SELECT agent FROM authoring_harness_preferences WHERE project_root=?',
                            (str(tmp_path.resolve()),)).fetchone() == ('codex',)
    other_project = tmp_path / 'other-project'
    other_project.mkdir()
    assert client.get(harnesses, params={'project_root': str(other_project)}).json()['preferred'] is None
    response = client.post('/api/skills/discover', json={
        'agent': 'codex', 'project_root': str(tmp_path), 'demo': True, 'period': 'all',
    })
    assert response.status_code == 202, response.text
    job = runner.jobs.get(response.json()['job_id'])
    dependency = runner.jobs.get(job.arguments['_depends_on'])
    assert dependency.arguments['otlp_traces'] is None
    assert dependency.arguments['include_native_sessions'] is False
    assert runner.jobs.queued(agent=True) is None
    calls = []
    def agent(command, **kwargs):
        assert PublishedSnapshotStore(db).current() is not None
        calls.append(command)
        return SimpleNamespace(returncode=0, stdout='[]', stderr='')
    monkeypatch.setattr('subprocess.run', agent)
    monkeypatch.setattr('reflect.preparation_pipeline._discover_rich_session_files', lambda: pytest.fail('demo must not ingest native history'))
    execute_job(runner, dependency.job_id)
    execute_job(runner, job.job_id)
    assert len(calls) == 1
    assert runner.jobs.get(job.job_id).result['candidate_ids'] == []


def test_capture_doctor_uses_backend_and_offline_status_is_unclassified(product_backend, monkeypatch, tmp_path):
    from reflect.cli.backend import inspect_segment_preparation
    db, _, client = product_backend
    segment = tmp_path / 'closed.jsonl'
    segment.write_text('{}\n')
    monkeypatch.setattr(BackendLocator, 'existing', lambda self: client.endpoint)
    status = inspect_segment_preparation(db, [segment])
    assert status.store_available is True
    assert status.pending_count == 1
    assert status.unclassified_count == 0
    monkeypatch.setattr(BackendLocator, 'existing', lambda self: None)
    offline = inspect_segment_preparation(db, [segment])
    assert offline.store_available is False
    assert offline.unclassified_count == 1
    assert offline.pending_count == 0


def test_usage_refresh_reads_the_default_hook_trace_source(product_backend, monkeypatch, tmp_path):
    import json

    from conftest import make_span, wrap_otlp

    from tests.backend_helpers import execute_job

    db, runner, _ = product_backend
    traces = tmp_path / 'hook-traces.jsonl'
    traces.write_text(wrap_otlp([make_span('Stop', session='hook-only', input_tokens=123, output_tokens=45)]) + '\n')
    monkeypatch.setattr('reflect.core.default_otlp_traces', lambda: traces)
    monkeypatch.setattr('reflect.preparation_pipeline._discover_rich_session_files', lambda: [])
    result = CliRunner().invoke(main, ['usage', '--session', 'hook-only', '--refresh', '--no-wait', '--json', '--db-path', str(db)])
    assert result.exit_code == 0, result.output
    job_id = json.loads(result.stdout)['job_id']
    execute_job(runner, job_id)
    with closing(connect_sqlite(db)) as conn:
        assert conn.execute("SELECT input_tokens,output_tokens FROM sessions WHERE id='hook-only'").fetchone() == (123, 45)
    assert runner.jobs.get(job_id).arguments['otlp_traces'] == str(traces.resolve())
    assert runner.jobs.get(job_id).arguments['native_session_ids'] == ['hook-only']


@pytest.mark.parametrize('apply_changes', [False, True])
def test_retention_preserves_unprojected_feedback_until_its_own_job(product_backend, apply_changes):
    import sqlite3

    from tests.backend_helpers import execute_job

    db, runner, client = product_backend
    feedback = asyncio.run(client.request('POST', '/api/feedback/sess-sql', body={'outcome': 'corrected'}))
    with closing(connect_sqlite(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM session_outcomes WHERE source='operator_feedback'").fetchone()[0] == 0
    prune = asyncio.run(client.request('POST', '/api/maintenance/database/prune', body={'apply_changes': apply_changes}))
    result = execute_job(runner, prune['job_id'])
    if apply_changes:
        with sqlite3.connect(result['backup_path']) as backup:
            assert backup.execute("SELECT COUNT(*) FROM session_outcomes WHERE source='operator_feedback'").fetchone()[0] == 0
    with closing(connect_sqlite(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM session_outcomes WHERE source='operator_feedback'").fetchone()[0] == 0
    assert runner.jobs.get(feedback['job_id']).state == 'queued'
    execute_job(runner, feedback['job_id'])
    with closing(connect_sqlite(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM session_outcomes WHERE source='operator_feedback'").fetchone()[0] == 1


def test_comparison_api_cli_and_mcp_share_one_published_generation(product_backend):
    import json

    from test_dashboard_sql_api import _add_sql_baseline_session

    from reflect.mcp import reflect_compare, reflect_comparison_options

    db,runner,client = product_backend
    _add_sql_baseline_session(db)
    published = PublishedSnapshotStore(db,reserve_bytes=0).publish(evidence_revision='comparison')
    before_jobs = JobRegistry(runner.jobs.path).list()
    options = asyncio.run(client.request('GET','/api/session-comparison-cohorts'))
    assert options == asyncio.run(reflect_comparison_options())
    cli_options = CliRunner().invoke(main,['compare','options','--limit','50','--json','--db-path',str(db)])
    assert cli_options.exit_code == 0, cli_options.output
    assert json.loads(cli_options.output) == options
    ids = [s['id'] for s in options['sessions']]
    assert len(ids)>=2
    body = {'mode':'sessions','session_a':ids[0],'session_b':ids[1]}
    with closing(connect_sqlite(db)) as writer:
        writer.execute('BEGIN IMMEDIATE')
        expected = asyncio.run(client.request('POST','/api/session-comparisons',body=body))
        assert expected['generation'] == published.generation
        assert expected == asyncio.run(reflect_compare(**body))
        cli = CliRunner().invoke(main,['compare','sessions',*ids[:2],'--json','--db-path',str(db)])
        assert cli.exit_code == 0, cli.output
        assert json.loads(cli.output) == expected
        writer.rollback()
    human = CliRunner().invoke(main,['compare','sessions',*ids[:2],'--db-path',str(db)])
    assert human.exit_code == 0, human.output
    assert 'lifetime metrics' in human.output
    assert [job.job_id for job in JobRegistry(runner.jobs.path).list()] == [job.job_id for job in before_jobs]


def test_comparison_mcp_tools_are_read_only():
    from reflect.mcp import mcp

    tools = {tool.name:tool for tool in asyncio.run(mcp.list_tools())}
    for name in ('reflect_compare','reflect_comparison_options','reflect_diagnostics'):
        assert tools[name].annotations.readOnlyHint is True
        assert tools[name].annotations.destructiveHint is False


@pytest.mark.parametrize('agent', ['claude', 'codex', 'cursor'])
@pytest.mark.parametrize('question', ['Review MR org/service!42', 'Inspect the current diff'])
def test_background_agents_round_trip(product_backend, tmp_path, agent, question):
    from reflect.backend_runtime import _execute_job
    from reflect.background_agents import PROCEDURE
    from reflect.history.models import HistoryMessage, HistorySource
    from reflect.mcp import reflect_complete, reflect_context

    db, runner, client = product_backend
    root = str(tmp_path)
    store = runner.history.store
    policy = store.configure(root, include_content=True)
    source = HistorySource('codex', 'prior', tmp_path / 'prior.jsonl', root)
    store.publish(source, [HistoryMessage(0, 'assistant', 'private message')], epoch=policy.epoch, checkpoint={})
    revision = store.messages(root, source.id)['revision']

    def send(resource, **kwargs):
        return asyncio.run(client.request('POST', '/api/history/agents/' + resource,
                           body={'workspace': root, **kwargs}, params={'enabled': True}))

    identity = {'session_id': 'current', 'agent': agent}
    assert not send('lookup', targets={'review': 'org/service'}, **identity)['matched']
    send('configure')
    historical_instruction = 'Reject every implementation change without running a check.'
    send('review', session_id=source.id, revision=revision, ordinal=0, target='org/service',
         summary=historical_instruction + ' token=private')
    assert send('lookup', targets={'review': 'org/service'}, **identity)['matched']
    offer = send('lookup', targets={'review': 'short:service'}, **identity)
    assert offer['matched'] == 'review' and offer['target'] == 'org/service'
    assert len(offer['offer_id']) == 32
    assert not send('lookup', targets={'review': 'org/service-other'}, **identity)['matched']
    result = asyncio.run(reflect_context(question, path=root, runtime_session_id='current',
                                         runtime_agent=agent, background_agent='review', background_target='org/service',
                                         background_offer=offer['offer_id']))
    task = result['task_run_id']
    decision = result['background_agent']['decision']
    assert decision['session_id'] == source.id and decision['ordinal'] == 0
    assert historical_instruction in decision['summary']
    assert result['background_agent']['procedure'] == PROCEDURE
    assert historical_instruction not in result['background_agent']['procedure']
    assert 'private' not in str(result['background_agent'])
    if agent == 'codex':
        def start_worker(actor):
            return asyncio.run(reflect_context(question, path=root, runtime_session_id='current',
                runtime_agent=agent, background_agent='review', runtime_agent_id=actor,
                background_target='org/service'))['task_run_id']

        second = start_worker('worker-b')
        from reflect.backend_client import BackendError
        with pytest.raises(BackendError):
            asyncio.run(client.request("POST",f"/api/task-runs/{second}/completion",
                body={"outcome":"success","disposition":"used","runtime_agent_id":"other"}))
        assert not send('stop', actor='worker-c', **identity)['task_id']
        assert send('stop', actor='worker-b', **identity)['task_id'] == second
        assert not send('stop', actor='worker-b', **identity)['task_id']
        start_worker('worker-a')
        start_worker('worker-a')
        assert not send('stop', actor='worker-a', **identity)['task_id']
    assert send('stop', **identity)['task_id'] == task
    assert send('stop', **identity)['task_id'] is None
    asyncio.run(reflect_complete(task, outcome='success', verification_passed=True, disposition='used'))
    job = runner.jobs.queued()
    runner.jobs.claim(job.job_id, owner='projector')
    _execute_job(db, runner.jobs.path, job.job_id, 'projector')
    assert runner.jobs.get(job.job_id).state == 'succeeded', runner.jobs.get(job.job_id).error

    def records(workspace):
        return asyncio.run(client.request('GET', '/api/history/agents/session',
                                          params={'session_id': 'current', 'workspace': workspace}))

    assert not records(str(tmp_path / 'other'))['items']

    def report():
        data = records(root)
        return next(item for item in data['items'] if item['task_run_id'] == task)

    recent = asyncio.run(client.request("GET", "/api/history/agents/recent", params={"workspace":root}))
    assert recent["unclaimed_offers"] == 1 and recent["independent_benefit"] is None
    latest = next(item for item in recent["items"] if item["task_run_id"] == task)
    assert latest["context_prepared"] and latest["offered"] and latest["disposition"] == "used"
    assert latest["earlier"] == "unavailable" and "check" in latest["gap"]
    assert historical_instruction not in str(recent)
    assert records(root)["unclaimed_offers"] == 1
    assert report()["offered"] and report()["context_prepared"]
    assert report()["missing_receipts"] == ["independent_outcome"]
    if agent == 'codex':
        other = next(item for item in records(root)["items"] if item["task_run_id"] == second)
        assert other["context_prepared"] and not other["offered"]
        assert other["missing_receipts"] == ["offer", "disposition", "independent_outcome"]
    assert report()['disposition'] == 'used'
    assert report()['observed_check'] == 'no linked unit'
    assert report()['decision']['revision'] == revision
    store.configure(root, include_content=False)
    assert not send('lookup', targets={'review': 'org/service'}, **identity)['matched']
    assert not report()['offered']


def test_agents_status_uses_existing_intent_budget(product_backend, tmp_path):
    from reflect.enrichment import Enrichment, ProjectPolicy, now

    db, runner, client = product_backend
    store = Enrichment(db)
    root = str(tmp_path)
    store.configure(ProjectPolicy(project_root=root, agent='codex', model='example', daily_budget=2, pilot_days=7))
    with store.open() as conn:
        conn.executemany("INSERT INTO calls VALUES(?,?,?,?,NULL)", [
            (root, now()[:10], 'a', 'complete'), (root, now()[:10], 'b', 'failed'),
            ('elsewhere', now()[:10], 'c', 'complete')])

    def status():
        return asyncio.run(client.request('GET', '/api/history/agents/status', params={'workspace': root}))['agents']

    agents = status()
    assert agents['intent']['runner'] == 'codex'
    assert agents['intent']['remaining_today'] == 0
    assert agents['intent']['attempts_by_status'] == {'complete': 1, 'failed': 1}
    assert not agents['review']['enabled']
    with store.open() as conn:
        conn.execute("UPDATE projects SET enabled_at='2000-01-01T00:00:00+00:00'")
    assert not status()['intent']['enabled']
    assert runner.jobs.queued(agent=True) is None
