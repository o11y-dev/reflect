import json
import subprocess

import pytest

from reflect.store.git_activity import git_activity, operation_for_tool, refresh_git_activity
from reflect.store.invocations import refresh_invocations
from reflect.store.migrate import migrate
from reflect.store.sqlite import connect_sqlite

URL = "https://git.example.test/group/project/-/merge_requests/42"


def cli(command, output=None, **attrs):
    return {"tool_name": "exec_command", "input_preview_redacted": json.dumps({"cmd": command}), "output_preview_redacted": json.dumps(output) if isinstance(output, dict) else output, "raw_attrs_json": json.dumps(attrs), "repository": "group/project"}


@pytest.mark.parametrize("prefix,suffix", [
    ("python - <<'PY'\nvalue = '", "'\nPY"),
    ("node -e '", "'"),
    ("git commit -m '", "' && false"),
    ("glab mr create --description '", "' --dry-run"),
])
def test_oversized_commands_are_unclassified_without_tokenizing(monkeypatch, prefix, suffix):
    def forbidden(*args, **kwargs):
        raise AssertionError("Oversized command entered shlex")

    monkeypatch.setattr("reflect.store.git_activity.shlex.shlex", forbidden)
    command = prefix + "x" * 1_000_000 + suffix
    assert operation_for_tool(cli(command, {"exit_code": 0, "output": URL})) is None


def test_non_git_executable_does_not_consume_script_arguments(monkeypatch):
    def lexer(*args, **kwargs):
        class FirstTokenOnly:
            def __iter__(self):
                return self

            def __next__(self):
                if hasattr(self, "seen"):
                    raise AssertionError("Non-Git command consumed script arguments")
                self.seen = True
                return "python"

        return FirstTokenOnly()

    monkeypatch.setattr("reflect.store.git_activity.shlex.shlex", lexer)
    assert operation_for_tool(cli("python -c 'large embedded script'")) is None


@pytest.mark.parametrize("command", ["glab mr create --title title", "glab api --method POST projects/group%2Fproject/merge_requests", "glab api projects/group%2Fproject/merge_requests --field title=title"])
def test_glab_create_requires_its_terminal_result(command):
    assert operation_for_tool(cli(command)).state == "attempted"
    result = operation_for_tool(cli(command, {"exit_code": 0, "output": URL}))
    assert (result.operation, result.state, result.artifact_id) == ("create", "confirmed", "42")


@pytest.mark.parametrize("command", ["glab mr view 42", "glab mr list", "glab mr diff 42", "glab api projects/group%2Fproject/merge_requests/42", "gh pr view 42", "glab mr create --help", "git push --dry-run"])
def test_reads_and_dry_runs_do_not_create_artifacts(command):
    result = operation_for_tool(cli(command, {"exit_code": 0, "output": URL}))
    assert result.operation == "read"


def test_nested_tool_name_and_result_confirm_mcp_create():
    row = {"tool_name": "mcp__gitlab_mcpcreate_merge_request", "input_preview_redacted": '{"project_id":"group/project"}', "output_preview_redacted": json.dumps({"content": [{"type": "text", "text": json.dumps({"id": 123, "iid": 42, "web_url": URL})}]})}
    result = operation_for_tool(row)
    assert (result.operation, result.state, result.source) == ("create", "confirmed", "mcp")


def test_merge_confirmation_does_not_follow_a_read_or_auto_merge():
    merged = {"exit_code": 0, "output": json.dumps({"state": "merged", "web_url": URL})}
    assert operation_for_tool(cli("glab mr merge 42", merged)).state == "confirmed"
    assert operation_for_tool(cli("glab mr view 42", merged)).operation == "read"
    assert operation_for_tool(cli("glab mr merge 42 --when-pipeline-succeeds", merged)).operation == "schedule_merge"
    assert operation_for_tool(cli("glab mr merge 42", {"exit_code": 0, "output": "scheduled"})).state == "unresolved"


def test_failure_and_compound_wrapper_success_are_not_confirmed_mutations():
    assert operation_for_tool(cli("glab mr create", {"exit_code": 1, "output": URL})).state == "failed"
    assert operation_for_tool(cli("glab mr create; true", {"exit_code": 0, "output": URL})).state == "unresolved"
    assert operation_for_tool(cli("glab mr create && echo done", {"exit_code": 0, "output": URL})).state == "unresolved"
    assert operation_for_tool(cli("git commit -m done && git push", {"exit_code": 1, "output": "push failed"})).state == "unresolved"
    assert operation_for_tool(cli("echo 'glab mr create'", {"exit_code": 0, "output": URL})) is None


