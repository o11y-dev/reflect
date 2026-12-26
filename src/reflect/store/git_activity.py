"""Observed Git/provider operations, derived from paired canonical tool calls.

This is an owned projection in ``evidence``, not another capture store. Command
text identifies an attempted operation; only its own result can confirm it.
"""
from __future__ import annotations

import hashlib
import os
import re
import shlex
import sqlite3
import subprocess
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path, PurePath
from typing import Any
from urllib.parse import unquote, urlsplit

from reflect.command_patterns import (
    STRUCTURED_SHELL_TOOLS,
    shell_command,
    shell_command_parts,
    shell_tool_name,
)
from reflect.store.git_roots import GitRootResolver
from reflect.store.workspaces import _normalized_absolute_path
from reflect.tool_inputs import tool_invocations

try:
    import orjson as _json
except ImportError:
    import json as _json


def _object(value: object) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = _json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except (ValueError, TypeError):
            pass
    return {}


def _dump(value: object) -> str:
    result = _json.dumps(value)
    return result.decode() if isinstance(result, bytes) else result


@dataclass(frozen=True)
class GitOperation:
    operation: str
    provider: str
    repository: str | None = None
    artifact_kind: str | None = None
    artifact_id: str | None = None
    artifact_url: str | None = None
    artifact_key: str | None = None
    state: str = "attempted"
    reason: str = "terminal_result_missing"
    source: str = "cli"


_READS = {"view", "list", "diff", "status", "checks", "get", "show", "log", "fetch"}
_WRITES = {"create", "merge", "close", "reopen", "edit", "update", "approve", "review", "comment", "note"}
_VCS_EXECUTABLES = {"git", "gh", "glab"}
_COMMAND_BOUNDARIES = {"&&", ";", "||", "|"}
_SHELL_CONTROL = re.compile(r"(?:if|then|elif|else|fi|for|while|until|case|do|done|function)\b")
_ENV_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
# shlex builds quoted tokens one character at a time. Captured shell tools can
# contain megabytes of embedded code; these are not bounded CLI evidence.
_MAX_COMMAND_CHARS = 32_768
_MCP_ACTIONS = {
    "create_merge_request": ("gitlab", "create", "merge_request"),
    "merge_merge_request": ("gitlab", "merge", "merge_request"),
    "accept_merge_request": ("gitlab", "merge", "merge_request"),
    "update_merge_request": ("gitlab", "update", "merge_request"),
    "approve_merge_request": ("gitlab", "approve", "merge_request"),
    "create_merge_request_note": ("gitlab", "comment", "merge_request"),
    "create_merge_request_line_comment": ("gitlab", "comment", "merge_request"),
    "get_merge_request_details": ("gitlab", "read", "merge_request"),
    "get_merge_request_changes": ("gitlab", "read", "merge_request"),
    "get_merge_request_discussions": ("gitlab", "read", "merge_request"),
    "get_merge_requests": ("gitlab", "read", "merge_request"),
    "create_pull_request": ("github", "create", "pull_request"),
    "merge_pull_request": ("github", "merge", "pull_request"),
    "update_pull_request": ("github", "update", "pull_request"),
    "pull_request_read": ("github", "read", "pull_request"),
    "get_pull_request": ("github", "read", "pull_request"),
}


def _option(tokens: list[str], *names: str) -> str | None:
    for index, token in enumerate(tokens):
        for name in names:
            if token.startswith(name + "="):
                return token[len(name) + 1:]
            if token == name and index + 1 < len(tokens):
                return tokens[index + 1]
    return None


def _api_operation(tokens: list[str], provider: str, repository: str | None) -> GitOperation | None:
    # Form fields imply POST for both gh/glab; an explicit method wins.
    method = (_option(tokens, "--method", "-X") or (
        "POST" if any(t in {"-f", "-F", "--field", "--raw-field", "--input"} for t in tokens) else "GET"
    )).upper()
    endpoint = next((t for t in tokens if re.match(r"/?(?:projects|repos)/", t)), "")
    match = re.search(r"(?:projects/(.+?)/merge_requests|repos/([^/]+/[^/]+)/pulls)(?:/(\d+))?(?:/(\w+))?(?:\?|$)", endpoint)
    if not match:
        return None
    repository = unquote(match.group(1) or match.group(2)) or repository
    number, suffix = match.group(3), match.group(4)
    kind = "merge_request" if match.group(1) else "pull_request"
    operation = "read" if method in {"GET", "HEAD"} else "update"
    if method == "POST" and not number:
        operation = "create"
    elif method in {"PUT", "POST"} and suffix == "merge":
        operation = "merge"
    elif suffix in {"notes", "comments", "reviews"}:
        operation = "comment" if method == "POST" else "read"
    elif suffix == "approve" and method == "POST":
        operation = "approve"
    return GitOperation(operation, provider, repository, kind, number)


