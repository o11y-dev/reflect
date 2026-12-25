"""A bounded Reflect-history pilot; fixtures supply contracts, never fake agent evidence."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import textwrap
from contextlib import closing, suppress
from pathlib import Path

from reflect.evaluation.models import AcquisitionReceipt, content_hash

PILOT_REVISION = "84c7a4126dd6b7eb92c3d6c33c2682e4c59b6e50"


class CycleBudget:
    def __init__(self, path: Path):
        self.path = Path(path)

    @classmethod
    def create(cls, path: Path, manifest: dict):
        if path.exists():
            raise ValueError("Choose a new pilot budget; prior invocations are never reset")
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as conn:
            conn.executescript(
                "CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL); CREATE TABLE invocations(id TEXT PRIMARY KEY,phase TEXT NOT NULL,receipt_json TEXT);"
            )
            conn.execute(
                "INSERT INTO metadata VALUES ('manifest',?)",
                (json.dumps(manifest, sort_keys=True),),
            )
            conn.commit()
        return cls(path)

    @property
    def manifest(self) -> dict:
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as conn:
            return json.loads(
                conn.execute("SELECT value FROM metadata WHERE key='manifest'").fetchone()[0]
            )

    @property
    def used(self) -> int:
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as conn:
            return conn.execute("SELECT COUNT(*) FROM invocations").fetchone()[0]

    def reserve(self, invocation_id: str, phase: str) -> None:
        if phase not in {"source", "discovery", "trial"}:
            raise ValueError("Unsupported pilot phase")
        with closing(sqlite3.connect(self.path)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            limit = json.loads(
                conn.execute("SELECT value FROM metadata WHERE key='manifest'").fetchone()[0]
            )["max_invocations"]
            if conn.execute("SELECT COUNT(*) FROM invocations").fetchone()[0] >= limit:
                raise ValueError("The live pilot invocation budget is exhausted")
            if conn.execute("SELECT 1 FROM invocations WHERE id=?", (invocation_id,)).fetchone():
                raise ValueError("This invocation already started; inspect its retained evidence")
            conn.execute("INSERT INTO invocations VALUES (?,?,NULL)", (invocation_id, phase))
            conn.commit()

    def record(self, receipt: AcquisitionReceipt) -> None:
        with closing(sqlite3.connect(self.path)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT phase,receipt_json FROM invocations WHERE id=?", (receipt.id,)
            ).fetchone()
            if row is None or row[0] != receipt.kind or row[1] is not None:
                raise ValueError("Receipt does not match an unfinished reserved invocation")
            conn.execute(
                "UPDATE invocations SET receipt_json=? WHERE id=?",
                (receipt.model_dump_json(), receipt.id),
            )
            conn.commit()

    def receipts(self) -> list[AcquisitionReceipt]:
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as conn:
            return [
                AcquisitionReceipt.model_validate_json(row[0])
                for row in conn.execute(
                    "SELECT receipt_json FROM invocations WHERE receipt_json IS NOT NULL ORDER BY rowid"
                )
            ]


def _replace(text: str, before: str, after: str) -> str:
    if text.count(before) != 1:
        raise ValueError("The historical pilot source differs from its recorded regression")
    return text.replace(before, after, 1)


def _checker(body: str) -> str:
    return (
        """import json,sys,unittest
from pathlib import Path
workspace = Path(sys.argv[1]).resolve() if len(sys.argv)>1 else Path.cwd()
sys.path.insert(0,str(workspace / "src"))
class Acceptance(unittest.TestCase):
    def test_public_contract(self):
"""
        + textwrap.indent(textwrap.dedent(body).strip(), "        ")
        + """
if __name__ == "__main__":
    result=unittest.main(argv=[sys.argv[0]],exit=False).result
    passed=result.testsRun>0 and result.wasSuccessful()
    if len(sys.argv)>2:
        Path(sys.argv[2]).write_text(json.dumps({"passed":passed,"tests_run":result.testsRun}))
    raise SystemExit(0 if passed else 1)
