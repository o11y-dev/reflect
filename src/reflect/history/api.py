"""Authenticated History routes bypass analytical snapshot readiness."""
from __future__ import annotations

from pathlib import Path
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from reflect.history.models import HistoryFilters, PolicyChanged, StaleRevision


class HistoryConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workspace: str
    include_content: bool = False
    include_tools: bool = False
    retention_days: int = Field(default=90, ge=1, le=3650)
    expected_epoch: str | None = None


class HistorySync(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workspace: str = ""


def install_history(app, runner, *, project_root: Path | None = None):
    service = runner.history
    default_scope = str((project_root or Path.cwd()).resolve())

    def scope(workspace):
        return workspace or default_scope

    @app.exception_handler(StaleRevision)
    async def stale_revision(request, exc):
        from fastapi.responses import JSONResponse
        return JSONResponse({"error": str(exc), "reason": "stale_transcript_revision"}, status_code=409)

    @app.exception_handler(PolicyChanged)
    async def changed_policy(request, exc):
        from fastapi.responses import JSONResponse
        return JSONResponse({'error': str(exc), 'reason': 'history_policy_changed'}, status_code=409)

    @app.middleware("http")
    async def private_reads(request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/history/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/history/status")
    def status(workspace: str = ""):
        return service.status(scope(workspace))

    @app.post("/api/history/configure")
    def configure(body: HistoryConfiguration):
        return service.configure(**body.model_dump())

    @app.post("/api/history/sync", status_code=202)
    def sync(body: HistorySync):
        # Indexing remains local and consent-scoped; this queue cannot start a task.
        return service.request_sync()

    @app.get("/api/history/sessions")
    def sessions(workspace: str = "", agent: str | None = None, since: str | None = None,
                 until: str | None = None, parent_id: str | None = None, limit: int = 100, offset: int = 0):
        return service.store.sessions(scope(workspace), limit=limit, offset=offset,
                                      filters=HistoryFilters(agent=agent, since=since, until=until, parent_id=parent_id))

    @app.get("/api/history/search")
    def search(query: str, workspace: str = "", agent: str | None = None, since: str | None = None,
               until: str | None = None, role: str | None = None, tool: str | None = None,
               parent_id: str | None = None, session_id: str | None = None,
               mode: Literal["lexical", "phrase", "substring"] = "lexical",
               match_mode: Literal["all_terms", "any_terms"] = "all_terms", limit: int = 10,
               offset: int = 0, max_bytes: int = 64 * 1024):
        return service.store.search(scope(workspace), query, mode=mode, match_mode=match_mode, limit=limit, offset=offset, max_bytes=max_bytes,
                                    filters=HistoryFilters(agent, since, until, role, tool, parent_id, session_id))

    @app.get("/api/history/messages")
    def messages(session_id: str, workspace: str = "", revision: str | None = None,
                 offset: int = 0, limit: int = 100, around: int | None = None,
                 before: int = 8, after: int = 8, max_bytes: int = 128 * 1024):
        try:
            return service.store.messages(scope(workspace), session_id, revision=revision, offset=offset,
                                          limit=limit, around=around, before=before, after=after, max_bytes=max_bytes,
                                          canonical_session_id=service.canonical_session(scope(workspace), session_id))
        except KeyError as exc:
            raise HTTPException(404, "History session not found in selected workspace") from exc

    @app.get('/api/history/link')
    def link(session_id: str, workspace: str = ''):
        # Reconcile independent analytics without rereading the visible conversation.
        return {'canonical_session_id': service.canonical_session(scope(workspace), session_id)}

    @app.get("/api/history/earlier")
    def earlier(session_id: str, workspace: str = "", revision: str | None = None, ordinal: int | None = None):
        from reflect.history.earlier import earlier_work

        try:
            root = str(Path(scope(workspace)).expanduser().resolve())
            with service.store.read_snapshot(root) as db:
                return earlier_work(db, root, session_id, revision=revision, ordinal=ordinal)
        except KeyError as exc:
            raise HTTPException(404, "History session not found in selected workspace") from exc

    @app.get("/api/history/context")
    def context(query: str, workspace: str = "", max_bytes: int = 64 * 1024):
        return service.context(scope(workspace), query, max_bytes=max_bytes)