def test_merge_result_without_host_confirms_operation_but_not_distinct_identity():
    row = {"tool_name": "merge_pull_request", "input_preview_redacted": '{"owner":"team","repo":"project","pull_number":42}', "output_preview_redacted": '{"merged":true,"sha":"abc"}'}
    result = operation_for_tool(row)
    assert result.state == "confirmed"
    assert result.artifact_key is None
    row["output_preview_redacted"] = json.dumps({"merged": True, "already_merged": True, "html_url": "https://github.example.test/team/project/pull/42"})
    assert operation_for_tool(row).state == "unresolved"


def test_commit_requires_identity_and_short_sha_does_not_claim_global_uniqueness():
    short = operation_for_tool(cli("git commit -m done", {"exit_code": 0, "output": "[main abcdef1] done"}))
    assert short.state == "confirmed" and short.artifact_key is None
    sha = "abcdef1234" * 4
    full = operation_for_tool(cli("git commit -m done", {"exit_code": 0, "output": f"[main {sha}] done"}))
    assert full.artifact_key == f"group/project@{sha}"
    assert operation_for_tool(cli("git commit -m done", {"exit_code": 0, "output": "nothing to commit"})).state == "unresolved"


def add_call(conn, session, call_id, command, *, at="2026-11-01T12:00:00Z", result=None, attrs=None):
    conn.execute("INSERT OR IGNORE INTO sessions(id,started_at,created_at,updated_at) VALUES(?,?,?,?)", (session, at, at, at))
    conn.execute("INSERT INTO steps(id,session_id,seq,type,started_at,created_at,updated_at) VALUES(?,?,?,'tool_call',?,?,?)", (call_id, session, int(call_id[-1]), at, at, at))
    conn.execute("INSERT INTO tool_calls(id,step_id,session_id,logical_call_id,tool_name,input_preview_redacted,output_preview_redacted,raw_attrs_json,created_at,updated_at) VALUES(?,?,?,?,'exec_command',?,?,?,?,?)", (call_id, call_id, session, call_id, json.dumps({"cmd": command}), json.dumps(result or {"exit_code": 0, "output": URL}), json.dumps(attrs or {}), at, at))


def test_git_backfill_finds_calls_by_step_before_projecting_wrappers(tmp_path):
    conn = connect_sqlite(tmp_path / "git.db")
    try:
        migrate(conn)
        add_call(conn, "one", "call1", "git status")
        statements = []
        conn.set_trace_callback(statements.append)
        refresh_git_activity(conn, session_ids={"one"})
        conn.set_trace_callback(None)
        query = next(sql for sql in statements if "source.logical_call_id" in sql)
        plan = [row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + query)]
        assert any("idx_tool_calls_step (step_id=?)" in operation for operation in plan)
    finally:
        conn.close()


def test_refresh_is_idempotent_scoped_and_artifact_counts_precede_pagination(tmp_path):
    conn = connect_sqlite(tmp_path / "test.db")
    migrate(conn)
    add_call(conn, "s1", "call1", "glab mr create")
    add_call(conn, "s2", "call2", "glab mr create")
    add_call(conn, "s1", "call3", "glab mr view 42")
    assert refresh_git_activity(conn) == {"operations": 3}
    refresh_git_activity(conn, session_ids={"s1"})
    result = git_activity(conn, limit=1)
    assert result["total_operations"] == 3 and len(result["operations"]) == 1
    assert result["created_merge_requests"] == 1
    assert result["command_counts"] == [
        {"provider": "gitlab", "operation": "create", "count": 2},
        {"provider": "gitlab", "operation": "read", "count": 1},
    ]
    assert git_activity(conn, session_ids={"s2"})["total_operations"] == 1
    assert git_activity(conn, session_ids=set())["total_operations"] == 0
    conn.execute("UPDATE tool_calls SET input_preview_redacted='{}' WHERE id='call1'")
    refresh_git_activity(conn, session_ids={"s1"})
    assert git_activity(conn)["total_operations"] == 2
    assert git_activity(conn)["created_merge_requests"] == 1
    conn.execute("UPDATE evidence SET session_id=NULL WHERE session_id='s2'")
    assert git_activity(conn)["created_merge_requests"] == 0
    conn.close()


