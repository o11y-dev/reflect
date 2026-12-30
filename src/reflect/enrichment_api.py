from pathlib import Path
from typing import Literal

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from reflect.enrichment import Enrichment, ProjectPolicy


class Feedback(BaseModel):
    project_root: str
    id: str
    revision: str
    action: Literal["useful", "dismiss"]


class Review(BaseModel):
    project_root: str
    stage: Literal["unaided", "assisted", "compare"] | None = None
    answers: list[str] | None = None


class Selection(BaseModel):
    pilot: bool = False
    family: Literal["change_review", "pcr_review"] | None = None
    preview_id: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")
    model_config = ConfigDict(extra="forbid")
    project_root: str
    period: Literal["day", "week", "month", "all"] = "week"
    session: str | None = None


def install_enrichment(app, runner):
    store = Enrichment(runner.db_path)

    @app.put("/api/enrichment/project")
    def configure(body: ProjectPolicy):
        try:
            return store.configure(body)
        except (ValueError, OSError) as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/enrichment/{kind}")
    def read(
        kind: Literal["delivery", "intent", "inferred"],
        project_root: str = "",
        session: str | None = None,
        period: Literal["day", "week", "month", "all"] | None = None,
        offset: int = 0,
        limit: int = 100,
        identity: str | None = None,
    ):
        root = str(Path(project_root).expanduser().resolve())
        limit = max(1, min(limit, 200))
        data = store.read(root, kind, session, limit)
        if kind == "inferred":
            data.update(store.decisions(root, data))
        if kind == "delivery":
            for key in ["changes", "commits"]:
                rows = data.get(key, [])
                if period and period != "all":
                    from datetime import UTC, datetime, timedelta

                    from reflect.telemetry_facts import event_time

                    start = datetime.now(UTC) - timedelta(
                        days={"day": 1, "week": 7, "month": 30}[period]
                    )
                    rows = [r for r in rows if event_time(r.get("updated") or r["stamp"]) >= start]
                data[key + "_total"] = len(rows)
                data[key] = (
                    [r for r in rows if identity in (str(r.get("number")), r.get("sha"))]
                    if identity
                    else rows[max(0, offset) : max(0, offset) + limit]
                )
        return data

    @app.post("/api/enrichment/feedback")
    def feedback(body: Feedback):
        try:
            store.feedback(
                str(Path(body.project_root).expanduser().resolve()),
                body.id,
                body.revision,
                body.action,
            )
            return {"saved": True}
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/enrichment/review")
    def review(body: Review):
        from reflect.decision_pilot import Pilot

        try:
            return Pilot(store, str(Path(body.project_root).expanduser().resolve())).review(
                body.stage, body.answers
            )
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/enrichment/{action}")
    def run(action: Literal["analyze", "sync", "preview"], body: Selection, request: Request):
        root = str(Path(body.project_root).expanduser().resolve())
        if body.family and not (body.pilot and action == "preview"):
            raise HTTPException(422, "Choose a family on pilot preview only")
        if body.pilot and action == "preview":
            from reflect.decision_pilot import Pilot

            try:
                return Pilot(store, root).preview(body.period, family=body.family)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
        if (
            body.pilot
            and (action != "analyze" or not body.preview_id)
            or body.preview_id
            and not body.pilot
        ):
            raise HTTPException(422, "Preview the pilot first")
        if action == "preview":
            from reflect.application import ReflectApplication
            from reflect.intent_analysis import units, unsealed, windows

            try:
                policy, _ = store.policy(root)
            except ValueError:
                policy = ProjectPolicy(project_root=root)
            with ReflectApplication(runner.db_path).read() as service:
                items = units(service.conn, root, body.period, body.session)
                if store.read(root, "decision_pilot").get("roots"):
                    items = iter(unsealed(store, root, service.conn, list(items)))
                item = next(items, None)
                if not item:
                    return {"reason": "No closed current task in scope"}
                return {
                    "session": item["session"],
                    "unit": item["unit"],
                    "sample": next(windows(service.conn, item, policy.native), []),
                }
        args = {"project_root": root, "period": body.period}
        if action == "analyze":
            args["session"] = body.session
            if body.pilot:
                args["preview_id"] = body.preview_id
        job = runner.jobs.submit(
            "intent_analysis" if action == "analyze" else "delivery_sync",
            args,
            idempotency_key=request.headers.get("idempotency-key"),
        )
        return JSONResponse(job.response(), status_code=202)
