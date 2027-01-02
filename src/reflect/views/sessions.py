from __future__ import annotations

import sqlite3
from collections import defaultdict
from typing import Any

from reflect.schema.base import ReflectModel
from reflect.utils import _json_dumps


class SessionRow(ReflectModel):
    session_id: str
    agent: str | None = None
    repo: str | None = None
    project_id: str | None = None
    project_root: str | None = None
    project_source: str | None = None
    status: str
    title: str | None = None
    parent_session_id: str | None = None
    started_at: str
    last_active_at: str | None = None
    runtime_only: bool = False
    conversation_availability: str = "unknown"
    ended_at: str | None = None
    duration_ms: int
    event_count: int
    prompt_count: int
    tool_call_count: int
    failure_count: int
    input_tokens: int
    output_tokens: int
    cache_creation_tokens: int
    cache_read_tokens: int
    token_provenance: str
    primary_model: str | None = None
    estimated_cost_usd: float


class SessionPage(ReflectModel):
    rows: list[SessionRow]
    total: int
    limit: int
    offset: int


_WORK_SESSION_PREDICATE = """
NOT (
  EXISTS (
    SELECT 1 FROM steps context_step
    WHERE context_step.session_id = s.id AND context_step.type = 'memory_event'
  )
  AND NOT EXISTS (
    SELECT 1 FROM steps activity_step
    WHERE activity_step.session_id = s.id AND activity_step.type <> 'memory_event'
  )
  AND NOT EXISTS (SELECT 1 FROM llm_calls WHERE llm_calls.session_id = s.id)
  AND NOT EXISTS (SELECT 1 FROM tool_calls WHERE tool_calls.session_id = s.id)
  AND COALESCE(sr.prompt_count, 0) = 0
  AND COALESCE(sr.tool_call_count, 0) = 0
  AND COALESCE(sr.input_tokens, s.input_tokens, 0)
      + COALESCE(sr.output_tokens, s.output_tokens, 0)
      + COALESCE(sr.cache_write_tokens, s.cache_creation_tokens, 0)
      + COALESCE(sr.cache_read_tokens, s.cache_read_tokens, 0)
      + COALESCE(s.reasoning_tokens, 0) = 0
  AND COALESCE(sr.total_cost, s.estimated_cost_usd, 0) <= 0
)
"""

_FIRST_PROMPT = """substr(COALESCE(
  (SELECT trim(cf.content_preview_redacted)
   FROM conversation_facts cf JOIN steps st ON st.id = cf.step_id
   WHERE cf.session_id = s.id AND cf.kind = 'prompt' AND cf.role = 'user'
     AND trim(cf.content_preview_redacted) <> ''
   ORDER BY st.seq LIMIT 1),
  (SELECT first_prompt FROM (
    SELECT st.seq, COALESCE(
      NULLIF(trim(json_extract(st.raw_attrs_json, '$."gen_ai.client.prompt"')), ''),
      NULLIF(trim(json_extract(st.raw_attrs_json, '$."gen_ai.client.prompt.text"')), ''),
      NULLIF(trim(json_extract(st.raw_attrs_json, '$.prompt')), ''),
      NULLIF(trim(json_extract(st.raw_attrs_json, '$.input')), '')
    ) AS first_prompt
    FROM steps st INDEXED BY idx_steps_session_type
    WHERE st.session_id = s.id AND st.type IN ('conversation_event', 'llm_call')
      AND st.raw_attrs_json LIKE '%gen_ai.client.prompt%'
      AND json_valid(st.raw_attrs_json)
  ) WHERE first_prompt IS NOT NULL ORDER BY seq LIMIT 1)
), 1, 1024)"""


def project_filter(project_id: str) -> tuple[str, list[str]]:
    if project_id == "all":
        return "", []
    if project_id == "unassigned":
        return "s.workspace_id IS NULL", []
    return "s.workspace_id = ?", [project_id]