def test_event_window_and_undated_coverage(tmp_path):
    conn = connect_sqlite(tmp_path / "test.db")
    migrate(conn)
    add_call(conn, "s1", "call1", "glab mr create", at="2026-11-01T00:00:00+02:00")
    add_call(conn, "s1", "call2", "glab mr create", at="2026-11-01T12:00:00Z")
    add_call(conn, "s1", "call3", "glab mr create", attrs={"reflect.time.provenance": "synthetic"})
    refresh_git_activity(conn)
    result = git_activity(conn, date_from="2026-11-01T00:00:00Z", date_to="2026-11-02T00:00:00Z")
    assert result["total_operations"] == 1
    assert result["undated_operations"] == 1
    assert result["command_counts"] == [{"provider": "gitlab", "operation": "create", "count": 1}]
    conn.close()


@pytest.mark.parametrize("command", [
    "cd '/project path' && git add . && git commit -m 'quoted; git push'",
    "git add . 2>&1 && command git commit -m 'quoted; git push'",
    "cd /project; env GIT_OPTION=test rtk git add . | head; git commit -m 'quoted; git push'",
])
def test_command_chain_keeps_each_git_observation_without_claiming_results(tmp_path, command):
    conn = connect_sqlite(tmp_path / "git.db")
    migrate(conn)
    add_call(conn, "s1", "call1", command,
             result={"exit_code": 0, "output": "[main abcdef1] commit"})
    add_call(conn, "s1", "call2", "cd /project && echo 'git push'")
    add_call(conn, "s1", "call3", "cd /project && git status # && git push")
    add_call(conn, "s1", "call4", "if true; then git push; git commit; fi")
    refresh_git_activity(conn, session_ids={"s1"})
    result = git_activity(conn, session_ids={"s1"})
    assert {row["operation"] for row in result["operations"]} == {"add", "commit"}
    assert result["states"] == {"unresolved": 2}
    assert result["command_counts"] == [{"provider": "git", "operation": op, "count": 1}
                                        for op in ("add", "commit")]
    assert result["distinct_commits"] == 0
    assert all(row["repository"] is None and row["artifact_id"] is None for row in result["operations"])
    refresh_git_activity(conn, session_ids={"s1"})
    assert git_activity(conn, session_ids={"s1"})["total_operations"] == 2
    conn.close()


@pytest.mark.parametrize("command", ["rtk gh pr view 42", "command gh pr view 42", "env PAGER=cat gh pr view 42"])
def test_known_wrappers_leave_a_single_command_result_attributable(command):
    op = operation_for_tool(cli(command, {"exit_code": 0}))
    assert (op.provider, op.operation, op.state) == ("github", "read", "confirmed")


def test_wrapped_git_operations_keep_separate_results_and_canonical_owner(tmp_path):
    conn = connect_sqlite(tmp_path / 'test.db')
    migrate(conn)
    add_call(conn, 's1', 'call1', 'unused')
    code = 'text(await tools.exec_command({cmd:"git status"})); text(await tools.exec_command({cmd:"git commit -m done"}));'
    results = '\n'.join(json.dumps(item) for item in [
        {'exit_code':0,'output':'clean'}, {'exit_code':1,'output':'commit failed'}])
    conn.execute("UPDATE tool_calls SET tool_name='exec',input_preview_redacted=?,output_preview_redacted=?", (code,results))
    assert refresh_git_activity(conn, legacy_tool_inputs=True)['operations'] == 2
    operations = git_activity(conn)['operations']
    assert {(o['operation'],o['state']) for o in operations} == {('status','confirmed'),('commit','failed')}
    assert {o['tool_call_id'] for o in operations} == {'call1'}
    assert git_activity(conn)['distinct_commits'] == 0
    refresh_invocations(conn, {'s1'})
    assert refresh_git_activity(conn)['operations'] == 2
    assert {o['evidence_id'] for o in git_activity(conn)['operations']} == {o['evidence_id'] for o in operations}
    decoded_commit = next(o['evidence_id'] for o in operations if o['operation'] == 'commit')

    conn.execute("UPDATE steps SET summary='code_mode.handler.execute',raw_attrs_json=? WHERE id='call1'",
                 (json.dumps({'cell.id': 'cell', 'call_id': 'call1'}),))
    add_call(conn, 's1', 'call2', 'git status', result={'exit_code': 0, 'output': 'clean'},
             attrs={'cell.id': 'cell', 'runtime_tool_call_id': 'native-status'})
    refresh_invocations(conn, {'s1'})
    assert refresh_git_activity(conn, session_ids={'s1'})['operations'] == 2
    operations = {op['operation']: op for op in git_activity(conn)['operations']}
    assert operations['status']['tool_call_id'] == 'call2'
    assert operations['status']['invocation_index'] is None
    assert operations['commit']['evidence_id'] == decoded_commit
    assert operations['commit']['invocation_index'] == 1
    conn.close()