def _cli_operation(command: str, repository: str | None) -> tuple[GitOperation | None, bool]:
    if len(command) > _MAX_COMMAND_CHARS:
        # Never truncate: a later separator/flag could change the operation.
        return None, False
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|()")
        lexer.whitespace_split = True
        first = next(lexer, None)
        if first is None:
            return None, False
        # Reject wrappers before parsing their arbitrary script/body arguments.
        cli = PurePath(first).name
        if cli not in _VCS_EXECUTABLES | {"rtk", "command", "env"}:
            return None, False
        tokens = [first, *lexer]
    except ValueError:
        return None, False
    single = "\n" not in command and not any(token in {"&&", "||", ";", "|", "&", "(", ")"} for token in tokens)
    if cli == "command" and len(tokens) > 1:
        tokens = tokens[1:]
        cli = PurePath(tokens[0]).name
    if cli == "env":
        index = 1
        while index < len(tokens) and _ENV_ASSIGNMENT.match(tokens[index]):
            index += 1
        if index < len(tokens) and tokens[index] == "--":
            index += 1
        tokens = tokens[index:]
        cli = PurePath(tokens[0]).name if tokens else ""
        repository = None
    if cli == "rtk" and len(tokens) > 1:
        tokens = tokens[1:]
        cli = PurePath(tokens[0]).name
    if cli not in _VCS_EXECUTABLES:
        return None, False
    if any(t in {"--help", "-h", "--dry-run"} for t in tokens):
        return GitOperation("read", {"gh": "github", "glab": "gitlab"}.get(cli, cli), repository, reason="help_or_dry_run"), single
    if cli == "git":
        index = 1
        while index < len(tokens) and tokens[index].startswith("-"):
            flag = tokens[index]
            if flag in {"-C", "--git-dir", "--work-tree"} or flag.startswith(("--git-dir=", "--work-tree=")):
                # Worktree override is not evidence of the session's repository.
                repository = None
            index += 2 if flag in {"-C", "-c", "--git-dir", "--work-tree"} else 1
        if index >= len(tokens) or not re.fullmatch(r"[a-z-]+", tokens[index]):
            return None, False
        operation = tokens[index]
        return GitOperation(operation, "git", repository, "commit" if operation == "commit" else None), single
    provider = "github" if cli == "gh" else "gitlab"
    repository = _option(tokens, "--repo", "-R") or repository
    if len(tokens) > 1 and tokens[1] == "api":
        return _api_operation(tokens[2:], provider, repository), single
    if len(tokens) < 3 or tokens[1] not in {"pr", "mr"}:
        return None, False
    verb = tokens[2]
    if verb not in _READS | _WRITES:
        return None, False
    number = next((t for t in tokens[3:] if t.isdigit()), None)
    op = "read" if verb in _READS else "comment" if verb == "note" else verb
    if verb == "merge" and any(t in {"--auto", "--when-pipeline-succeeds"} for t in tokens):
        op = "schedule_merge"
    return GitOperation(op, provider, repository, "pull_request" if tokens[1] == "pr" else "merge_request", number), single


def _result(output: object) -> tuple[dict[str, Any], str, int | None, bool]:
    """Decode recognized outer result envelopes; arbitrary stdout is not status."""
    obj = _object(output)
    code = obj.get("exit_code")
    code = code if isinstance(code, int) and not isinstance(code, bool) else None
    failed = obj.get("isError") is True or obj.get("is_error") is True or (code is not None and code != 0)
    text = output if isinstance(output, str) else ""
    if isinstance(obj.get("output"), str):
        text = obj["output"]
        obj = _object(text) or obj
    elif isinstance(obj.get("structuredContent"), dict):
        obj = obj["structuredContent"]
    elif isinstance(obj.get("content"), list):
        texts = [b.get("text", "") for b in obj["content"] if isinstance(b, dict) and b.get("type") == "text"]
        text = "\n".join(texts)
        obj = _object(text) or obj
    return obj, text, code, failed