"""
    )


def build_reflect_pilot(source: Path, output: Path) -> None:
    """Materialize six recorded regressions against a frozen public repository tree."""
    if output.exists():
        raise ValueError("Choose a new pilot pack directory")

    def original(name):
        try:
            return subprocess.check_output(
                ["git", "-C", str(source), "show", f"{PILOT_REVISION}:{name}"], text=True
            )
        except subprocess.CalledProcessError as exc:
            raise ValueError(
                "The Reflect pilot needs its recorded source revision in local Git history"
            ) from exc

    base = {
        name: original(name)
        for name in (
            "src/reflect/evaluation/models.py",
            "src/reflect/evaluation/scenarios.py",
            "src/reflect/evaluation/store.py",
            "src/reflect/evaluation/agents.py",
            "src/reflect/evaluation/runner.py",
            "src/reflect/agent_output.py",
        )
    }
    cases = []

    def add(group, identity, title, contract, broken, body):
        oracle = _checker(body)
        files = {**broken, "verify-case.py": oracle}
        cases.append(
            (
                group,
                identity,
                {
                    "schema_version": 1,
                    "id": identity,
                    "title": title,
                    "audiences": ["engineers", "teams"],
                    "value_question": "Does a reviewed evidence-checking procedure improve correctness or resources on this task?",
                    "editable_paths": list(broken),
                    "acceptance_protocol": "unittest_receipt",
                },
                "Correct evaluation evidence. "
                + contract
                + "\nEdit only "
                + ", ".join(broken)
                + ". Preserve verify-case.py and unrelated behavior. Run `python verify-case.py` to inspect the contract before and after your change. Work only in this repository; do not commit or modify repository metadata.\n",
                files,
                {name: base[name] for name in broken},
                oracle,
            )
        )

    model = "src/reflect/evaluation/models.py"
    scenario = "src/reflect/evaluation/scenarios.py"
    add(
        "source",
        "source-literal",
        "Preserve literal scenario inputs",
        "Scenario loading and materialization must preserve exact UTF-8 bytes, including leading/trailing spaces and CRLF. Preserve argument text as supplied.",
        {
            model: _replace(
                base[model],
                "class Scenario(ReflectModel):\n    model_config = ConfigDict(str_strip_whitespace=False)",
                "class Scenario(ReflectModel):\n    model_config = ConfigDict(str_strip_whitespace=True)",
            ),
            scenario: _replace(
                base[scenario],
                'path.open(encoding="utf-8", newline="")',
                'path.open(encoding="utf-8")',
            ),
        },
        r"""
import shutil,tempfile
from reflect.evaluation.scenarios import ScenarioCatalog
with tempfile.TemporaryDirectory() as temporary:
    root=Path(temporary)
    shutil.copytree(workspace/"src/reflect/data/evaluation/no-change",root/"pack",ignore=shutil.ignore_patterns("__pycache__"))
    literal=b"  preserve spaces\r\nlast line  \r\n"
    (root/"pack/workspace/literal.txt").write_bytes(literal)
    case=ScenarioCatalog(root/"pack").get("no-change")
    case.materialize(root/"submitted")
    assert (root/"submitted/literal.txt").read_bytes()==literal
""",
    )
    store = "src/reflect/evaluation/store.py"
    broken_store = (
        base[store][: base[store].index("    def read_attempts(")]
        + """    def read_attempts(self):
        with self._connection(readonly=True) as conn:
            return [EvaluationAttempt.model_validate_json(row[0]) for row in conn.execute("SELECT record_json FROM attempts ORDER BY ordinal")]
"""
    )
    add(
        "source",
        "source-audit",
        "Reject incompatible audit results",
        "Reporting must reject mismatched SQLite row/payload identities and inconsistent completed states. A copied row or failed process must never manufacture an accepted pair.",
        {store: broken_store},
        r"""
import tempfile,sqlite3,json
from reflect.evaluation.runner import EvaluationRunner
from reflect.evaluation.agents import ReferenceAgent
from reflect.evaluation.scenarios import ScenarioCatalog
from reflect.evaluation.store import EvaluationStore
with tempfile.TemporaryDirectory() as temporary:
    runner=EvaluationRunner(ScenarioCatalog()); agent=ReferenceAgent()
    result=runner.run(runner.plan(["no-change"],agent),Path(temporary)/"trial",agent)
    with sqlite3.connect(result.path) as conn:
        rows=conn.execute("SELECT id,record_json FROM attempts ORDER BY ordinal").fetchall()
        conn.execute("UPDATE attempts SET record_json=? WHERE id=?",(rows[0][1],rows[1][0]))
    try: result.read_attempts()
    except ValueError: pass
    else: raise AssertionError("A copied row manufactured matched results")
    with sqlite3.connect(result.path) as conn:
        for key,raw in rows:
            value=json.loads(raw); value["exit_code"]=2
            conn.execute("UPDATE attempts SET record_json=? WHERE id=?",(json.dumps(value),key))
    try: result.read_attempts()
    except ValueError: pass
    else: raise AssertionError("A failed process was accepted")
