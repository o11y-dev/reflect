"""Registry/review boundary shared by controlled-evaluation product consumers."""

from __future__ import annotations

from pathlib import Path

from reflect.application import ReflectApplication
from reflect.backend_runtime import action_store_path
from reflect.evaluation.models import EvaluationTreatment
from reflect.store.evaluations import EvaluationIndex


class EvaluationService:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path).expanduser().resolve()
        self.application = ReflectApplication(self.db_path)
        self.index = EvaluationIndex(action_store_path(self.db_path))

    def freeze_treatment(self, version_id: str, project_root: Path) -> EvaluationTreatment:
        with self.application.read() as service:
            row = service.conn.execute(
                "SELECT skill_id FROM skill_versions WHERE id=?", (version_id,)
            ).fetchone()
            if row is None:
                raise ValueError("The exact skill version was not found")
            detail = service.skills.show(row[0])
            version = next((item for item in detail.versions if item.id == version_id), None)
            if version is None or not version.workflow_candidate_id:
                raise ValueError("Select a version linked to a reviewed workflow")
            candidate = service.workflows.show(version.workflow_candidate_id)
            if candidate.status.value not in {"approved", "active"}:
                raise ValueError("The exact workflow must be approved before evaluation")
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