def list_projects(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return _cursor_dicts(conn.execute(f"""SELECT DISTINCT w.id,w.root_path,w.label,w.source_key
        FROM workspaces w JOIN sessions s ON s.workspace_id=w.id
        LEFT JOIN session_rollups sr ON sr.session_id=s.id
        WHERE {_WORK_SESSION_PREDICATE} ORDER BY w.root_path,w.id"""))


def session_first_prompts(conn: sqlite3.Connection, session_ids: set[str]) -> dict[str, str]:
    if not session_ids:
        return {}
    placeholders = ",".join("?" for _ in session_ids)
    rows = conn.execute(
        f"SELECT s.id, {_FIRST_PROMPT} FROM sessions s WHERE s.id IN ({placeholders})",
        sorted(session_ids),
    )
    return {sid: prompt for sid, prompt in rows if prompt}


def session_navigation_parents(conn: sqlite3.Connection, session_ids: set[str]) -> list[SessionRow]:
    """Bring ancestors of paginated matching rows into the session tree."""
    if not session_ids:
        return []
    parents = {row[0] for row in conn.execute("""
        WITH RECURSIVE ancestors(id) AS (
          SELECT value FROM json_each(?)
          UNION
          SELECT s.parent_session_id FROM ancestors a JOIN sessions s ON s.id = a.id
          WHERE s.parent_session_id IS NOT NULL
        ) SELECT id FROM ancestors
    """, (_json_dumps(sorted(session_ids)),))} - session_ids
    if not parents:
        return []
    return list_sessions(conn, session_ids=parents, limit=len(parents), include_context_only=True).rows


def list_sessions(
    conn: sqlite3.Connection,
    *,
    limit: int = 50,
    offset: int = 0,
    agent: str | None = None,
    repo: str | None = None,
    project_id: str = "all",
    model: str | None = None,
    status: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    min_cost: float | None = None,
    max_cost: float | None = None,
    min_failures: int | None = None,
    include_context_only: bool = False,
    session_ids: set[str] | None = None,
) -> SessionPage:
    """Return a paginated SQL-backed Sessions screen model."""
    page_limit = _clamp_limit(limit)
    page_offset = max(0, offset)
    where, params = _session_filters(
        agent=agent,
        repo=repo,
        model=model,
        status=status,
        date_from=date_from,
        date_to=date_to,
        min_cost=min_cost,
        max_cost=max_cost,
        min_failures=min_failures,
        include_context_only=include_context_only,
    )
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    project_clause, project_params = project_filter(project_id)
    if project_clause:
        where.append(project_clause)
        params.extend(project_params)
        where_sql = f"WHERE {' AND '.join(where)}"
    if session_ids is not None:
        where.append(f"s.id IN ({','.join('?' for _ in session_ids)})" if session_ids else "0=1")
        params.extend(sorted(session_ids))
        where_sql = f"WHERE {' AND '.join(where)}"
    total = conn.execute(
        f"""
        SELECT COUNT(*)
        FROM sessions s
        LEFT JOIN agents a ON a.id = s.agent_id
        LEFT JOIN repos r ON r.id = s.repo_id
        LEFT JOIN session_rollups sr ON sr.session_id = s.id
        {where_sql}
        """,
        params,
    ).fetchone()[0]
    cursor = conn.execute(
        f"""
        SELECT
          s.id AS session_id,
          COALESCE(a.name, sr.agent) AS agent,
          r.full_name AS repo,
          w.id AS project_id,
          w.root_path AS project_root,
          w.source_key AS project_source,
          s.status,
          s.title,
          s.parent_session_id,
          CASE
            WHEN (s.started_at IS NULL OR s.started_at = '' OR substr(s.started_at, 1, 4) < '2000')
              AND s.ended_at IS NOT NULL AND s.ended_at <> '' AND substr(s.ended_at, 1, 4) >= '2000'
            THEN s.ended_at
            ELSE s.started_at
          END AS started_at,
          s.ended_at,
          COALESCE(NULLIF(s.last_observed_at, ''), NULLIF(s.ended_at, ''), s.started_at) AS last_active_at,
          CASE WHEN COALESCE(a.name, sr.agent) = 'codex' AND s.parent_session_id IS NULL
            AND (SELECT st.type = 'runtime_span' AND st.summary GLOB 'code_mode.grpc.*'
                 FROM steps st WHERE st.session_id = s.id LIMIT 1)
            THEN NOT EXISTS (
              SELECT 1 FROM steps st WHERE st.session_id = s.id
                AND (st.type <> 'runtime_span' OR COALESCE(st.summary, '') NOT GLOB 'code_mode.grpc.*')
            ) ELSE 0 END AS runtime_only,
          CASE WHEN s.source_kind='native_session' OR EXISTS (
            SELECT 1 FROM raw_events re WHERE re.session_id=s.id AND re.source_type='native_session'
          ) THEN 'native'
          WHEN EXISTS (SELECT 1 FROM conversation_facts cf WHERE cf.session_id=s.id
            AND cf.role IN ('user','assistant') AND length(cf.content_preview_redacted)>0)
          THEN 'partial' ELSE 'telemetry_only' END AS conversation_availability,
          COALESCE(
            sr.duration_ms,
            CASE
              WHEN s.started_at IS NOT NULL AND s.ended_at IS NOT NULL
              THEN CAST((julianday(s.ended_at) - julianday(s.started_at)) * 86400000 AS INTEGER)
              ELSE 0
            END,
            0
          ) AS duration_ms,
          (SELECT COUNT(*) FROM steps st WHERE st.session_id = s.id) AS event_count,
          COALESCE(sr.prompt_count, 0) AS prompt_count,
          COALESCE(sr.tool_call_count, 0) AS tool_call_count,
          COALESCE(sr.error_count, s.failure_count, 0) AS failure_count,
          COALESCE(sr.input_tokens, s.input_tokens, 0) AS input_tokens,
          COALESCE(sr.output_tokens, s.output_tokens, 0) AS output_tokens,
          COALESCE(sr.cache_write_tokens, s.cache_creation_tokens, 0) AS cache_creation_tokens,
          COALESCE(sr.cache_read_tokens, s.cache_read_tokens, 0) AS cache_read_tokens,
          s.token_provenance,
          (
            SELECT COALESCE(NULLIF(model_call.response_model, ''), NULLIF(model_call.request_model, ''))
            FROM llm_calls model_call
            WHERE model_call.session_id = s.id
              AND COALESCE(NULLIF(model_call.response_model, ''), NULLIF(model_call.request_model, '')) IS NOT NULL
            GROUP BY COALESCE(NULLIF(model_call.response_model, ''), NULLIF(model_call.request_model, ''))
            ORDER BY COUNT(*) DESC,
                     COALESCE(NULLIF(model_call.response_model, ''), NULLIF(model_call.request_model, '')) ASC
            LIMIT 1
          ) AS primary_model,
          COALESCE(sr.total_cost, s.estimated_cost_usd, 0) AS estimated_cost_usd
        FROM sessions s
        LEFT JOIN agents a ON a.id = s.agent_id
        LEFT JOIN repos r ON r.id = s.repo_id
        LEFT JOIN workspaces w ON w.id = s.workspace_id
        LEFT JOIN session_rollups sr ON sr.session_id = s.id
        {where_sql}
        ORDER BY julianday(last_active_at) DESC,
          s.id ASC
        LIMIT ? OFFSET ?
        """,
        [*params, page_limit, page_offset],
    )
    return SessionPage(
        rows=[SessionRow(**row) for row in _cursor_dicts(cursor)],
        total=total,
        limit=page_limit,
        offset=page_offset,
    )


def _session_filters(
    *,
    agent: str | None,
    repo: str | None,
    model: str | None,
    status: str | None,
    date_from: str | None,
    date_to: str | None,
    min_cost: float | None,
    max_cost: float | None,
    min_failures: int | None,
    include_context_only: bool,
) -> tuple[list[str], list[Any]]:
    where: list[str] = [] if include_context_only else [_WORK_SESSION_PREDICATE]
    params: list[Any] = []
    if agent:
        where.append("COALESCE(a.name, sr.agent, '') = ?")
        params.append(agent)
    if repo:
        where.append("r.full_name = ?")
        params.append(repo)
    if model:
        where.append(
            """
            EXISTS (
              SELECT 1
              FROM llm_calls lc
              WHERE lc.session_id = s.id
                AND COALESCE(NULLIF(lc.response_model, ''), NULLIF(lc.request_model, '')) = ?
            )
            """
        )
        params.append(model)
    if status:
        where.append("s.status = ?")
        params.append(status)
    if date_from:
        where.append("s.started_at >= ?")
        params.append(date_from)
    if date_to:
        where.append("s.started_at <= ?")
        params.append(date_to)
    if min_cost is not None:
        where.append("COALESCE(sr.total_cost, s.estimated_cost_usd, 0) >= ?")
        params.append(min_cost)
    if max_cost is not None:
        where.append("COALESCE(sr.total_cost, s.estimated_cost_usd, 0) <= ?")
        params.append(max_cost)
    if min_failures is not None:
        where.append("COALESCE(sr.error_count, s.failure_count, 0) >= ?")
        params.append(min_failures)
    return where, params


def _cursor_dicts(cursor: sqlite3.Cursor) -> list[dict[str, Any]]:
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]


