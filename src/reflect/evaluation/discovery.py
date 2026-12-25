"""One bounded authoring invocation with an immutable private audit receipt."""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from reflect.evaluation.agents import (
    codex_authentication_configuration,
    codex_child_environment,
    usage_from_codex,
)
from reflect.evaluation.models import AcquisitionReceipt, EvaluationUsage, content_hash
from reflect.evaluation.process import EvaluationProcess
from reflect.store.evaluations import EvaluationIndex


class DiscoveryInvocation:
    def __init__(
        self,
        index: EvaluationIndex,
        *,
        root: Path,
        requested_model: str | None,
        timeout_seconds: float = 180,
        receipt_id: str | None = None,
        before_invocation=None,
        authentication: str | None = None,
        api_endpoint: str | None = None,
    ):
        self.index = index
        self.receipt_id = receipt_id or "discovery_" + uuid4().hex
        if (len(self.receipt_id) > 128 or self.receipt_id in {'.', '..'}
                or not self.receipt_id.isascii()
                or any(not (char.isalnum() or char in '._-') for char in self.receipt_id)):
            raise ValueError('Use a receipt ID containing at most 128 ASCII letters, numbers, dots, hyphens or underscores')
        self.directory = root / self.receipt_id
        self.before_invocation = before_invocation
        self.requested_model = requested_model
        self.timeout_seconds = timeout_seconds
        self.agent_configuration = codex_authentication_configuration(authentication, api_endpoint)
        self.receipt: AcquisitionReceipt | None = None

    def run(
        self,
        command: list[str],
        *,
        prompt: str,
        evidence: dict | None,
        cwd: Path,
        bounded: bool,
        output_format: str,
        expected_model_label: str | None = None,
    ):
        if self.agent_configuration.get('authentication') == 'openai_api_key' and (
            not bounded or output_format != 'codex_jsonl'
        ):
            raise ValueError('API-key authentication requires a bounded native Codex invocation')
        env = codex_child_environment(self.agent_configuration)
        self.index.migrate()
        self.directory.mkdir(parents=True, mode=0o700)
        (self.directory / "prompt.txt").write_text(prompt, encoding="utf-8")
        (self.directory / "evidence.json").write_text(json.dumps(evidence), encoding="utf-8")
        receipt = AcquisitionReceipt(
            id=self.receipt_id,
            kind="discovery",
            status="started",
            requested_model=self.requested_model,
            prompt_hash=content_hash(prompt),
            evidence_hash=content_hash(evidence),
            session_ids=[
                item.get("id") if isinstance(item, dict) else item
                for item in (evidence or {}).get("sessions", [])
                if isinstance(item, str)
                or (isinstance(item, dict) and isinstance(item.get("id"), str))
            ],
            configuration_hash=content_hash(
                {
                    "command": command,
                    "model": self.requested_model,
                    "timeout_seconds": self.timeout_seconds,
                    "output_format": output_format,
                    "expected_model_label": expected_model_label,
                    "authentication": self.agent_configuration,
                }
            ),
        )
        if self.before_invocation:
            self.before_invocation(receipt)
        self.index.start_receipt(receipt, self.directory)
        self.receipt = receipt
        started = time.monotonic()
        capture_failed = False
        try:
            if bounded:
                outcome = EvaluationProcess(
                    self.directory, timeout_seconds=self.timeout_seconds
                ).run(command, cwd=cwd, prompt=prompt, env=env)
                capture_failed = outcome.capture_failed
                stdout = self.directory / "stdout.log"
                stderr = self.directory / "stderr.log"
                result = SimpleNamespace(
                    returncode=outcome.exit_code
                    if outcome.status == "completed"
                    else outcome.exit_code or 1,
                    stdout=stdout.read_text(encoding="utf-8", errors="replace")
                    if stdout.exists()
                    else "",
                    stderr=(stderr.read_text(encoding="utf-8", errors="replace")
                            if stderr.exists() else "") or outcome.reason,
                )
                receipt.status = (
                    "completed"
                    if outcome.status == "completed"
                    else "interrupted"
                    if outcome.status == "interrupted"
                    else "failed"
                )
                receipt.reason = (outcome.reason or outcome.status) if outcome.status != "completed" else ""
            else:
                # Retains existing non-Codex CLI contracts; no shell is used.
                result = subprocess.run(
                    [*command, prompt],
                    capture_output=True,
                    text=True,
                    timeout=self.timeout_seconds,
                    check=False,
                    cwd=cwd,
                    env=env,
                )
                receipt.status = "completed" if result.returncode == 0 else "failed"
                (self.directory / "stdout.log").write_text(result.stdout, encoding="utf-8")
                (self.directory / "stderr.log").write_text(result.stderr, encoding="utf-8")
            receipt.exit_code = result.returncode
            receipt.elapsed_seconds = time.monotonic() - started
            receipt.output_hash = content_hash(result.stdout)
            if output_format == "codex_jsonl":
                receipt.usage = usage_from_codex(result.stdout)
                if capture_failed:
                    receipt.usage.complete = False
            elif output_format == "cursor_jsonl":
                from reflect.cursor_output import decode_cursor_output

                decoded = decode_cursor_output(result.stdout)
                # Retain native counters in stdout without assuming their semantics.
                receipt.usage = EvaluationUsage(provenance="cursor_jsonl_unverified")
                if receipt.status == "completed":
                    if not decoded.completed or not decoded.message.strip():
                        receipt.status = "failed"
                        receipt.reason = "cursor_native_output_incomplete"
                    elif expected_model_label is not None and decoded.reported_model_label != expected_model_label:
                        receipt.status = "failed"
                        receipt.reason = "cursor_model_label_mismatch"
            self.index.finish_receipt(receipt)
            return result
        except BaseException as exc:
            receipt.status = "interrupted" if isinstance(exc, KeyboardInterrupt) else "failed"
            receipt.elapsed_seconds = time.monotonic() - started
            receipt.reason = type(exc).__name__
            self.index.finish_receipt(receipt)
            raise
