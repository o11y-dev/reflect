"""Bounded controlled-evaluation resources; no arbitrary command endpoint."""

from pathlib import Path
from typing import Literal

from fastapi import Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from reflect.evaluation.models import EvaluationRateCard
from reflect.evaluation.pilot import PilotCycle
from reflect.evaluation.preflight import PreflightPurpose
from reflect.evaluation.service import EvaluationService


class PlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    demo: bool = False
    scenarios: list[str] = Field(
        default_factory=lambda: ["retry-recovery"], min_length=1, max_length=64
    )
    model: str | None = None
    repeats: int = Field(default=1, ge=1, le=20)
    seed: int = 20261212
    timeout_seconds: float = Field(default=180, gt=0, le=1800)
    rate_card: EvaluationRateCard | None = None
    comparison_purpose: PreflightPurpose | None = None
    authentication: Literal['current', 'openai_api_key'] | None = None


class PilotRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    root: str
    source_root: str
    model: str
    timeout_seconds: float = Field(default=180, gt=0, le=1800)
    max_invocations: int = Field(default=10, ge=10, le=64)
    authentication: Literal['current', 'openai_api_key'] = 'current'


class TreatmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version_id: str


class PreflightRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1,max_length=16_000)
    path: str = Field(min_length=1,max_length=4096)
    skill_version_id: str | None = Field(default=None,max_length=256)
    purpose: PreflightPurpose = "intervention"


def install_evaluation_resources(app, runner):
    service = EvaluationService(runner.db_path)

    @app.post("/api/evaluations/preflight")
    def preflight(body: PreflightRequest):
        return service.preflight(body.question,path=Path(body.path),
            skill_version_id=body.skill_version_id,purpose=body.purpose)

    @app.post("/api/evaluations")
    def create(body: PlanRequest):
        return service.create_plan(**body.model_dump())

    @app.get("/api/evaluations")
    def evaluations(
        skill_id: str | None = None,
        candidate_id: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ):
        return service.list(
            skill_id=skill_id, candidate_id=candidate_id, limit=limit, offset=offset
        )

    @app.get("/api/evaluations/{identity}")
    def evaluation(identity: str):
        return service.show(identity)

    @app.get("/api/evaluations/{identity}/report")
    def report(identity: str, format: str = "html"):
        from reflect.evaluation.report import build_report, render_report

        if format not in {"html", "markdown", "json"}:
            raise ValueError("Choose html, markdown or json")
        return Response(
            render_report(build_report(service.store(identity)), format),
            media_type={
                "html": "text/html",
                "json": "application/json",
                "markdown": "text/markdown",
            }[format],
        )

    @app.post("/api/evaluations/{identity}/run")
    def run(identity: str, request: Request):
        store = service.store(identity)
        job = runner.jobs.submit(
            "engineering_evaluation",
            {"evaluation_id": identity},
            idempotency_key=request.headers.get("idempotency-key"),
            allow_retry=not store.read_attempts(),
        )
        return JSONResponse(job.response(), status_code=202)

    def pilot(identity):
        cycle = PilotCycle(service.index.pilot(identity))
        if cycle.db_path.resolve() != runner.db_path:
            raise ValueError("The pilot belongs to a different database")
        return cycle

    @app.post("/api/evaluation-pilots")
    def create_pilot(body: PilotRequest):
        values = body.model_dump()
        root, source = Path(values.pop("root")), Path(values.pop("source_root"))
        cycle = PilotCycle.create(root, source_root=source, db_path=runner.db_path, **values)
        service.index.register_pilot(cycle.manifest["id"], cycle.root)
        return cycle.status()

    @app.get("/api/evaluation-pilots")
    def pilots(limit: int = 20, offset: int = 0):
        return {
            "pilots": [
                pilot(identity).status()
                for identity in service.index.pilots(limit=limit, offset=offset)
            ]
        }

    @app.get("/api/evaluation-pilots/{identity}")
    def pilot_status(identity: str):
        return pilot(identity).status()

    @app.post("/api/evaluation-pilots/{identity}/collect")
    def collect(identity: str, request: Request):
        pilot(identity)
        job = runner.jobs.submit(
            "pilot_collect",
            {"pilot_id": identity},
            idempotency_key=request.headers.get("idempotency-key"),
        )
        return JSONResponse(job.response(), status_code=202)

    @app.post("/api/evaluation-pilots/{identity}/plan")
    def comparison(identity: str, body: TreatmentRequest):
        evaluation_id = pilot(identity).prepare_comparison(body.version_id)
        return service.show(evaluation_id)
