"""Typed mission labels and full-scope category counts from prepared evidence."""
from __future__ import annotations

import sqlite3

from reflect.missions import MISSION_LABELS, SessionMission
from reflect.schema.base import ReflectModel
from reflect.store.sqlite import SnapshotNotReadyError
from reflect.utils import _json_dumps


class MissionCount(ReflectModel):
    category: str
    label: str
    sessions: int
    share_pct: float


class AgentMissions(ReflectModel):
    agent: str
    sessions: int
    categories: list[MissionCount]


class MissionsViewModel(ReflectModel):
    agents: list[AgentMissions]


def _require_projection(conn: sqlite3.Connection) -> None:
    if not conn.execute("SELECT 1 FROM schema_migrations WHERE version=68").fetchone():
        raise SnapshotNotReadyError('Mission categories need snapshot preparation. Run reflect refresh.')


def session_missions(conn: sqlite3.Connection, session_ids: set[str]) -> dict[str, SessionMission]:
    if not session_ids:
        return {}
    _require_projection(conn)
    rows = conn.execute("""SELECT s.id, sm.mission_json FROM sessions s
        LEFT JOIN session_missions sm ON sm.session_id=s.id
        WHERE s.id IN (SELECT value FROM json_each(?))""", (_json_dumps(sorted(session_ids)),))
    return {sid: SessionMission.model_validate_json(mission) if mission else SessionMission() for sid, mission in rows}


def build_missions(conn: sqlite3.Connection, *, session_ids: set[str] | None = None) -> MissionsViewModel:
    _require_projection(conn)
    scope = '' if session_ids is None else 'WHERE s.id IN (SELECT value FROM json_each(?))'
    rows = conn.execute(f"""SELECT COALESCE(NULLIF(a.name,''),'unknown'),
        COALESCE(json_extract(sm.mission_json,'$.category'),'unknown'), COUNT(*)
        FROM sessions s LEFT JOIN agents a ON a.id=s.agent_id
        LEFT JOIN session_missions sm ON sm.session_id=s.id {scope}
        GROUP BY 1,2 ORDER BY 1""", () if session_ids is None else (_json_dumps(sorted(session_ids)),))
    counts: dict[str, dict[str, int]] = {}
    for agent, category, count in rows:
        counts.setdefault(agent, {})[category] = count
    agents = []
    for agent, categories in counts.items():
        total = sum(categories.values())
        ranked = sorted(MISSION_LABELS, key=lambda key: -categories.get(key, 0))
        agents.append(AgentMissions(agent=agent, sessions=total, categories=[
            MissionCount(category=key, label=MISSION_LABELS[key], sessions=categories.get(key, 0),
                         share_pct=round(100 * categories.get(key, 0) / total, 1))
            for key in ranked
        ]))
    return MissionsViewModel(agents=agents)