def test_gitlab_mr_iid_is_preserved_for_captured_mcp_reads():
    result = operation_for_tool({'tool_name':'mcp__gitlab_mcp__get_merge_request_details',
        'input_preview_redacted':'{"project_id":123,"mr_iid":42}'})
    assert result.artifact_id == '42'
    assert result.repository == '123'
    assert result.state == 'attempted'


def test_captured_input_migration_repairs_git_without_queuing_raw_replay(tmp_path):
    conn = connect_sqlite(tmp_path / 'migration.db')
    migrate(conn)
    add_call(conn, 's1', 'call1', 'unused')
    conn.execute("UPDATE tool_calls SET tool_name='exec',input_preview_redacted=?,output_preview_redacted=?", (
        'text(await tools.exec_command({cmd:"git status"}));', json.dumps({'exit_code':0,'output':'clean'})))
    conn.execute('DELETE FROM pending_refresh')
    conn.execute('DELETE FROM schema_migrations WHERE version=56')
    assert migrate(conn) == [56]
    assert git_activity(conn)['operations'][0]['operation'] == 'status'
    assert conn.execute('SELECT phase FROM pending_refresh').fetchall() == [('improvements',)]
    assert migrate(conn) == []
    conn.close()


@pytest.mark.parametrize("abbreviate", [True, False], ids=["short-sha", "full-sha"])
def test_commit_receipts_resolve_on_upgrade_and_survive_checkout_removal(tmp_path, abbreviate):
    repo = tmp_path / "checkout"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    git = ["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.test",
           "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"]
    subprocess.run([*git, "commit", "--allow-empty", "-qm", "test"], check=True)
    sha = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
    directory = repo / "subfolder"
    directory.mkdir()
    conn = connect_sqlite(tmp_path / "reflect.db")
    migrate(conn)
    for i in (1, 2):
        add_call(conn, "s1", f"call{i}", "git commit -m test",
                 result={"exit_code": 0, "output": f"[main {sha[:7] if abbreviate else sha}] test"})
    conn.execute("INSERT INTO repos(id,full_name,created_at,updated_at) VALUES('repo','other','now','now')")
    conn.execute("UPDATE sessions SET repo_id='repo'")
    conn.execute("UPDATE tool_calls SET input_preview_redacted=json_set(input_preview_redacted,'$.workdir',?)",
                 (str(directory),))
    refresh_git_activity(conn)
    assert git_activity(conn)["distinct_commits"] == 1
    conn.execute("UPDATE evidence SET raw_json=json_set(raw_json,'$.artifact_key',NULL,'$.repository','other')")
    conn.execute("DELETE FROM schema_migrations WHERE version=59")
    assert migrate(conn) == [59]
    result = git_activity(conn)
    assert {r["artifact_key"] for r in result["operations"]} == {f"{repo}@{sha}"}
    assert result["distinct_commits"] == 1
    repo.rename(tmp_path / "moved")
    refresh_git_activity(conn)
    assert git_activity(conn)["distinct_commits"] == 1
    conn.close()


