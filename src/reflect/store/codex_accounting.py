"""Project retained Codex observations into the canonical billable call columns."""
import sqlite3
from collections import defaultdict
from datetime import datetime

from reflect.codex_usage import CodexUsageRecord, select_codex_usage
from reflect.store.pending_refresh import PendingRefreshState
from reflect.usage_facts import token_count
from reflect.utils import _json_dumps, _json_loads

_BUCKETS = (
    "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens", "gen_ai.usage.cache_creation.input_tokens",
    "gen_ai.usage.cache_read.input_tokens", "gen_ai.usage.reasoning_output_tokens",
)
_EXCLUSION = "reflect.usage.exclusion"
_SUPPLEMENT = "reflect.usage.corroborated_fields"


def _completion(value, attrs):
    if attrs.get("reflect.time.provenance") in {"unavailable", "synthetic", "inferred"}:
        return None
    try:
        value = datetime.fromisoformat(value)
        return value.timestamp() if value.tzinfo and value.year >= 2000 else None
    except (TypeError, ValueError):
        return None


def reconcile_codex_usage(conn: sqlite3.Connection, session_id: str) -> None:
    origins = conn.execute(
        """SELECT DISTINCT st.origin_kind FROM llm_calls lc JOIN steps st ON st.id=lc.step_id
           WHERE lc.session_id=?""", (session_id,),
    ).fetchall()
    origin_kinds = {row[0] for row in origins}
    mixed = "native_otlp_log" in origin_kinds or ("native_session" in origin_kinds and len(origin_kinds) > 1)
    if not mixed and not conn.execute(
        """SELECT 1 FROM llm_calls WHERE session_id=? AND (
           json_extract(raw_attrs_json,'$."reflect.usage.exclusion"') IS NOT NULL OR
           json_extract(raw_attrs_json,'$."reflect.usage.corroborated_fields"') IS NOT NULL) LIMIT 1""",
        (session_id,),
    ).fetchone():
        return

    sources = defaultdict(list)
    previous = {}
    for call_id, origin, end, raw, old_reason, old_fields in conn.execute(
        """SELECT lc.id,st.origin_kind,st.ended_at,st.raw_attrs_json,
             json_extract(lc.raw_attrs_json,'$."reflect.usage.exclusion"'),
             json_extract(lc.raw_attrs_json,'$."reflect.usage.corroborated_fields"')
           FROM llm_calls lc JOIN steps st ON st.id=lc.step_id WHERE lc.session_id=?
           AND (lc.input_tokens+lc.output_tokens+lc.cache_creation_input_tokens+lc.cache_read_input_tokens+
                lc.reasoning_output_tokens>0 OR st.summary='gen_ai.client.hook.Usage'
                OR json_extract(lc.raw_attrs_json,'$."reflect.usage.exclusion"') IS NOT NULL)""", (session_id,),
    ):
        attrs = _json_loads(raw)
        if not any(attrs.get(key) is not None for key in _BUCKETS):
            continue
        sources[origin].append(CodexUsageRecord(call_id, attrs, _completion(end, attrs)))
        previous[call_id] = (old_reason, _json_loads(old_fields) if old_fields else {})

    changed = False
    for record, reason, fields in select_codex_usage(sources):
        if previous[record.key] == (reason, fields):
            continue
        changed = True
        projected = {**record.attrs, **fields}
        if reason:
            projected = {k: v for k, v in projected.items()
                         if not k.startswith("gen_ai.usage.") and k not in ("hook.cache_read_tokens", "hook.cache_write_tokens")}
            projected[_EXCLUSION] = reason
        if fields:
            projected[_SUPPLEMENT] = fields
        conn.execute(
            """UPDATE llm_calls SET input_tokens=?,output_tokens=?,cache_creation_input_tokens=?,
               cache_read_input_tokens=?,reasoning_output_tokens=?,raw_attrs_json=?,estimated_cost_usd=0 WHERE id=?""",
            (*(token_count(projected.get(key)) for key in _BUCKETS), _json_dumps(projected), record.key),
        )
    if changed:
        PendingRefreshState(conn).mark({session_id}, phases=("cost", "rollup", "graph", "improvements"))