def _clamp_limit(limit: int) -> int:
    return max(1, min(limit, 500))


def select_session_scope(
    conn: sqlite3.Connection, *, q: str = "", agents: set[str] | None = None,
    model: str = "all", status: str = "all", date_from: str | None = None,
    date_to: str | None = None, ids_only: bool = False, session_id: str = "",
    project_id: str = "all",
) -> list[dict[str, Any]]:
    """Select the full canonical population before navigation pagination.

    This is a bounded-column SQL projection, never a list of rendered cards or
    their truncated top-N fields. Date selection means observed activity.
    """
    predicates = [_WORK_SESSION_PREDICATE]
    params: list[Any] = []
    project_clause, project_params = project_filter(project_id)
    if project_clause:
        predicates.append(project_clause)
        params.extend(project_params)
    if session_id:
        predicates.append("s.id = ?")
        params.append(session_id)
    if agents:
        predicates.append(f"COALESCE(a.name,sr.agent,'unknown') IN ({','.join('?' for _ in agents)})")
        params.extend(sorted(agents))
    if model != "all":
        predicates.append("EXISTS(SELECT 1 FROM llm_calls lc WHERE lc.session_id=s.id AND COALESCE(NULLIF(lc.response_model,''),lc.request_model)=?)")
        params.append(model)
    if status == "completed":
        predicates.append("s.status IN ('ok','completed','success')")
    elif status == "active":
        predicates.append("s.status NOT IN ('ok','completed','success')")
    elif status == "failing":
        predicates.append("COALESCE(sr.error_count,s.failure_count,0)>0")
    elif status == "recovered":
        predicates.append("s.recovered_failure_count>0")
    date_parts = []
    for operator, value in ((">=", date_from), ("<", date_to)):
        if value:
            date_parts.append(f"julianday(st.started_at){operator}julianday(?)")
            params.append(value)
    if date_parts:
        predicates.append(f"EXISTS(SELECT 1 FROM steps st INDEXED BY idx_steps_measurement_times WHERE st.session_id=s.id AND {' AND '.join(date_parts)})")
    if search := q.strip():
        from reflect.native_session_titles import read_native_session_titles

        candidates: dict[str, set[str]] = defaultdict(set)
        for sid, agent in conn.execute(f"""SELECT s.id, COALESCE(a.name,sr.agent,'unknown')
            FROM sessions s LEFT JOIN agents a ON a.id=s.agent_id
            LEFT JOIN session_rollups sr ON sr.session_id=s.id
            WHERE {' AND '.join(predicates)}""", params):
            candidates[agent].add(sid)
        title_matches = sorted(
            sid for titles in read_native_session_titles(candidates).values()
            for sid, title in titles.items() if search.casefold() in title.casefold()
        )
        terms = [
            "instr(lower(s.id||' '||COALESCE(s.title,'')||' '||COALESCE(a.name,'')||' '||s.status),?)>0",
        ]
        params.append(search.lower())
        if title_matches:
            terms.append("s.id IN (SELECT value FROM json_each(?))")
            params.append(_json_dumps(title_matches))
        terms.append(f"instr(lower(COALESCE({_FIRST_PROMPT},'')),?)>0")
        params.append(search.lower())
        predicates.append(f"({' OR '.join(terms)})")
    projection = "s.id" if ids_only else """s.id,s.id AS session_id,
        COALESCE(a.name,sr.agent,'unknown') AS agent,s.status,s.title,
        s.started_at,s.ended_at,s.token_provenance,
        COALESCE(sr.prompt_count,0) AS prompt_count,
        COALESCE(sr.tool_call_count,0) AS tool_calls,
        COALESCE(sr.error_count,s.failure_count,0) AS failure_count,
        COALESCE(sr.duration_ms,0) AS duration_ms,
        COALESCE(sr.input_tokens,s.input_tokens) AS input_tokens,
        COALESCE(sr.output_tokens,s.output_tokens) AS output_tokens,
        COALESCE(sr.cache_write_tokens,s.cache_creation_tokens) AS cache_creation_tokens,
        COALESCE(sr.cache_read_tokens,s.cache_read_tokens) AS cache_read_tokens,
        COALESCE(sr.input_tokens,s.input_tokens)+COALESCE(sr.output_tokens,s.output_tokens)
          +COALESCE(sr.cache_write_tokens,s.cache_creation_tokens)+COALESCE(sr.cache_read_tokens,s.cache_read_tokens) AS total_tokens,
        s.estimated_cost_usd AS total_cost_usd,
        (SELECT COALESCE(NULLIF(response_model,''),request_model) FROM llm_calls lc
            WHERE lc.session_id=s.id GROUP BY COALESCE(NULLIF(response_model,''),request_model)
            ORDER BY COUNT(*) DESC LIMIT 1) AS primary_model"""
    return _cursor_dicts(conn.execute(f"""SELECT {projection}
        FROM sessions s LEFT JOIN agents a ON a.id=s.agent_id
        LEFT JOIN session_rollups sr ON sr.session_id=s.id
        WHERE {' AND '.join(predicates)} ORDER BY s.started_at DESC,s.id""", params))


def aggregate_session_scope(conn: sqlite3.Connection, session_ids: set[str]) -> dict[str, Any]:
    clause = f"s.id IN ({','.join('?' for _ in session_ids)})" if session_ids else "0=1"
    return _cursor_dicts(conn.execute(f"""SELECT COUNT(*) AS session_count,
        COALESCE(SUM(sr.prompt_count),0) AS prompt_count,
        COALESCE(SUM(sr.tool_call_count),0) AS tool_call_count,
        COALESCE(SUM(COALESCE(sr.error_count,s.failure_count)),0) AS failure_count,
        COALESCE(SUM(s.input_tokens),0) AS input_tokens,
        COALESCE(SUM(s.output_tokens),0) AS output_tokens,
        COALESCE(SUM(s.estimated_cost_usd),0) AS estimated_cost_usd
        FROM sessions s LEFT JOIN session_rollups sr ON sr.session_id=s.id
        WHERE {clause}""", sorted(session_ids)))[0]
