"""Read-only Git root validation, cached for one workspace-resolution pass."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path


class GitRootResolver:
    def __init__(self, *, stop_at_home: bool = True):
        self._roots: dict[Path, str] = {}
        self._stop_at_home = stop_at_home

    def find(self, path: Path) -> str:
        if path in self._roots:
            return self._roots[path]
        visited: list[Path] = []
        root = ""
        try:
            candidate = path.parent if path.is_file() else path
            for current in (candidate, *candidate.parents):
                if current in self._roots:
                    root = self._roots[current]
                    break
                visited.append(current)
                if (current / ".git").exists():
                    root = self._validate(current)
                    break
                if self._stop_at_home and current == Path.home():
                    break
        except OSError:
            root = ""
        for current in visited:
            self._roots[current] = root
        self._roots[path] = root
        return root

    @staticmethod
    def _validate(candidate: Path) -> str:
        marker = candidate / ".git"
        if marker.is_dir() and not (marker / "HEAD").is_file():
            return ""
        env = {
            "PATH": os.environ.get("PATH", os.defpath),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_ALLOW_PROTOCOL": "",
            "GIT_OPTIONAL_LOCKS": "0",
        }
        try:
            result = subprocess.run(
                ["git", "--no-pager", "-C", str(candidate), "rev-parse", "--show-toplevel"],
                env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=3, check=False,
            )
            if result.returncode == 0 and Path(result.stdout.strip()).resolve() == candidate.resolve():
                return str(candidate.resolve())
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
        return ""