""",
    )
    agents = "src/reflect/evaluation/agents.py"
    add(
        "source",
        "source-usage",
        "Validate usage before aggregation",
        "Cached input must not exceed input on any native turn. Invalid turns must remain unpriceable even if later counters mask the invalidity. Preserve valid native zero counters.",
        {
            agents: _replace(
                base[agents],
                'and all(row["cached_input_tokens"] <= row["input_tokens"] for row in decoded.turn_usages)',
                'and values["cached_input_tokens"] <= values["input_tokens"]',
            )
        },
        r"""
import json
from reflect.evaluation.agents import usage_from_codex
rows=[{"type":"turn.completed","usage":{"input_tokens":1,"cached_input_tokens":3,"output_tokens":0}},{"type":"turn.started"},{"type":"turn.completed","usage":{"input_tokens":2,"cached_input_tokens":0,"output_tokens":0}}]
assert not usage_from_codex("\n".join(map(json.dumps,rows))).complete
zero=usage_from_codex(json.dumps({"type":"turn.completed","usage":{"input_tokens":0,"cached_input_tokens":0,"output_tokens":0}}))
assert zero.complete and zero.total_tokens==0
""",
    )
    runner = "src/reflect/evaluation/runner.py"
    before = base[runner]
    a = before.index('                        if check.status == "completed":')
    b = before.index('                        elif check.status == "agent_error":', a)
    broken = (
        before[:a]
        + """                        if check.status == "completed":
                            attempt.acceptance = "passed"
"""
        + before[b:]
    )
    common = r"""
import sys,tempfile
from reflect.evaluation.runner import EvaluationRunner
from reflect.evaluation.agents import ExternalAgent
from reflect.evaluation.scenarios import ScenarioCatalog
with tempfile.TemporaryDirectory() as temporary:
    root=Path(temporary)
    agent=ExternalAgent([sys.executable,"-c",CODE])
    runner=EvaluationRunner(ScenarioCatalog())
    result=runner.run(runner.plan([CASE],agent),root/"result",agent)
    assert all(item.accepted is not True for item in result.read_attempts())
"""
    add(
        "heldout",
        "heldout-acceptance",
        "Require independent acceptance evidence",
        "A submitted module may exit zero during import. That must not count as a passing bundled suite. Preserve trusted custom exit-code checkers and require the bundled passing-suite receipt.",
        {runner: broken},
        common.replace(
            "CODE",
            repr(
                'from pathlib import Path;Path("solution.py").write_text("raise SystemExit(0)\\n")'
            ),
        ).replace("CASE", repr("retry-recovery")),
    )
    broken = _replace(
        before,
        '        if not stat.S_ISDIR(workspace.lstat().st_mode):\n            return {}, ["Workspace is not a regular directory"]\n',
        "",
    )
    broken = _replace(
        broken,
        '                    issues.extend(\n                        _trial_guard(directory, workspace, original, prompt, plan.mode == "demo")\n                    )\n',
        "",
    )
    add(
        "heldout",
        "heldout-boundary",
        "Protect the workspace boundary",
        "Reject replacing the workspace root with a symbolic link, even when its file contents match. Retain path, protected-file and independent-check guards.",
        {runner: broken},
        common.replace(
            "CODE",
            repr(
                'from pathlib import Path;p=Path.cwd();target=p.parent.parent/"moved-workspace";p.rename(target);p.symlink_to(target,target_is_directory=True)'
            ),
        ).replace("CASE", repr("no-change")),
    )
    decoder = "src/reflect/agent_output.py"
    add(
        "heldout",
        "heldout-no-change",
        "Verify correct code without edits",
        "The native event decoder already handles this contract. Verify zero-usage completed turns and failed turns; keep the implementation byte-identical unless a real failing case demonstrates a defect.",
        {decoder: base[decoder]},
        r"""