def _artifact_url(text: str) -> tuple[str, str, str, str] | None:
    match = re.search(r"https?://[^\s<>\"']+/(?:-/merge_requests|pull)/\d+", text)
    if not match:
        return None
    parsed = urlsplit(match.group(0))
    # Do not retain credentials/query strings from command or response URLs.
    if parsed.username or parsed.password:
        return None
    path = parsed.path.rstrip("/")
    repo, _, number = re.split(r"/(-/merge_requests|pull)/", path.lstrip("/"), maxsplit=1)
    url = f"{parsed.scheme}://{parsed.netloc}{path}"
    kind = "merge_request" if "/-/merge_requests/" in path else "pull_request"
    return url, f"{parsed.netloc.lower()}/{repo}", number, f"{parsed.netloc.lower()}/{repo}:{kind}:{number}"


def operation_for_tool(row: dict[str, Any]) -> GitOperation | None:
    attrs = _object(row.get("raw_attrs_json"))
    inputs = _object(row.get("input_preview_redacted")) or _object(attrs.get("gen_ai.client.tool.input"))
    repository = row.get("repository")
    command = next((attrs.get(k) for k in ("gen_ai.client.command", "ide.command", "command", "shell.command") if isinstance(attrs.get(k), str)), None)
    command = command or inputs.get("cmd") or inputs.get("command")
    single = True
    if isinstance(command, str):
        directory = _normalized_absolute_path(inputs.get("workdir") or attrs.get("gen_ai.client.cwd"))
        if directory:
            repository = directory
        op, single = _cli_operation(command, repository)
    else:
        name = str(attrs.get("mcp.tool.name") or attrs.get("gen_ai.client.mcp_tool") or row.get("tool_name") or "")
        match = next((value for name_key, value in _MCP_ACTIONS.items() if name == name_key or name.endswith("__" + name_key) or name.endswith("_" + name_key) or name in {"mcp__gitlab_mcp" + name_key, "mcp__github_mcp" + name_key}), None)
        if not match:
            return None
        provider, action, kind = match
        repo = inputs.get("project_id") or inputs.get("repository") or inputs.get("repo") or repository
        if inputs.get("owner") and inputs.get("repo"):
            repo = f"{inputs['owner']}/{inputs['repo']}"
        number = inputs.get("merge_request_iid") or inputs.get("mr_iid") or inputs.get("pull_number") or inputs.get("number")
        op = GitOperation(action, provider, str(repo) if repo else None, kind, str(number) if number else None, source="mcp")
    if op is None:
        return None
    output = row.get("output_preview_redacted") or attrs.get("gen_ai.client.tool.output") or attrs.get("tool.output")
    obj, text, code, failed = _result(output)
    raw_code = attrs.get("process.exit.code")
    if isinstance(raw_code, int) and not isinstance(raw_code, bool):
        code = raw_code
        failed = failed or code != 0
    failed = failed or str(row.get("status", "")).lower() in {"error", "failed", "failure"}
    state, reason = "attempted", "terminal_result_missing"
    if failed:
        state, reason = "failed", "operation_failed"
    elif output or code is not None:
        state, reason = "unresolved", "result_does_not_confirm_operation"
    artifact = _artifact_url(str(obj.get("web_url") or obj.get("html_url") or obj.get("url") or text))
    values = asdict(op)
    if artifact and op.provider != "git":
        values.update(artifact_url=artifact[0], repository=artifact[1], artifact_id=artifact[2], artifact_key=artifact[3])
    if not failed and single and op.reason != "help_or_dry_run":
        if op.provider == "git":
            if code == 0:
                state, reason = "confirmed", "terminal_exit_zero"
            if op.operation == "commit" and code == 0:
                commit = re.search(r"^\[[^\]\n]*?\b([0-9a-f]{7,64})\]", text, re.MULTILINE)
                if commit:
                    sha = commit.group(1)
                    values["artifact_id"] = sha
                    # Abbreviations are displayed but cannot establish global distinct identity.
                    if len(sha) in {40, 64} and values["repository"]:
                        values["artifact_key"] = f"{values['repository']}@{sha}"
                else:
                    state, reason = "unresolved", "commit_identity_missing"
        elif op.operation == "merge":
            if obj.get("merged") is True or artifact and obj.get("state") == "merged":
                state, reason = "confirmed", "provider_reports_merged"
        elif op.operation == "create":
            if artifact and (code == 0 or op.source == "mcp" or obj.get("id") is not None):
                state, reason = "confirmed", "created_artifact_returned"
        elif code == 0 or (op.source == "mcp" and output and (obj.get("id") is not None or artifact)):
            state, reason = "confirmed", "paired_terminal_result"
    if not single:
        state, reason = "unresolved", "compound_command_result_ambiguous"
    if op.operation == "merge" and (obj.get("already_merged") is True or "already merged" in str(obj.get("message") or "").lower()):
        state, reason = "unresolved", "merge_previously_completed"
    if op.reason == "help_or_dry_run":
        reason = op.reason
    values.update(state=state, reason=reason)
    return GitOperation(**values)