@pytest.mark.parametrize(("poll_session","chars","exit_code","expected"), [
    ("s1","",0,1), ("s2","",0,0), ("s1","echo unexpected",0,0), ("s1","",1,0),
])
def test_deferred_create_requires_matching_passive_terminal_receipt(tmp_path, poll_session, chars, exit_code, expected):
    conn = connect_sqlite(tmp_path / "db")
    migrate(conn)
    add_call(conn, "s1", "call1", "glab mr create", result={"session_id": 678, "output": ""})
    add_call(conn, poll_session, "call2", "", result={"exit_code": exit_code, "output": URL})
    conn.execute("UPDATE tool_calls SET tool_name='write_stdin', input_preview_redacted=? WHERE id='call2'",
                 (json.dumps({"session_id": 678, "chars": chars}),))
    refresh_git_activity(conn)
    report = git_activity(conn)
    assert report["total_operations"] == 1
    assert report["created_merge_requests"] == expected
    if expected:
        record = report["operations"][0]
        assert (record["tool_call_id"], record["result_tool_call_id"]) == ("call1", "call2")
        conn.execute("UPDATE evidence SET raw_json=json_set(raw_json,'$.state','unresolved',"
                     "'$.reason','result_does_not_confirm_operation','$.artifact_key',NULL)")
        conn.execute("DELETE FROM schema_migrations WHERE version=60")
        assert migrate(conn) == [60]
        assert git_activity(conn)["created_merge_requests"] == 1
    conn.close()


@pytest.mark.parametrize("reuse", [False, True])
def test_deferred_create_keeps_intermediate_poll_but_rejects_reused_handle(tmp_path, reuse):
    conn = connect_sqlite(tmp_path / "db")
    migrate(conn)
    pending = {"session_id": 678, "output": ""}
    add_call(conn, "s1", "call1", "glab mr create", result=pending)
    add_call(conn, "s1", "call2", "echo replacement" if reuse else "", result=pending)
    add_call(conn, "s1", "call3", "", result={"exit_code": 0, "output": URL})
    for call in (["call3"] if reuse else ["call2", "call3"]):
        conn.execute("UPDATE tool_calls SET tool_name='write_stdin',input_preview_redacted=? WHERE id=?",
                     (json.dumps({"session_id": 678}), call))
    refresh_git_activity(conn)
    assert git_activity(conn)["created_merge_requests"] == (0 if reuse else 1)
    conn.close()


def test_broker_create_uses_only_its_own_projected_receipt(tmp_path):
    conn = connect_sqlite(tmp_path / "db")
    migrate(conn)
    result = [{"type": "input_text", "text": "{}"},
              {"type": "input_text", "text": json.dumps({"iid": 42, "url": URL})}]
    script = ("const r=await tools.mcp__gitlab_mcp__create_merge_request(args);"
              "const x=r.structuredContent?.result;text(x?{iid:x.iid,url:x.web_url}:r);")
    parent = {"gen_ai.client.tool.input": script, "gen_ai.client.tool.output": json.dumps(result)}
    add_call(conn, "s1", "call1", "", attrs=parent)
    conn.execute("UPDATE tool_calls SET tool_name='exec',input_preview_redacted=NULL WHERE id='call1'")
    add_call(conn, "s1", "call2", "")
    conn.execute("UPDATE steps SET summary='code_mode.handler.execute',raw_attrs_json=? WHERE id='call2'",
                 (json.dumps({"cell.id": "cell1", "call_id": "call1"}),))
    for call in ("call3", "call4"):
        add_call(conn, "s1", call, "", attrs={"cell.id": "cell1", "runtime_tool_call_id":"tool-2",
                 "tool_namespace":"mcp__gitlab_mcp", "tool_name":"create_merge_request"})
        conn.execute("UPDATE tool_calls SET tool_name='create_merge_request',input_preview_redacted=NULL,"
                     "output_preview_redacted=NULL WHERE id=?", (call,))
    refresh_git_activity(conn)
    g = git_activity(conn)
    assert g["created_merge_requests"] == 1
    assert all(r["result_tool_call_id"] == "call1" for r in g["operations"])
    conn.execute("UPDATE evidence SET raw_json=json_set(raw_json,'$.state','attempted',"
                 "'$.reason','terminal_result_missing','$.artifact_key',NULL)")
    conn.execute("DELETE FROM schema_migrations WHERE version=61")
    assert migrate(conn) == [61]
    assert git_activity(conn)["created_merge_requests"] == 1
    for altered in (script.replace("x.web_url","x.other_url"), script.replace("x.iid","42"),
                    script.replace("create_merge_request","get_merge_request")):
        conn.execute("UPDATE tool_calls SET raw_attrs_json=? WHERE id='call1'",
                     (json.dumps({**parent,"gen_ai.client.tool.input":altered}),))
        refresh_git_activity(conn)
        assert git_activity(conn)["created_merge_requests"] == 0
    conn.close()
