from pathlib import Path
from typing import Literal

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from reflect.enrichment import Enrichment, ProjectPolicy


class Selection(BaseModel):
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
        if kind == "inferred" and data.get("updated"):
            from reflect.store.snapshots import PublishedSnapshotStore

            current = PublishedSnapshotStore(store.db_path).current()
            data["stale"] = not current or current.generation != data.get("source_generation")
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

    @app.post("/api/enrichment/{action}")
    def run(action: Literal["analyze", "sync", "preview"], body: Selection, request: Request):
        root = str(Path(body.project_root).expanduser().resolve())
        if action == "preview":
            from reflect.application import ReflectApplication
            from reflect.intent_analysis import units, windows

            try:
                policy, _ = store.policy(root)
            except ValueError:
                policy = ProjectPolicy(project_root=root)
            with ReflectApplication(runner.db_path).read() as service:
                item = next(units(service.conn, root, body.period, body.session), None)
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
        job = runner.jobs.submit(
            "intent_analysis" if action == "analyze" else "delivery_sync",
            args,
            idempotency_key=request.headers.get("idempotency-key"),
        )
        return JSONResponse(job.response(), status_code=202)