def _compound_git_observations(row: dict[str, Any]) -> list[tuple[int, GitOperation]]:
    """Identify explicit commands without assigning a compound result to any one command."""
    if not row.get("is_shell_call") and shell_tool_name(row.get("tool_name")) not in STRUCTURED_SHELL_TOOLS:
        return []
    command = shell_command(row.get("tool_name"), row.get("raw_attrs_json"), row.get("input_preview_redacted"))
    if (len(command) > _MAX_COMMAND_CHARS or not any(mark in command for mark in ";&|\n")
            or any(mark in command for mark in ("$(", "`", "<<"))):
        return []
    try:
        parts = shell_command_parts(command, reject_groups=True)
    except ValueError:
        return []
    if not _COMMAND_BOUNDARIES.intersection(parts):
        return []
    observations = []
    for index, part in enumerate(parts):
        if index and parts[index - 1] not in _COMMAND_BOUNDARIES:
            continue
        if part in _COMMAND_BOUNDARIES:
            continue
        if _SHELL_CONTROL.match(part):
            return []
        # Earlier commands can change the worktree. Only explicit repo flags
        # on individual provider commands establish a repository here.
        op, _ = _cli_operation(part, None)
        if op is not None:
            observations.append((index, replace(op, state="unresolved", reason="compound_command_result_ambiguous")))
    return observations


def _git_observations(row: dict[str, Any]):
    compound = _compound_git_observations(row)
    if compound:
        yield from compound
    elif (op := operation_for_tool(row)) is not None:
        yield None, op


def _operations_with_receipts(calls):
    """Pair a yielded create command with its own later, passive terminal poll."""
    pending = {}
    for row in calls:
        tool = shell_tool_name(row.get("tool_name"))
        observations = list(_git_observations(row))
        if tool == "exec_command" and (pending or any(op.operation == "create" for _, op in observations)):
            attrs = _object(row.get("raw_attrs_json"))
            output = _object(row.get("output_preview_redacted") or attrs.get("gen_ai.client.tool.output"))
            handle = output.get("session_id")
            if type(handle) is int and output.get("exit_code") is None:
                key = row["session_id"], handle
                if previous := pending.pop(key, None):
                    yield previous
                if len(observations) == 1:
                    index, op = observations[0]
                    if index is None and op.operation == "create" and op.reason == "result_does_not_confirm_operation":
                        pending[key] = (row, index, op)
                        continue
        elif pending and tool == "write_stdin":
            attrs = _object(row.get("raw_attrs_json"))
            inputs = _object(row.get("input_preview_redacted")) or _object(attrs.get("gen_ai.client.tool.input"))
            handle = inputs.get("session_id")
            if type(handle) is int and (original := pending.pop((row["session_id"], handle), None)):
                start, index, op = original
                output = _object(row.get("output_preview_redacted") or attrs.get("gen_ai.client.tool.output"))
                if inputs.get("chars", "") == "" and row["seq"] > start["seq"] and row.get("status") != "error":
                    if output.get("session_id") == handle and output.get("exit_code") is None:
                        pending[row["session_id"], handle] = original
                        continue
                    if type(output.get("exit_code")) is int:
                        terminal = operation_for_tool({**start, "output_preview_redacted": output})
                        if terminal and (terminal.state == "failed" or
                                (terminal.state == "confirmed" and f":{op.artifact_kind}:" in (terminal.artifact_key or ""))):
                            yield {**start, "result_tool_call_id": row["id"]}, index, terminal
                            continue
                yield original
        for index, op in observations:
            yield row, index, op
    yield from pending.values()


