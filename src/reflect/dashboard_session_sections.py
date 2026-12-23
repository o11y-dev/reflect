"""Independent bounded session panels over published canonical evidence."""
from contextlib import closing

from reflect.store.snapshots import active_publication
from reflect.store.sqlite import connect_sqlite_read_only
from reflect.views.file_activity import read_file_activity
from reflect.views.measurements import build_measurements


def load_session_section(db_path, session_id: str, section: str):
    if section not in {'summary', 'execution', 'changes', 'evidence'}:
        raise ValueError('Unknown session section')
    with closing(connect_sqlite_read_only(db_path, profile=None)) as db:
        if not db.execute('SELECT 1 FROM sessions WHERE id=?', (session_id,)).fetchone():
            raise KeyError('Session not found in captured telemetry')
        if section == 'summary':
            measurement = build_measurements(db, session_ids={session_id}, usage_only=True)
            data = {**measurement.totals, 'session_count': 1, 'coverage': measurement.coverage}
            if measurement.coverage.get('cost_status') != 'complete':
                data['priced_cost_usd'] = data.get('estimated_cost_usd')
                data['estimated_cost_usd'] = None
            rollup = db.execute('SELECT tool_call_count,error_count FROM session_rollups WHERE session_id=?', (session_id,)).fetchone()
            data.update(tool_call_count=rollup[0] if rollup else None, failure_count=rollup[1] if rollup else None)
        elif section == 'changes':
            data = read_file_activity(db, session_id).model_dump()
        elif section == 'execution':
            rows = db.execute('''SELECT ti.id,ti.tool_name,ti.status,ti.duration_ms,ti.parent_call_id,
                  substr(ti.input_preview_redacted,1,512) AS input,
                  substr(coalesce(ti.error_message_redacted,ti.output_preview_redacted),1,512) AS result
                FROM tool_invocations ti JOIN steps st ON st.id=ti.step_id
                WHERE ti.session_id=? ORDER BY st.seq,ti.wrapper_index,ti.id LIMIT 101''', (session_id,))
            columns = [column[0] for column in rows.description]
            records = [dict(zip(columns, row, strict=True)) for row in rows]
            data = {'invocations': records[:100], 'truncated': len(records) > 100}
        else:
            rows = db.execute('''SELECT cf.id,cf.step_id,cf.kind AS type,cf.role,st.started_at AS timestamp,
                  substr(cf.content_preview_redacted,1,1024) AS content
                FROM conversation_facts cf JOIN steps st ON st.id=cf.step_id
                WHERE cf.session_id=? ORDER BY st.seq,cf.id LIMIT 101''', (session_id,))
            columns = [column[0] for column in rows.description]
            records = [dict(zip(columns, row, strict=True)) for row in rows]
            data = {'events': records[:100], 'truncated': len(records) > 100}
        publication = active_publication(db)
    return {'section': section, 'data': data, 'source_generation': publication.generation if publication else None}
