"""Materialize nested operations from completed wrappers during preparation."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from reflect.store.sqlite import id_scope
from reflect.tool_inputs import skill_invocation_name, tool_invocations


def _invoked_skill_name(raw, name, preview):
    attrs = json.loads(raw or '{}')
    attrs = attrs if isinstance(attrs, dict) else {}
    if preview and not (attrs.get('gen_ai.client.tool.input') or attrs.get('tool.input')):
        attrs['gen_ai.client.tool.input'] = preview
    return skill_invocation_name(attrs, name) or None


def refresh_skill_invocation_names(
    conn, *, session_ids: set[str] | None = None,
) -> None:
    """Project only named invocation metadata during canonical preparation."""
    scope, params = id_scope('t.session_id', session_ids)
    for call_id, name, raw, preview in conn.execute(f"""
        SELECT t.id,t.tool_name,t.raw_attrs_json,t.input_preview_redacted FROM tool_calls t
        WHERE {scope}
          AND (lower(t.tool_name) GLOB '*skill' OR t.invoked_skill_name IS NOT NULL)
    """, params):
        label = _invoked_skill_name(raw, name, preview)
        conn.execute('UPDATE tool_calls SET invoked_skill_name=? WHERE id=? AND invoked_skill_name IS NOT ?',
                     (label, call_id, label))
    for parent, ordinal, name, raw, preview in conn.execute(f"""
        SELECT w.parent_call_id,w.ordinal,w.tool_name,w.attrs,w.input_preview
        FROM wrapped_invocations w JOIN tool_calls t ON t.id=w.parent_call_id
        WHERE {scope}
          AND (lower(w.tool_name) GLOB '*skill' OR w.invoked_skill_name IS NOT NULL)
    """, params):
        label = _invoked_skill_name(raw, name, preview)
        conn.execute('UPDATE wrapped_invocations SET invoked_skill_name=? WHERE parent_call_id=? AND ordinal=? AND invoked_skill_name IS NOT ?',
                     (label, parent, ordinal, label))


@dataclass(frozen=True)
class _NativeCall:
    id: str
    names: set[str]
    arguments: dict | None
    has_input: bool
    output: str | None
    status: str
    exit_code: int | None


def _present(value: object) -> bool:
    return value is not None and (not isinstance(value, str) or value.strip() not in {'', 'null'})


def _native_call(raw) -> _NativeCall:
    call_id, name, raw_attrs, preview_in, preview_out, status = raw
    attrs = json.loads(raw_attrs or '{}')
    attrs = attrs if isinstance(attrs, dict) else {}
    names = {name}
    namespace, raw_name = attrs.get('tool_namespace'), attrs.get('tool_name')
    if namespace and raw_name:
        names.add(f'{namespace}__{raw_name}')
    inputs = attrs.get('gen_ai.client.tool.input')
    if not _present(inputs):
        inputs = preview_in
    if isinstance(inputs, str):
        try:
            arguments = json.loads(inputs)
        except ValueError:
            arguments = None
    else:
        arguments = inputs
    output = attrs.get('gen_ai.client.tool.output')
    if not _present(output):
        output = preview_out
    if not _present(output):
        output = None
    elif not isinstance(output, str):
        output = json.dumps(output, separators=(',', ':'))
    code = attrs.get('process.exit.code', attrs.get('exit_code'))
    return _NativeCall(call_id, names, arguments if isinstance(arguments, dict) else None,
                       _present(inputs), output, status, code if type(code) is int else None)


def _decoded_with_lineage(children: list[dict], natives: list[_NativeCall]):
    """Resolve exact arguments first, then link only one-to-one unnamed arguments."""
    if not natives:
        yield from ((child, None) for child in children)
        return
    exact = []
    unmatched = []
    for child in children:
        matches = [call for call in natives if child['tool_name'] in call.names and
                   call.arguments == child['raw_attrs_json']['gen_ai.client.tool.input']]
        (exact if matches else unmatched).append((child, matches))
    ambiguous_names = set()
    for child, matches in exact:
        if len(matches) == 1 and sum(matches[0] in related for _, related in exact) == 1:
            yield child, matches[0]
        else:
            ambiguous_names.add(child['tool_name'])
    for child, _ in unmatched:
        candidates = [call for call in natives if call.arguments is None and child['tool_name'] in call.names]
        if not candidates:
            yield child, None
        elif (len(candidates) == 1 and ambiguous_names.isdisjoint(candidates[0].names)
              and sum(other['tool_name'] in candidates[0].names for other, _ in unmatched) == 1):
            yield child, candidates[0]


def _recover_decoded_child(child: dict[str, Any], native: _NativeCall) -> dict[str, Any] | None:
    # The canonical identity remains the wrapper and ordinal when supplying
    # literal evidence. A complete native observation keeps its own identity.
    has_result = native.output is not None or native.exit_code is not None or native.status in {'error', 'failed', 'failure'}
    if native.has_input and (native.arguments is None or has_result or child['output_preview_redacted'] is None):
        return None
    if has_result:
        attrs = child['raw_attrs_json'].copy()
        attrs.pop('process.exit.code', None)
        if native.exit_code is not None:
            attrs['process.exit.code'] = native.exit_code
        return {**child, 'raw_attrs_json': attrs, 'status': native.status, 'output_preview_redacted': native.output}
    return child


def refresh_invocations(conn, session_ids: set[str]) -> None:
    for session_id in sorted(session_ids):
        rows = conn.execute(
            """
            SELECT id,tool_name,raw_attrs_json,input_preview_redacted,output_preview_redacted,logical_call_id
            FROM tool_calls WHERE session_id=? AND tool_name IN ('exec','functions.exec','functions__exec')
        """,
            (session_id,),
        )
        columns = [c[0] for c in rows.description]
        # Prefer individually captured broker calls for a correlated cell.
        previous_parents = set(map(tuple, conn.execute(
            """SELECT child_call_id,parent_call_id FROM broker_invocation_parents
               WHERE child_call_id IN (SELECT id FROM tool_calls WHERE session_id=?)""", (session_id,),
        )))
        # Scan the session's children once, then look up their owner and parent.
        parents = set(map(tuple, conn.execute(
            """
            WITH owners AS (
              SELECT json_extract(raw_attrs_json,'$."cell.id"') cell,
                     MIN(json_extract(raw_attrs_json,'$.call_id')) logical_id
              FROM steps WHERE session_id=? AND summary='code_mode.handler.execute'
              GROUP BY cell HAVING count(DISTINCT json_extract(raw_attrs_json,'$.call_id'))=1
            )
            SELECT child.id,parent.id FROM tool_calls child
            CROSS JOIN owners ON owners.cell=json_extract(child.raw_attrs_json,'$."cell.id"')
            CROSS JOIN tool_calls parent ON parent.session_id=child.session_id AND parent.logical_call_id=owners.logical_id
            WHERE child.session_id=? AND json_extract(child.raw_attrs_json,'$."runtime_tool_call_id"') IS NOT NULL
              AND parent.tool_name IN ('exec','functions.exec','functions__exec') AND child.id!=parent.id
        """,
            (session_id, session_id),
        )))
        conn.executemany("DELETE FROM broker_invocation_parents WHERE child_call_id=? AND parent_call_id=?",
                         previous_parents - parents)
        conn.executemany("INSERT INTO broker_invocation_parents VALUES (?,?)", parents - previous_parents)
        captured = {}
        for parent, *raw in conn.execute(
            """
            SELECT b.parent_call_id,c.id,c.tool_name,c.raw_attrs_json,c.input_preview_redacted,
                   c.output_preview_redacted,c.status
            FROM tool_calls c JOIN broker_invocation_parents b ON b.child_call_id=c.id WHERE c.session_id=?
        """,
            (session_id,),
        ):
            captured.setdefault(parent, []).append(_native_call(raw))
        stale = set(map(tuple, conn.execute(
            "SELECT parent_call_id,ordinal FROM wrapped_invocations WHERE parent_call_id IN "
            "(SELECT id FROM tool_calls WHERE session_id=?)",
            (session_id,),
        )))
        for raw in rows:
            row = dict(zip(columns, raw, strict=True))
            children = [child for child in tool_invocations(row) if 'wrapper_index' in child]
            for child, native in _decoded_with_lineage(children, captured.get(row['id'], [])):
                if native is not None:
                    child = _recover_decoded_child(child, native)
                    if child is None:
                        continue
                preview = child["input_preview_redacted"]
                stale.discard((row["id"], child["wrapper_index"]))
                conn.execute(
                    """INSERT INTO wrapped_invocations
                       (parent_call_id,ordinal,tool_name,status,attrs,input_hash,input_preview,output_preview,native_call_id)
                       VALUES (?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(parent_call_id,ordinal) DO UPDATE SET
                         (tool_name,status,attrs,input_hash,input_preview,output_preview,native_call_id)=
                         (excluded.tool_name,excluded.status,excluded.attrs,excluded.input_hash,excluded.input_preview,excluded.output_preview,excluded.native_call_id)
                       WHERE (tool_name,status,attrs,input_hash,input_preview,output_preview,native_call_id) IS NOT
                         (excluded.tool_name,excluded.status,excluded.attrs,excluded.input_hash,excluded.input_preview,excluded.output_preview,excluded.native_call_id)""",
                    (
                        row["id"],
                        child["wrapper_index"],
                        child["tool_name"],
                        child["status"],
                        json.dumps(child["raw_attrs_json"], separators=(",", ":")),
                        hashlib.sha256(preview.encode()).hexdigest(),
                        preview,
                        child["output_preview_redacted"],
                        native.id if native else None,
                    ),
                )
        conn.executemany("DELETE FROM wrapped_invocations WHERE parent_call_id=? AND ordinal=?", stale)