# Only a final projection of fields from the awaited provider response is a receipt.
# A URL printed by another statement in the same cell is insufficient.
_PROJECTED_CREATE = re.compile(
    r"(?:^|[;\n])\s*const\s+(?P<response>\w+)\s*=\s*await\s+tools\.(?P<tool>\w+)"
    r"\(\s*\w+\s*\)\s*;\s*(?:store\(\s*[\"']\w+[\"']\s*,\s*(?P=response)\s*\)\s*;\s*)?"
    r"const\s+(?P<item>\w+)\s*=\s*(?P=response)\.structuredContent\??\.result\s*;\s*"
    r"text\(\s*(?P=item)\s*\?\s*\{(?P<fields>[\w\s:,.?]+)\}\s*:\s*(?P=response)\s*\)\s*;?\s*\Z"
)


def _broker_create_receipt(conn: sqlite3.Connection, row: dict, op: GitOperation) -> tuple[GitOperation, str] | None:
    """Follow the observed broker cell to its native wrapper and terminal return."""
    attrs = _object(row.get("raw_attrs_json"))
    cell, namespace = attrs.get("cell.id"), attrs.get("tool_namespace")
    if not cell or not namespace or not attrs.get("runtime_tool_call_id"):
        return None
    wrappers = conn.execute("""
        SELECT tc.id,tc.raw_attrs_json FROM tool_calls tc
        WHERE tc.session_id=? AND tc.tool_name='exec' AND tc.logical_call_id=(
            SELECT MIN(json_extract(raw_attrs_json,'$.call_id')) FROM steps
            WHERE session_id=? AND summary='code_mode.handler.execute'
              AND json_extract(raw_attrs_json,'$."cell.id"')=?
            HAVING COUNT(DISTINCT json_extract(raw_attrs_json,'$.call_id'))=1)
        AND tc.status NOT IN ('error','failed','failure') LIMIT 2
    """, (row["session_id"], row["session_id"], cell)).fetchall()
    if len(wrappers) != 1:
        return None
    parent_id, parent_attrs = wrappers[0]
    parent = _object(parent_attrs)
    code = parent.get("gen_ai.client.tool.input")
    if not isinstance(code, str) or len(code) > _MAX_COMMAND_CHARS:
        return None
    projection = _PROJECTED_CREATE.search(code)
    tool = f"{namespace}__{attrs.get('tool_name')}"
    if not projection or projection["tool"] != tool or code.count(f"tools.{tool}(") != 1:
        return None
    fields = {}
    for entry in projection["fields"].split(","):
        pair = re.fullmatch(r"(\w+)\s*:\s*" + re.escape(projection["item"]) + r"\.(\w+(?:\??\.\w+)*)", entry.strip())
        if not pair or pair[1] in fields:
            return None
        fields[pair[1]] = pair[2]
    output = parent.get("gen_ai.client.tool.output")
    if isinstance(output, str):
        try:
            output = _json.loads(output)
        except ValueError:
            return None
    if not isinstance(output, list) or not output or not isinstance(output[-1], dict):
        return None
    result = _object(output[-1].get("text"))
    returned = {source: result.get(label) for label, source in fields.items()}
    url = returned.get("web_url") or returned.get("html_url")
    number = returned.get("iid" if op.provider == "gitlab" else "number")
    if not isinstance(url, str) or type(number) is not int:
        return None
    artifact = _artifact_url(url)
    if not artifact or artifact[0] != url or artifact[2] != str(number) or f":{op.artifact_kind}:" not in artifact[3]:
        return None
    return replace(op, state="confirmed", reason="created_artifact_returned", artifact_url=url,
                   repository=artifact[1], artifact_id=artifact[2], artifact_key=artifact[3]), parent_id


