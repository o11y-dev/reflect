from __future__ import annotations

import json
import os
from importlib import resources
from pathlib import Path

from reflect.evaluation.models import Scenario


class ScenarioCatalog:
    """Load a small, inspectable case pack; acceptance code is trusted local code."""

    def __init__(self, root: Path | None = None):
        self.root = root or Path(str(resources.files("reflect").joinpath("data/evaluation")))

    @staticmethod
    def _files(root: Path) -> dict[str, str]:
        if not root.is_dir() or root.is_symlink():
            raise ValueError(f"Scenario directory must be a regular directory: {root}")
        result, total = {}, 0
        for directory, children, names in os.walk(root, followlinks=False):
            for name in [*children, *names]:
                path = Path(directory) / name
                if path.is_symlink():
                    raise ValueError("Scenario packs cannot contain symbolic links")
            children[:] = [name for name in children if name != "__pycache__"]
            for name in names:
                path = Path(directory) / name
                if not path.is_file():
                    raise ValueError("Scenario packs contain regular files only")
                if path.suffix in {".pyc", ".pyo"}:
                    continue
                size = path.stat().st_size
                total += size
                if size > 1024 * 1024 or total > 16 * 1024 * 1024 or len(result) >= 512:
                    raise ValueError("Scenario pack exceeds the file or size limit")
                with path.open(encoding="utf-8", newline="") as source:
                    result[path.relative_to(root).as_posix()] = source.read()
        return result

    def list(self) -> list[Scenario]:
        if not self.root.is_dir() or self.root.is_symlink():
            raise ValueError("A regular scenario-pack directory is required")
        directories = (
            [self.root]
            if (self.root / "scenario.json").is_file()
            else sorted(path for path in self.root.iterdir() if path.is_dir())
        )
        if len(directories) > 64:
            raise ValueError("A scenario pack may contain at most 64 cases")
        result = []
        for directory in directories:
            assets = self._files(directory)
            try:
                manifest = json.loads(assets["scenario.json"])
                if (
                    not isinstance(manifest, dict)
                    or type(manifest.get("schema_version")) is not int
                ):
                    raise ValueError("A numeric scenario schema_version is required")
                case = Scenario(
                    **manifest,
                    task=assets["task.md"],
                    guidance=assets["guidance.md"],
                    oracle=assets["oracle.py"],
                    files={
                        name.removeprefix("workspace/"): text
                        for name, text in assets.items()
                        if name.startswith("workspace/")
                    },
                    reference_files={
                        name.removeprefix("reference/"): text
                        for name, text in assets.items()
                        if name.startswith("reference/")
                    },
                )
            except (KeyError, TypeError, json.JSONDecodeError) as exc:
                raise ValueError(f"Invalid scenario pack: {directory.name}") from exc
            if not case.files or case.id in {item.id for item in result}:
                raise ValueError("Scenarios need public files and unique IDs")
            result.append(case)
        return sorted(result, key=lambda item: item.id)

    def get(self, case_id: str) -> Scenario:
        for case in self.list():
            if case.id == case_id:
                return case
        raise ValueError(f"Unknown evaluation scenario {case_id!r}; use evaluate list")
