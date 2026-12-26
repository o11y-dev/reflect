"""Bounded, source-owned file operations; a path is not mutation evidence."""
from typing import Literal

from pydantic import Field

from reflect.execution_assessment import attrs_dict, edit_paths, explicit_exit
from reflect.schema.base import ReflectModel
from reflect.tool_outcomes import observed_tool_result

_OPERATIONS = {
    'read': 'read', 'read_file': 'read', 'readfile': 'read',
    'write': 'write', 'write_file': 'write', 'writefile': 'write', 'create_file': 'write',
    'edit': 'edit', 'edit_file': 'edit', 'multiedit': 'edit', 'apply_patch': 'edit',
    'delete_file': 'delete', 'remove_file': 'delete',
}
_PAYLOAD_LIMIT = 32768
_SCAN_LIMIT = 500


class FileActivityItem(ReflectModel):
    operation: Literal['read', 'write', 'edit', 'delete', 'unknown']
    path: str | None
    state: Literal['observed', 'attempted', 'failed', 'unknown']
    mutation_confirmed: bool
    evidence_ref: dict[str, str]


class FileActivityPage(ReflectModel):
    items: list[FileActivityItem] = Field(default_factory=list)
    limit: int = 100
    truncated: bool = False


def read_file_activity(conn, session_id: str, *, limit: int = 100) -> FileActivityPage:
    """Read at most 500 invocations/file hooks, with bounded captured inputs."""
    if not 1 <= limit <= 100:
        raise ValueError('File activity limit must be in 1..100')
    cursor = conn.execute('''SELECT ti.id,ti.step_id,ti.tool_name,ti.status,
        substr(ti.raw_attrs_json,1,?),substr(ti.input_preview_redacted,1,?),substr(ti.output_preview_redacted,1,?)
        FROM tool_invocations ti JOIN steps st ON st.id=ti.step_id
        WHERE ti.session_id=? ORDER BY st.seq,ti.id LIMIT ?''',
        (_PAYLOAD_LIMIT + 1, _PAYLOAD_LIMIT + 1, _PAYLOAD_LIMIT + 1, session_id, _SCAN_LIMIT + 1))
    rows = cursor.fetchall()
    page = FileActivityPage(limit=limit, truncated=len(rows) > _SCAN_LIMIT)
    for call_id, step_id, name, status, raw, preview, output in rows[:_SCAN_LIMIT]:
        clipped = any(len(value or '') > _PAYLOAD_LIMIT for value in (raw, preview, output))
        page.truncated |= clipped
        attrs = attrs_dict(raw) if not clipped else {}
        payload = attrs_dict(attrs.get('gen_ai.client.tool.input')) or attrs_dict(preview)
        operation = _OPERATIONS.get(str(name).lower().rsplit('__', 1)[-1].rsplit('.', 1)[-1], 'unknown')
        paths = {str(path) for path in (
            attrs.get('gen_ai.client.file_path'), attrs.get('gen_ai.client.tool.input.file_path'),
            attrs.get('file.path'), payload.get('file_path'), payload.get('path'),
        ) if isinstance(path, str) and path}
        if operation in {'write', 'edit', 'delete'}:
            paths.update(edit_paths({'tool_name': name, 'raw_attrs_json': attrs,
                                     'input_preview_redacted': preview}) or set())
        if not paths and operation == 'unknown':
            continue
        result = attrs_dict(output) if not clipped else {}
        error = result.get('isError', result.get('is_error'))
        code = explicit_exit({'raw_attrs_json': attrs, 'output_preview_redacted': output if not clipped else None})
        terminal = (not clipped and attrs.get('reflect.tool.terminal') is not False
                    and (observed_tool_result(attrs) or isinstance(error, bool) or code is not None))
        known = terminal and (status in {'ok', 'error', 'success', 'failed', 'completed'}
                              or isinstance(error, bool) or code is not None)
        failed = known and (status in {'error', 'failed'} or error is True or code not in (None, 0))
        state = 'failed' if failed else 'observed' if known else 'attempted' if operation != 'unknown' else 'unknown'
        for path in sorted(paths) or [None]:
            page.items.append(FileActivityItem(operation=operation, path=path, state=state,
                mutation_confirmed=bool(path and known and not failed and operation in {'write', 'edit', 'delete'}),
                evidence_ref={'step_id': step_id, 'call_id': call_id}))
    # Source-owned file hooks can establish reads or edits without a tool call.
    hooks = conn.execute('''SELECT st.id,st.summary,substr(st.raw_attrs_json,1,?)
        FROM steps st WHERE st.session_id=?
          AND NOT EXISTS(SELECT 1 FROM tool_calls tc WHERE tc.step_id=st.id)
          AND (st.summary IN ('BeforeReadFile','BeforeFileEdit','AfterFileEdit')
            OR json_extract(st.raw_attrs_json,'$."gen_ai.client.hook.event"') IN ('BeforeReadFile','BeforeFileEdit','AfterFileEdit'))
        ORDER BY st.seq,st.id LIMIT ?''', (_PAYLOAD_LIMIT + 1, session_id, _SCAN_LIMIT + 1)).fetchall()
    page.truncated |= len(hooks) > _SCAN_LIMIT
    for step_id, summary, raw in hooks[:_SCAN_LIMIT]:
        if len(raw or '') > _PAYLOAD_LIMIT:
            page.truncated = True
            continue
        attrs = attrs_dict(raw)
        path = attrs.get('gen_ai.client.file_path')
        if not isinstance(path, str) or not path:
            continue
        event = attrs.get('gen_ai.client.hook.event') or summary
        failed = (str(attrs.get('gen_ai.client.status') or attrs.get('status') or '').lower()
                  in {'error', 'failed', 'failure'} or explicit_exit({'raw_attrs_json': attrs}) not in (None, 0))
        confirmed = event == 'AfterFileEdit' and not failed
        operation = 'read' if event == 'BeforeReadFile' else 'edit'
        recorded_operation = attrs.get('reflect.file.operation')
        if event == 'AfterFileEdit' and isinstance(recorded_operation, str) and recorded_operation in {'write', 'edit', 'delete'}:
            operation = recorded_operation
        page.items.append(FileActivityItem(operation=operation,
            path=path, state='failed' if failed else 'observed' if confirmed else 'attempted', mutation_confirmed=confirmed,
            evidence_ref={'step_id': step_id}))
    page.truncated |= len(page.items) > limit
    page.items = page.items[:limit]
    return page