def _resolve_commit(conn, evidence_id: str, op: GitOperation, row: dict,
                    *, roots: GitRootResolver | None = None) -> GitOperation:
    """Resolve a commit receipt in its recorded checkout, including subfolders."""
    short = op.artifact_id or ""
    if (op.provider != "git" or op.operation != "commit" or op.state != "confirmed"
            or not op.repository or not re.fullmatch(r"[0-9a-f]{7,64}", short)):
        return op
    inputs = _object(row.get("input_preview_redacted"))
    directory = _normalized_absolute_path(inputs.get("workdir") or _object(row.get("raw_attrs_json")).get("gen_ai.client.cwd") or op.repository)
    if not directory:
        return op
    verified_root = (roots or GitRootResolver()).find(Path(directory))
    prior = conn.execute(
        "SELECT json_extract(raw_json,'$.artifact_key'),json_extract(raw_json,'$.repository') "
        "FROM evidence WHERE id=?", (evidence_id,),
    ).fetchone()
    if verified_root:
        directory = verified_root
    elif prior and isinstance(prior[1], str) and Path(directory).is_relative_to(Path(prior[1])):
        directory = prior[1]
    if len(short) in {40, 64}:
        return replace(op, repository=directory, artifact_key=f"{directory}@{short}")
    # Retain a previously resolved identity when a temporary checkout disappears.
    prefix = directory + "@"
    if prior and isinstance(prior[0], str) and prior[0].startswith(prefix + short):
        return replace(op, repository=directory, artifact_key=prior[0])
    env = {"PATH": os.environ.get("PATH", os.defpath), "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_NO_REPLACE_OBJECTS": "1",
           "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""}
    try:
        git_dir = Path(directory) / ".git"
        if not git_dir.exists():
            return op
        git = ["git", "--no-pager", "-C", directory]
        lookup = subprocess.run([*git, "rev-parse", f"--disambiguate={short}"], env=env,
                                capture_output=True, text=True, timeout=2, check=True)
        sha = lookup.stdout.strip()
        if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", sha) or not sha.startswith(short):
            return op
        kind = subprocess.run([*git, "cat-file", "-t", sha], env=env,
                              capture_output=True, text=True, timeout=2, check=True)
        if kind.stdout.strip() == "commit":
            return replace(op, repository=directory, artifact_key=prefix + sha)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return op


def backfill_commit_keys(conn: sqlite3.Connection) -> None:
    roots = GitRootResolver()
    candidates = conn.execute("""
        SELECT e.id AS evidence_id,e.raw_json AS receipt,tc.* FROM evidence e
        JOIN tool_calls tc ON tc.id=json_extract(e.raw_json,'$.tool_call_id')
        WHERE e.kind='vcs_operation' AND json_extract(e.raw_json,'$.provider')='git'
        AND json_extract(e.raw_json,'$.operation')='commit' AND json_extract(e.raw_json,'$.state')='confirmed'
        AND json_extract(e.raw_json,'$.artifact_key') IS NULL
    """)
    columns = [field[0] for field in candidates.description]
    for raw in candidates.fetchall():
        row = dict(zip(columns, raw, strict=True))
        receipt = _object(row.pop("receipt"))
        op = GitOperation(**{k: v for k, v in receipt.items() if k in GitOperation.__dataclass_fields__})
        for call in tool_invocations(row):
            if call.get("wrapper_index") != receipt.get("invocation_index"):
                continue
            resolved = _resolve_commit(conn, row["evidence_id"], op, call, roots=roots)
            if resolved.artifact_key:
                conn.execute("UPDATE evidence SET raw_json=json_set(raw_json,'$.artifact_key',?,'$.repository',?), "
                             "updated_at=? WHERE id=?", (resolved.artifact_key, resolved.repository,
                             datetime.now(UTC).isoformat(), row["evidence_id"]))
            break


def _git_invocations(conn: sqlite3.Connection, session_ids: set[str] | None, *, legacy_tool_inputs: bool):
    if legacy_tool_inputs:
        columns = 'source.*'
        source_join = ''
        order = ''
    else:
        columns = 'tc.*, source.logical_call_id, source.is_shell_call'
        source_join = 'CROSS JOIN tool_invocations tc ON tc.source_call_id=source.id'
        order = ',tc.wrapper_index'
    where = f"WHERE st.session_id IN ({','.join('?' for _ in session_ids)})" if session_ids is not None else ''
    rows = conn.execute(f"""
        SELECT {columns}, st.seq, st.started_at AS observed_at, s.repo_id, r.full_name AS repository
        FROM steps st CROSS JOIN tool_calls source INDEXED BY idx_tool_calls_step
          ON source.step_id=st.id AND source.session_id=st.session_id
        {source_join}
        JOIN sessions s ON s.id=st.session_id LEFT JOIN repos r ON r.id=s.repo_id
        {where} ORDER BY st.session_id,st.seq{order}
    """, sorted(session_ids) if session_ids is not None else [])
    fields = [field[0] for field in rows.description]
    for raw in rows:
        row = dict(zip(fields, raw, strict=True))
        if legacy_tool_inputs:
            yield from tool_invocations(row)
        else:
            # Receipts continue to reference their captured outer call and ordinal.
            row['id'] = row['source_call_id']
            yield row


def stale_project_git_sessions(conn: sqlite3.Connection, session_ids: set[str]) -> set[str]:
    """Find retained commit targets contradicted by recorded command directories."""
    roots = GitRootResolver()
    stale = set()
    rows = conn.execute("""
        SELECT e.session_id,tc.input_preview_redacted,tc.raw_attrs_json,
               json_extract(e.raw_json,'$.repository')
        FROM evidence e JOIN tool_invocations tc
          ON tc.source_call_id=json_extract(e.raw_json,'$.tool_call_id')
          AND tc.wrapper_index IS json_extract(e.raw_json,'$.invocation_index')
        WHERE e.session_id IN (SELECT value FROM json_each(?))
          AND e.kind='vcs_operation' AND json_valid(e.raw_json)
          AND json_extract(e.raw_json,'$.provider')='git'
          AND json_extract(e.raw_json,'$.operation')='commit'
          AND json_extract(e.raw_json,'$.state')='confirmed'
    """, (_dump(sorted(session_ids)),))
    for sid, inputs, attrs, repository in rows:
        directory = _normalized_absolute_path(_object(inputs).get("workdir") or _object(attrs).get("gen_ai.client.cwd"))
        if not directory:
            continue
        actual = roots.find(Path(directory))
        if actual and actual != repository or not actual and (
            not isinstance(repository, str) or not Path(directory).is_relative_to(Path(repository))
        ):
            stale.add(str(sid))
    return stale


def refresh_git_activity(conn: sqlite3.Connection, *, session_ids: set[str] | None = None,
                         legacy_tool_inputs: bool = False) -> dict[str, int]:
    """Reconcile only this projection's rows; caller owns the transaction."""
    if session_ids == set():
        return {"operations": 0}
    now = datetime.now(UTC).isoformat()
    seen: set[str] = set()
    roots = GitRootResolver()
    projected = _git_invocations(conn, session_ids, legacy_tool_inputs=legacy_tool_inputs)
    for row, index, op in _operations_with_receipts(projected):
        identity = f"{row['session_id']}:{row.get('logical_call_id') or row['id']}"
        if row.get("wrapper_index") is not None:
            identity += f":invocation:{row['wrapper_index']}"
        if index is not None:
            identity += f":command:{index}"
        evidence_id = "vcs_" + hashlib.sha256(identity.encode()).hexdigest()[:32]
        op = _resolve_commit(conn, evidence_id, op, row, roots=roots)
        if (op.source == "mcp" and op.operation == "create" and op.state == "attempted"
                and (receipt := _broker_create_receipt(conn, row, op))):
            op, row["result_tool_call_id"] = receipt
        seen.add(evidence_id)
        observed_at = row["observed_at"] if _object(row["raw_attrs_json"]).get("reflect.time.provenance") not in {"inferred", "synthetic"} else None
        payload = {"schema_version": 1, **asdict(op), "tool_call_id": row["id"], "logical_call_id": row.get("logical_call_id"), "invocation_index": row.get("wrapper_index"), "observed_at": observed_at}
        if "result_tool_call_id" in row:
            payload["result_tool_call_id"] = row["result_tool_call_id"]
        conn.execute("""
            INSERT INTO evidence(id,session_id,step_id,repo_id,kind,summary,confidence,raw_json,created_at,updated_at)
            VALUES(?,?,?,?, 'vcs_operation', ?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
            step_id=excluded.step_id, repo_id=excluded.repo_id, summary=excluded.summary,
            confidence=excluded.confidence, raw_json=excluded.raw_json, updated_at=excluded.updated_at
        """, (evidence_id, row["session_id"], row["step_id"], row["repo_id"], f"{op.provider} {op.operation}: {op.state}", 1.0 if op.state == "confirmed" else 0.0, _dump(payload), now, now))
    stale_where = f" AND session_id IN ({','.join('?' for _ in session_ids)})" if session_ids is not None else ""
    old_ids = [r[0] for r in conn.execute("SELECT id FROM evidence WHERE kind='vcs_operation'" + stale_where, sorted(session_ids) if session_ids is not None else [])]
    conn.executemany("DELETE FROM evidence WHERE id=? AND kind='vcs_operation'", [(i,) for i in old_ids if i not in seen])
    return {"operations": len(seen)}


def git_activity(conn: sqlite3.Connection, *, session_ids: set[str] | None = None, date_from: str | None = None, date_to: str | None = None, limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """Read derived facts only, including exact scoped totals before pagination."""
    clauses, params = ["e.kind='vcs_operation'"], []
    if session_ids is not None:
        clauses.append("e.session_id IN (%s)" % (",".join("?" for _ in session_ids) or "NULL"))
        params.extend(sorted(session_ids))
    base_where = " AND ".join(clauses)
    undated = conn.execute("SELECT COUNT(*) FROM evidence e JOIN sessions s ON s.id=e.session_id WHERE " + base_where + " AND julianday(json_extract(e.raw_json,'$.observed_at')) IS NULL", params).fetchone()[0]
    if date_from:
        clauses.append("julianday(json_extract(e.raw_json,'$.observed_at')) >= julianday(?)")
        params.append(date_from)
    if date_to:
        clauses.append("julianday(json_extract(e.raw_json,'$.observed_at')) < julianday(?)")
        params.append(date_to)
    source = "FROM evidence e JOIN sessions s ON s.id=e.session_id WHERE " + " AND ".join(clauses)
    state = "json_extract(e.raw_json,'$.state')"
    action = "json_extract(e.raw_json,'$.operation')"
    kind = "json_extract(e.raw_json,'$.artifact_kind')"
    key = "json_extract(e.raw_json,'$.artifact_key')"
    counts: dict[str, int] = {}
    for label, artifact_kind, operation in (
        ("distinct_commits", "commit", "commit"),
        ("created_pull_requests", "pull_request", "create"),
        ("created_merge_requests", "merge_request", "create"),
        ("merged_pull_requests", "pull_request", "merge"),
        ("merged_merge_requests", "merge_request", "merge"),
    ):
        counts[label] = conn.execute(f"SELECT COUNT(DISTINCT {key}) {source} AND {state}='confirmed' AND {kind}=? AND {action}=?", [*params, artifact_kind, operation]).fetchone()[0]
    states = dict(conn.execute(f"SELECT {state},COUNT(*) {source} GROUP BY {state}", params).fetchall())
    provider = "json_extract(e.raw_json,'$.provider')"
    command_counts = [
        {"provider": provider_name, "operation": operation, "count": count}
        for provider_name, operation, count in conn.execute(
            f"SELECT {provider}, {action}, COUNT(*) {source} GROUP BY 1, 2 ORDER BY 3 DESC, 1, 2", params
        )
    ]
    unidentified, successful_commits = conn.execute(f"""
        SELECT COUNT(*) FILTER (WHERE {key} IS NULL), COUNT(*) FILTER (WHERE {kind}='commit' AND {action}='commit')
        {source} AND {state}='confirmed' AND {action} IN ('create','commit','merge')
    """, params).fetchone()
    rows = conn.execute("SELECT e.id,e.session_id,e.step_id,e.raw_json " + source + " ORDER BY julianday(json_extract(e.raw_json,'$.observed_at')) DESC,e.id LIMIT ? OFFSET ?", [*params, max(0, min(limit, 500)), max(0, offset)]).fetchall()
    records = [{"evidence_id": r[0], "session_id": r[1], "step_id": r[2], **_object(r[3])} for r in rows]
    return {
        "scope": {"date_from": date_from, "date_to": date_to, "captured_sessions_only": True},
        "total_operations": sum(states.values()), "states": states, **counts,
        "undated_operations": undated,
        "command_counts": command_counts,
        "unidentified_confirmed_artifacts": unidentified,
        "successful_commit_records": successful_commits,
        "operations": records,
    }
