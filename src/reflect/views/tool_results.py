"""Bounded canonical result facts shared by quality and comparisons."""
from reflect.execution_assessment import attrs_dict
from reflect.store.sqlite import id_scope
from reflect.telemetry_facts import event_time
from reflect.tool_outcomes import observed_tool_result
from reflect.views.measurements import _attrs, _projection

_RESULT_KEYS = ('reflect.tool.terminal','gen_ai.client.hook.event','ide.hook.event','event.name',
    'process.exit.code','reflect.tool.result_at','reflect.tool.result_time_provenance','reflect.time.provenance')


def read_tool_results(conn, session_ids: set[str]) -> list[dict]:
    if not session_ids:
        return []
    scope,params = id_scope('ti.session_id',session_ids)
    cursor = conn.execute(f"""SELECT ti.id,ti.step_id,ti.session_id,ti.tool_name,ti.status,ti.input_hash,
        {_projection('ti.raw_attrs_json',_RESULT_KEYS)} attrs,
        {_projection('st.raw_attrs_json',_RESULT_KEYS)} step_attrs,st.ended_at,st.seq,eus.execution_unit_id
        FROM tool_invocations ti JOIN steps st ON st.id=ti.step_id
        LEFT JOIN execution_unit_steps eus ON eus.step_id=ti.step_id
        WHERE {scope}""",params)
    names = [column[0] for column in cursor.description]
    result = []
    for values in cursor:
        row = dict(zip(names,values,strict=True))
        attrs = _attrs(row.pop('attrs'),_RESULT_KEYS)
        step_attrs = _attrs(row.pop('step_attrs'),_RESULT_KEYS)
        row['known'] = observed_tool_result(attrs) and row['status'] in {'ok','error','success','failed','completed'}
        time = attrs.get('reflect.tool.result_at')
        if not time and observed_tool_result(step_attrs):
            time = row['ended_at']
        parsed_time = event_time(time)
        row['result_at'] = str(time) if (parsed_time and parsed_time.year>=2000 and attrs.get('reflect.tool.result_time_provenance',attrs.get('reflect.time.provenance')) in {None,'observed'}) else None
        row['failed'] = row['known'] and row['status'] in {'error','failed'}
        result.append(row)
    return sorted(result,key=lambda row:(row['result_at'] or '',row['seq'],row['id']))


def backfill_tool_result_times(conn) -> None:
    """Recover paired result time from retained canonical steps, never dispatch time."""
    from reflect.store.normalize import _logical_tool_call_id

    for sid,raw,ended in conn.execute("SELECT session_id,raw_attrs_json,ended_at FROM steps WHERE type IN ('tool_call','mcp_call','shell_command')"):
        attrs = attrs_dict(raw)
        if not observed_tool_result(attrs):
            continue
        logical = _logical_tool_call_id(attrs,'')
        if not logical:
            continue
        conn.execute("""UPDATE tool_calls SET raw_attrs_json=json_set(raw_attrs_json,
            '$."reflect.tool.terminal"',json('true'),'$."reflect.tool.result_at"',?,'$."reflect.tool.result_time_provenance"',?)
            WHERE session_id=? AND logical_call_id=? AND (
              json_extract(raw_attrs_json,'$."reflect.tool.result_at"') IS NULL
              OR julianday(json_extract(raw_attrs_json,'$."reflect.tool.result_at"'))<julianday(?))""",
            (ended,(attrs.get('reflect.time.provenance') or 'observed') if event_time(ended) and event_time(ended).year>=2000 else 'unavailable',sid,logical,ended))
