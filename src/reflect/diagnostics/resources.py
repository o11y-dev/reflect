"""Explicit preparation, execution and read-only inspection of bounded AI diagnoses."""
from pathlib import Path

from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from reflect.diagnostics.models import DiagnosticConfig
from reflect.diagnostics.service import DiagnosticService


class DiagnosticRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=False)
    project_root: str = Field(min_length=1, max_length=4096)
    question: str = Field(min_length=1, max_length=2000)
    config: DiagnosticConfig


def install_diagnostic_resources(app, runner):
    service = DiagnosticService(runner.db_path)

    @app.post('/api/diagnostics')
    def prepare(body: DiagnosticRequest):
        return service.prepare(project_root=Path(body.project_root), question=body.question, config=body.config)

    @app.get('/api/diagnostics')
    def diagnoses(limit: int = 20):
        return service.list(limit=limit)

    @app.get('/api/diagnostics/{identity}')
    def show(identity: str):
        return service.show(identity)

    @app.post('/api/diagnostics/{identity}/run')
    def run(identity: str, request: Request):
        service.can_run(identity)
        job = runner.jobs.submit('ai_diagnosis', {'diagnostic_id': identity},
                                 idempotency_key=request.headers.get('idempotency-key'))
        return JSONResponse(job.response(), status_code=202)