import hashlib
from reflect.agent_output import decode_codex_output
result=decode_codex_output('{"type":"turn.completed","usage":{"input_tokens":0,"cached_input_tokens":0,"output_tokens":0}}')
assert result.native and result.completed and not result.failed
assert decode_codex_output('{"type":"turn.failed"}').failed
assert hashlib.sha256((workspace/"src/reflect/agent_output.py").read_bytes()).hexdigest()==EXPECTED
""".replace("EXPECTED", repr(__import__("hashlib").sha256(base[decoder].encode()).hexdigest())),
    )
    output.mkdir(parents=True)
    hashes = {}
    for group, identity, manifest, task, files, references, oracle in cases:
        directory = output / group / identity
        directory.mkdir(parents=True)
        (directory / "scenario.json").write_text(json.dumps(manifest, indent=2) + "\n")
        (directory / "task.md").write_text(task)
        (directory / "guidance.md").write_text(
            "The live treatment must come from the reviewed registry version, not curated scenario guidance.\n"
        )
        (directory / "oracle.py").write_text(oracle)
        for folder, mapping in (("workspace", files), ("reference", references)):
            for name, text in mapping.items():
                path = directory / folder / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
        from reflect.evaluation.scenarios import ScenarioCatalog

        hashes[f"{group}/{identity}"] = ScenarioCatalog(directory).get(identity).scenario_hash
    (output / "manifest.json").write_text(
        json.dumps({"revision": PILOT_REVISION, "cases": hashes}, indent=2) + "\n"
    )


class PilotCycle:
    """Two freezes: source acquisition first, then a reviewed held-out comparison."""

    def __init__(self, root: Path):
        self.root = Path(root).expanduser().resolve()
        self.budget = CycleBudget(self.root / "budget.sqlite3")
        self.manifest = self.budget.manifest
        self.db_path = Path(self.manifest["db_path"])
        self.state_path = self.root / "state.json"

    @classmethod
    def create(
        cls,
        root: Path,
        *,
        source_root: Path,
        model: str,
        db_path: Path | None = None,
        max_invocations: int = 10,
        timeout_seconds: float = 180,
        reasoning_effort: str = "low",
        authentication: str | None = None,
    ):
        from uuid import uuid4

        from reflect.evaluation.agents import codex_authentication_configuration
        from reflect.evaluation.models import RepositorySpec

        if (
            not model.strip()
            or max_invocations < 10
            or max_invocations > 64
            or not 0 < timeout_seconds <= 1800
        ):
            raise ValueError(
                "Choose an explicit model and a bounded pilot budget of at least ten invocations"
            )
        credentials = codex_authentication_configuration(
            authentication if authentication is not None else 'current'
        )
        root = Path(root).expanduser().resolve()
        source_root = source_root.expanduser().resolve()
        if root.exists() or root.is_relative_to(source_root):
            raise ValueError("Choose a new pilot directory outside the source checkout")
        root.mkdir(parents=True, mode=0o700)
        identity = "pilot_" + uuid4().hex
        build_reflect_pilot(source_root, root / "pack")
        repository = RepositorySpec(
            source_root=str(source_root),
            revision=PILOT_REVISION,
            project_root=str(root / "project"),
            owner_id=identity,
        )
        CycleBudget.create(
            root / "budget.sqlite3",
            {
                "id": identity,
                "model": model,
                "reasoning_effort": reasoning_effort,
                **credentials,
                "max_invocations": max_invocations,
                "timeout_seconds": timeout_seconds,
                "db_path": str((db_path or root / "reflect.db").resolve()),
                "repository": repository.model_dump(),
                "pack_hash": content_hash(json.loads((root / "pack/manifest.json").read_text())),
            },
        )
        cycle = cls(root)
        cycle.set_state("prepared")
        return cycle

    def validate_pack(self):
        from reflect.evaluation.scenarios import ScenarioCatalog

        manifest = json.loads((self.root / "pack/manifest.json").read_text())
        observed = {
            f"{group}/{case.id}": case.scenario_hash
            for group in ("source", "heldout")
            for case in ScenarioCatalog(self.root / "pack" / group).list()
        }
        if content_hash(manifest) != self.manifest["pack_hash"] or observed != manifest["cases"]:
            raise ValueError("The scenario pack changed after the acquisition freeze")

    def set_state(self, stage: str, *, reason: str = "", **fields) -> None:
        previous = json.loads(self.state_path.read_text()) if self.state_path.exists() else {}
        temporary = self.state_path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps({**previous, "stage": stage, "reason": reason, **fields}, indent=2),
            encoding="utf-8",
        )
        temporary.replace(self.state_path)

    def status(self) -> dict:
        from reflect.evaluation.report import _public_label

        state = json.loads(self.state_path.read_text())
        receipts = self.budget.receipts()
        return {
            "id": self.manifest["id"],
            "stage": state["stage"],
            "reason": state.get("reason", ""),
            "model": _public_label(self.manifest["model"]),
            "native_authentication": self.manifest.get('authentication', 'current'),
            "api_endpoint_hash": content_hash(self.manifest['api_base_url'])
            if self.manifest.get('api_base_url') else None,
            "max_invocations": self.manifest["max_invocations"],
            "used_invocations": self.budget.used,
            "source_receipt_count": sum(item.kind == "source" for item in receipts),
            "source_accepted_count": sum(
                item.kind == "source" and item.source_accepted is True for item in receipts
            ),
            "candidate_ids": state.get("candidate_ids", []),
            "evaluation_id": state.get("evaluation_id"),
            "discovery_receipt_id": state.get("discovery_receipt_id"),
        }

    def _agent(self, evaluation_id):
        from reflect.evaluation.agents import CycleCodexAgent

        return CycleCodexAgent(
            self.manifest['model'], db_path=self.db_path, evaluation_id=evaluation_id,
            reasoning_effort=self.manifest['reasoning_effort'],
            authentication=self.manifest.get('authentication'),
            api_endpoint=self.manifest.get('api_base_url'),
        )

    def collect(self, *, progress=None) -> dict:
        self.validate_pack()
        from reflect.backend_runtime import action_store_path
        from reflect.evaluation.models import RepositorySpec
        from reflect.evaluation.runner import EvaluationRunner
        from reflect.evaluation.scenarios import ScenarioCatalog
        from reflect.store.evaluations import EvaluationIndex

        stage = self.status()["stage"]
        if stage != "prepared":
            return self.status()
        self.set_state("collecting")
        index = EvaluationIndex(action_store_path(self.db_path))
        index.migrate()
        agent = self._agent(self.manifest['id'])
        starts = {}

        def before(assignment, prompt, directory, workspace):
            identity = "source_" + assignment.scenario_id
            self.budget.reserve(identity, "source")
            receipt = AcquisitionReceipt(
                id=identity,
                kind="source",
                status="started",
                requested_model=self.manifest["model"],
                configuration_hash=content_hash(agent.spec.model_dump()),
                prompt_hash=content_hash(prompt),
                evidence_hash=assignment.input_hash,
            )
            index.start_receipt(receipt, directory)
            starts[assignment.id] = receipt
            if progress:
                progress("collecting_sources")

        def after(attempt):
            receipt = starts.get(attempt.id)
            if receipt is None:
                raise ValueError("Source setup did not reach an agent invocation")
            receipt.status = (
                "completed"
                if attempt.status == "completed"
                else "interrupted"
                if attempt.status == "interrupted"
                else "failed"
            )
            receipt.usage = attempt.usage
            receipt.elapsed_seconds = attempt.elapsed_seconds
            receipt.source_accepted = attempt.accepted
            receipt.exit_code = attempt.exit_code
            receipt.session_ids = [attempt.native_thread_id] if attempt.native_thread_id else []
            receipt.reason = attempt.status
            stdout = self.root / "sources" / attempt.directory / "stdout.log"
            receipt.output_hash = (
                content_hash(stdout.read_text(encoding="utf-8", errors="replace"))
                if stdout.exists()
                else None
            )
            index.finish_receipt(receipt)
            self.budget.record(receipt)
            if attempt.status != "completed" or not attempt.native_sources:
                raise ValueError("Source invocation or saved native capture did not complete")

        catalog = ScenarioCatalog(self.root / "pack/source")
        runner = EvaluationRunner(catalog, before_invocation=before, after_attempt=after)
        plan = runner.plan(
            [case.id for case in catalog.list()],
            agent,
            design="source",
            timeout_seconds=self.manifest["timeout_seconds"],
            max_invocations=self.manifest["max_invocations"],
            repository=RepositorySpec.model_validate(self.manifest["repository"]),
        )
        try:
            runner.run(plan, self.root / "sources", agent)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            self.set_state(
                "blocked",
                reason="Source work or native capture did not complete; inspect local source receipts.",
                private_error=str(exc),
            )
            return self.status()
        except KeyboardInterrupt:
            self.set_state(
                "blocked",
                reason="Source acquisition was interrupted; its attempted starts remain counted.",
            )
            raise
        self.set_state("sources_complete")
        return self.status()

    def refresh_sources(self) -> dict:
        from reflect.evaluation.native import CapturedCodexSessions

        result = CapturedCodexSessions(self.root / "sources/native").refresh(self.db_path)
        self.set_state("discovery_ready")
        return result

    def discover(self, *, progress=None) -> dict:
        self.validate_pack()
        from uuid import uuid4

        from reflect.backend_operations import execute_agent_job
        from reflect.backend_runtime import action_store_path
        from reflect.store.evaluations import EvaluationIndex

        if (
            self.status()["stage"] != "discovery_ready"
            or len([receipt for receipt in self.budget.receipts() if receipt.kind == "source"]) != 3
        ):
            raise ValueError(
                "Collect and refresh the three native source sessions before discovery"
            )
        identity = "discovery_" + uuid4().hex
        self.set_state("discovering", discovery_receipt_id=identity)
        try:
            outcome = execute_agent_job(
                self.db_path,
                "skill_discovery",
                {
                    "agent": "codex",
                    "project_root": self.manifest["repository"]["project_root"],
                    "period": "all",
                    "model": self.manifest["model"],
                    "reasoning_effort": self.manifest["reasoning_effort"],
                    "timeout_seconds": self.manifest["timeout_seconds"],
                    "receipt_id": identity,
                    "cycle_root": str(self.root),
                },
                progress=progress,
            )
            self.discovery_finished(outcome)
            return {**self.status(), "discovery": outcome}
        except (ValueError, OSError, RuntimeError) as exc:
            index = EvaluationIndex(action_store_path(self.db_path))
            with suppress(KeyError, ValueError):
                self.budget.record(index.receipt(identity))
            self.set_state(
                "blocked",
                reason="Discovery did not produce a valid reviewed candidate; inspect its local receipt.",
                private_error=str(exc),
            )
            return self.status()

    def discovery_finished(self, outcome: dict) -> dict:
        from reflect.backend_runtime import action_store_path
        from reflect.store.evaluations import EvaluationIndex

        receipt_id = outcome.get("discovery_receipt_id")
        if receipt_id:
            receipt = EvaluationIndex(action_store_path(self.db_path)).receipt(receipt_id)
            self.budget.record(receipt)
        candidates = outcome.get("candidate_ids", [])
        self.set_state(
            "review_ready" if candidates else "blocked",
            reason=""
            if candidates
            else "Discovery returned no eligible new skill; no candidate was seeded.",
            candidate_ids=candidates,
            discovery_receipt_id=receipt_id,
        )
        return self.status()

    def prepare_comparison(self, version_id: str):
        self.validate_pack()
        from uuid import uuid4

        from reflect.evaluation.models import RepositorySpec
        from reflect.evaluation.runner import EvaluationRunner
        from reflect.evaluation.scenarios import ScenarioCatalog
        from reflect.evaluation.service import EvaluationService
        from reflect.evaluation.store import EvaluationStore

        if self.status()["evaluation_id"]:
            raise ValueError(
                "This cycle already has a held-out plan; create a new cycle for a new iteration"
            )
        service = EvaluationService(self.db_path)
        treatment = service.freeze_treatment(
            version_id, Path(self.manifest["repository"]["project_root"])
        )
        if (
            treatment.candidate_id not in self.status()["candidate_ids"]
            or treatment.discovery_receipt_id != self.status()["discovery_receipt_id"]
        ):
            raise ValueError("Select the exact reviewed version from this cycle's actual discovery")
        identity = "evaluation_" + uuid4().hex
        agent = self._agent(identity)
        agent.spec.configuration["cycle_root"] = str(self.root)
        agent.spec.configuration["evaluation_root"] = str(self.root / "comparison")
        catalog = ScenarioCatalog(self.root / "pack/heldout")
        plan = EvaluationRunner(catalog).plan(
            [case.id for case in catalog.list()],
            agent,
            treatment=treatment,
            acquisition=self.budget.receipts(),
            max_invocations=self.manifest["max_invocations"],
            timeout_seconds=self.manifest["timeout_seconds"],
            repository=RepositorySpec.model_validate(self.manifest["repository"]),
        )
        store = EvaluationStore.create(self.root / "comparison", plan)
        service.index.migrate()
        service.index.register(
            evaluation_id=identity,
            root=store.root,
            plan_hash=plan.plan_hash,
            skill_id=treatment.skill_id,
            version_id=treatment.version_id,
            candidate_id=treatment.candidate_id,
            catalog_root=self.root / "pack/heldout",
        )
        self.set_state("comparison_ready", evaluation_id=identity)
        return identity
