"""Prepare work categories once when canonical session evidence changes."""
from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

from reflect.missions import PROMPT_CHAR_LIMIT, PROMPT_LIMIT, classify_mission
from reflect.utils import _json_dumps, _json_loads


def refresh_session_missions(conn: sqlite3.Connection, session_ids: set[str] | None = None) -> None:
    if session_ids == set():
        return
    scope = '' if session_ids is None else 'WHERE s.id IN (SELECT value FROM json_each(?))'
    # Native adapters retain prompts on canonical steps; hooks additionally
    # expose conversation facts. Read both at preparation, once per step.
    prompt = """COALESCE(NULLIF(json_extract(st.raw_attrs_json,'$.\"gen_ai.client.prompt.text\"'),''),
                          json_extract(st.raw_attrs_json,'$.\"gen_ai.client.prompt\"'))"""
    rows = conn.execute(f"""
        SELECT s.id, (SELECT json_group_array(request) FROM (
          SELECT st.seq, substr(cf.content_preview_redacted,1,{PROMPT_CHAR_LIMIT}) AS request
          FROM conversation_facts cf JOIN steps st ON st.id=cf.step_id
          WHERE cf.session_id=s.id AND cf.kind='prompt' AND cf.role='user'
            AND trim(COALESCE(cf.content_preview_redacted,''))<>''
          UNION ALL
          SELECT st.seq, substr({prompt},1,{PROMPT_CHAR_LIMIT}) AS request FROM steps st
          WHERE st.session_id=s.id AND st.type IN ('conversation_event','llm_call')
            AND json_valid(st.raw_attrs_json) AND trim(COALESCE({prompt},''))<>''
            AND NOT EXISTS (SELECT 1 FROM conversation_facts cf WHERE cf.step_id=st.id
              AND cf.kind='prompt' AND cf.role='user' AND trim(COALESCE(cf.content_preview_redacted,''))<>'')
          ORDER BY seq LIMIT {PROMPT_LIMIT}
        )) FROM sessions s {scope}
        """, () if session_ids is None else (_json_dumps(sorted(session_ids)),))
    now = datetime.now(UTC).isoformat()
    for sid, requests in rows:
        mission = classify_mission(_json_loads(requests))
        conn.execute("""INSERT INTO session_missions(session_id,mission_json,updated_at) VALUES(?,?,?)
            ON CONFLICT(session_id) DO UPDATE SET mission_json=excluded.mission_json,updated_at=excluded.updated_at
            WHERE session_missions.mission_json<>excluded.mission_json""", (sid, mission.model_dump_json(), now))
