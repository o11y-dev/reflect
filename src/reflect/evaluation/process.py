"""Bounded local child-process execution shared by agents and acceptance checks."""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ProcessOutcome:
    status: str
    exit_code: int | None
    elapsed_seconds: float | None
    reason: str = ""
    capture_failed: bool = False


class EvaluationProcess:
    LOG_LIMIT = 2 * 1024 * 1024

    def __init__(self, directory: Path, *, timeout_seconds: float):
        self.directory = directory
        self.timeout_seconds = timeout_seconds

    def run(
        self, argv: list[str], *, cwd: Path, prompt: str = "", env: dict[str, str] | None = None
    ) -> ProcessOutcome:
        self.directory.mkdir(parents=True, exist_ok=True)
        input_path = self.directory / "stdin.txt"
        input_path.write_text(prompt, encoding="utf-8")
        exceeded = threading.Event()
        started = time.monotonic()

        def retain(pipe, path):
            size = 0
            with pipe, path.open("wb") as target:
                while chunk := pipe.read(8192):
                    available = max(0, self.LOG_LIMIT - size)
                    target.write(chunk[:available])
                    size += len(chunk)
                    if size > self.LOG_LIMIT:
                        exceeded.set()

        def terminate(proc):
            with suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)

        with input_path.open("rb") as source:
            try:
                proc = subprocess.Popen(
                    argv,
                    cwd=cwd,
                    stdin=source,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env=env,
                    start_new_session=True,
                )
            except OSError as exc:
                return ProcessOutcome("setup_error", None, None, f"Could not start process: {exc}", True)
            readers = [
                threading.Thread(target=retain, args=(pipe, self.directory / name), daemon=True)
                for pipe, name in ((proc.stdout, "stdout.log"), (proc.stderr, "stderr.log"))
            ]
            status = "completed"
            reason = ""
            try:
                for reader in readers:
                    reader.start()
                while proc.poll() is None:
                    if exceeded.is_set():
                        status = "output_limit"
                        break
                    if time.monotonic() - started >= self.timeout_seconds:
                        status = "timed_out"
                        break
                    time.sleep(0.01)
            except KeyboardInterrupt:
                status = "interrupted"
            finally:
                # Also reap descendants which retained pipes after their parent exited.
                try:
                    terminate(proc)
                except OSError as exc:
                    reason = f"Process group cleanup failed: {exc}"
                    # The group signal can be denied even when the owned
                    # leader is still ours to stop. Never leave it unreaped.
                    proc.kill()
                proc.wait()
                for reader, pipe in zip(readers, (proc.stdout, proc.stderr), strict=True):
                    if reader.ident is not None:
                        reader.join(timeout=2)
                    else:
                        pipe.close()
            if status != "interrupted" and exceeded.is_set():
                status = "output_limit"
            if status == "completed" and proc.returncode:
                status = "agent_error"
            if status == "completed" and reason:
                status = "setup_error"
            capture_failed = bool(reason) or status in {"output_limit", "timed_out", "interrupted"}
            return ProcessOutcome(status, proc.returncode, time.monotonic() - started, reason, capture_failed)
