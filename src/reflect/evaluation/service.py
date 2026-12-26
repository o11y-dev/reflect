"""Registry/review boundary shared by controlled-evaluation product consumers."""

from __future__ import annotations

from pathlib import Path
from time import monotonic

from reflect.application import ReflectApplication
from reflect.backend_runtime import action_store_path
from reflect.evaluation.models import EvaluationTreatment
from reflect.evaluation.preflight import PreflightPurpose
from reflect.store.evaluations import EvaluationIndex


class EvaluationService:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path).expanduser().resolve()
        self.application = ReflectApplication(self.db_path)
        self.index = EvaluationIndex(action_store_path(self.db_path))

    def preflight(self, question: str, *, path: Path, skill_version_id: str | None = None,
                  purpose: PreflightPurpose = "intervention") -> dict:
        from reflect.evaluation.preflight import ContextPreflight

        started = monotonic()
        with self.application.read() as service:
            report = ContextPreflight(service.conn).inspect(
                question,path=path,skill_version_id=skill_version_id,purpose=purpose,
            )
            _, current = self.application.publication_revision(service.conn)
            if not current:
                report = report.model_copy(update={
                    "status": "unavailable", "reason": "source_publication_not_current",
                    "memories": [], "skills": [],
                })
            report.elapsed_seconds = monotonic() - started
            return report.model_dump(mode="json")

    def freeze_treatment(self, version_id: str, project_root: Path) -> EvaluationTreatment:
        with self.application.read() as service:
            version, candidate = service.skills.reviewed_version(version_id)
            detail = service.skills.show(version.skill_id)
            review = service.conn.execute(
                "SELECT reviewer,reviewed_at FROM user_state.workflow_candidates WHERE id=?",
                (candidate.id,),
            ).fetchone()
            if review is None:
                raise ValueError("The approved review metadata is unavailable")
            receipts = self.index.candidate_receipts(candidate.id)
            return EvaluationTreatment(
                skill_id=detail.skill.id,
                version_id=version.id,
                candidate_id=candidate.id,
                revision_hash=candidate.revision_hash,
                content_hash=version.content_hash,
                instructions=version.content_markdown,
                project_root=str(project_root.expanduser().resolve()),
                provenance={
                    "skill_slug": detail.skill.slug,
                    "workflow": version.workflow,
                    "candidate": candidate.provenance,
                    "source_kind": version.source_kind,
                    "source_agent": version.source_agent,
                    "discovery_receipts": [item.model_dump() for item in receipts],
                },
                review={
                    "status": candidate.status.value,
                    "actor": review[0],
                    "reviewed_at": review[1],
                    "checks": candidate.checks,
                },
                discovery_receipt_id=receipts[-1].id if receipts else None,
            )

    def validate_treatment(self, treatment: EvaluationTreatment) -> None:
        current = self.freeze_treatment(treatment.version_id, Path(treatment.project_root))
        # Provenance remains the frozen snapshot; live metadata enrichment cannot rewrite it.
        if any(
            getattr(current, key) != getattr(treatment, key)
            for key in (
                "skill_id",
                "version_id",
                "candidate_id",
                "revision_hash",
                "content_hash",
                "instructions",
            )
        ):
            raise ValueError("The reviewed treatment changed; create and review a new plan")

    def validate_execution_treatment(self, treatment):
        self.validate_treatment(treatment)
        with self.application.read() as service:
            applied = service.conn.execute(
                "SELECT i.target_path,i.applied_hash FROM user_state.interventions i "
                "JOIN user_state.workflow_versions v ON v.id=i.workflow_version_id "
                "WHERE v.candidate_id=? AND i.status='active' ORDER BY i.created_at DESC LIMIT 1",
                (treatment.candidate_id,),
            ).fetchone()
        target = (
            Path(treatment.project_root)
            / ".agents/skills"
            / treatment.provenance["skill_slug"]
            / "SKILL.md"
        )
        if (
            not applied
            or Path(applied[0]).resolve() != target.resolve()
            or applied[1] != treatment.content_hash
        ):
            raise ValueError(
                "Apply this exact reviewed skill to the pilot project before execution"
            )
        return target

    def create_plan(
        self,
        *,
        demo=False,
        scenarios=None,
        model=None,
        repeats=1,
        seed=20261212,
        timeout_seconds=180,
        rate_card=None,
        comparison_purpose=None,
        authentication=None,
    ) -> dict:
        from uuid import uuid4

        from reflect.evaluation.agents import CodexAgent, ReferenceAgent
        from reflect.evaluation.runner import EvaluationRunner
        from reflect.evaluation.scenarios import ScenarioCatalog
        from reflect.evaluation.store import EvaluationStore

        identity = "evaluation_" + uuid4().hex
        root = self.db_path.with_name(self.db_path.name + ".evaluations") / identity
        if demo and authentication not in (None, 'current'):
            raise ValueError('The reference demonstration does not use API-key authentication')
        adapter = ReferenceAgent() if demo else CodexAgent(model or "", authentication=authentication)
        plan = EvaluationRunner(ScenarioCatalog()).plan(
            scenarios or ["retry-recovery"],
            adapter,
            repeats=repeats,
            seed=seed,
            timeout_seconds=timeout_seconds,
            rate_card=rate_card,
            comparison_purpose=comparison_purpose,
        )
        EvaluationStore.create(root, plan)
        self.index.register(evaluation_id=identity, root=root, plan_hash=plan.plan_hash)
        return self.show(identity)

    def store(self, identity):
        from reflect.evaluation.store import EvaluationStore

        record = self.index.get(identity)
        store = EvaluationStore(Path(record["root"]))
        if store.read_plan().plan_hash != record["plan_hash"]:
            raise ValueError("The registered evaluation plan changed")
        return store

    def show(self, identity) -> dict:
        from reflect.evaluation.report import _public_label, build_report
        from reflect.jobs import JobRegistry

        store = self.store(identity)
        plan, attempts = store.read_plan(), store.read_attempts()
        state = (
            (
                "completed"
                if len(attempts) == len(plan.assignment_order)
                and all(item.status != "started" for item in attempts)
                else "partial"
            )
            if attempts
            else "planned"
        )
        job = JobRegistry(self.index.path).latest(
            "engineering_evaluation", {"evaluation_id": identity}
        )
        if job and job.state.value in {"queued", "running", "failed", "interrupted"}:
            state = job.state.value
        return {
            "execution": {
                "job_id": job.job_id,
                "state": job.state.value,
                "error": _public_label(job.error),
            }
            if job
            else None,
            "id": identity,
            "state": state,
            "report": build_report(store).model_dump(mode="json"),
            "trials": [
                {
                    "id": item.id,
                    "scenario_id": item.scenario_id,
                    "variant": item.variant,
                    "status": item.status,
                    "accepted": item.accepted,
                    "delivery": item.delivery,
                    "completion_recorded": item.completion_recorded,
                    "session_id": item.native_thread_id,
                    "task_run_ids": item.task_run_ids,
                }
                for item in attempts
            ],
        }

    def list(self, *, skill_id=None, candidate_id=None, limit=20, offset=0):
        return {
            "evaluations": [
                self.show(row["id"])
                for row in self.index.list(
                    skill_id=skill_id, candidate_id=candidate_id, limit=limit, offset=offset
                )
            ]
        }

    def run(self, identity, *, progress=None):
        from reflect.evaluation.agents import CycleCodexAgent, ExternalAgent, ReferenceAgent
        from reflect.evaluation.pilot import CycleBudget
        from reflect.evaluation.report import build_report, render_report
        from reflect.evaluation.runner import EvaluationRunner
        from reflect.evaluation.scenarios import ScenarioCatalog

        store = self.store(identity)
        plan = store.read_plan()
        if plan.agent.kind == "reference":
            adapter = ReferenceAgent()
        elif plan.method == "skill_mcp":
            adapter = CycleCodexAgent(
                plan.agent.requested_model,
                db_path=self.db_path,
                evaluation_id=identity,
                reasoning_effort=plan.agent.configuration["reasoning_effort"],
            )
        else:
            adapter = ExternalAgent(
                plan.agent.command,
                model=plan.agent.requested_model,
                output_format=plan.agent.output_format,
            )
        adapter.spec = plan.agent.model_copy(deep=True)
        cycle_root = plan.agent.configuration.get("cycle_root")

        def before(assignment, prompt, directory, workspace):
            if plan.treatment:
                self.validate_execution_treatment(plan.treatment)
            if cycle_root:
                CycleBudget(Path(cycle_root) / "budget.sqlite3").reserve(
                    f"{plan.plan_hash}:{assignment.id}", "trial"
                )
            if progress:
                progress(f"Running {assignment.scenario_id} / {assignment.variant}")

        catalog_root = self.index.get(identity)["catalog_root"]
        catalog = ScenarioCatalog(Path(catalog_root) if catalog_root else None)
        try:
            EvaluationRunner(catalog, before_invocation=before).run_saved(store, adapter)
        finally:
            # Baseline resets temporarily hide the applied package. Restore its reviewed
            # deployment in the owned throwaway project, without changing trial evidence.
            try:
                if plan.repository and plan.treatment and store.read_attempts():
                    from reflect.evaluation.workspace import RepositoryWorkspace

                    target = self.validate_execution_treatment(plan.treatment)
                    RepositoryWorkspace(plan.repository).prepare(catalog.get(plan.scenarios[-1].id))
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(plan.treatment.instructions, encoding="utf-8")
            finally:
                report = build_report(store)
                for fmt, suffix in [("json", "json"), ("markdown", "md"), ("html", "html")]:
                    (store.root / f"report.{suffix}").write_text(
                        render_report(report, fmt), encoding="utf-8"
                    )
        if cycle_root:
            from reflect.evaluation.pilot import PilotCycle

            PilotCycle(Path(cycle_root)).set_state("completed")
        return self.show(identity)

    def context_treatment(self, root, assignment_id, *, path, runtime_session_id, runtime_agent):
        from reflect.evaluation.store import EvaluationStore

        store = EvaluationStore(Path(root))
        plan = store.read_plan()
        identity = plan.agent.configuration.get("evaluation_id")
        registered = self.store(identity)
        if registered.root.resolve() != store.root.resolve() or plan.method != "skill_mcp":
            raise ValueError("The evaluation context is not registered")
        attempt = next((item for item in store.read_attempts() if item.id == assignment_id), None)
        if (
            attempt is None
            or attempt.variant != "guided"
            or attempt.status != "started"
            or runtime_agent != "codex"
            or not runtime_session_id
            or Path(path).resolve() != Path(plan.treatment.project_root).resolve()
        ):
            raise ValueError("The context request does not match a running guided assignment")
        self.validate_treatment(plan.treatment)
        return plan.treatment
