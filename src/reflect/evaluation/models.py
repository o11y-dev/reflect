from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import Field, field_validator, model_validator

from reflect.schema.base import ReflectModel


def content_hash(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()
    ).hexdigest()


def relative_path(value: str) -> str:
    path = PurePosixPath(value)
    if (
        not value
        or "\\" in value
        or "\x00" in value
        or path.is_absolute()
        or any(part in {".", "..", ".git"} for part in value.split("/"))
        or str(path) != value
    ):
        raise ValueError(f"Expected a normalized relative file path: {value!r}")
    return value


class Scenario(ReflectModel):
    schema_version: Literal[1] = 1
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")
    title: str = Field(min_length=1)
    value_question: str = Field(min_length=1)
    audiences: list[Literal["engineers", "teams"]]
    editable_paths: list[str]
    task: str = Field(min_length=1)
    guidance: str = Field(min_length=1)
    files: dict[str, str]
    reference_files: dict[str, str]
    oracle: str = Field(min_length=1)

    @field_validator("editable_paths")
    @classmethod
    def valid_edits(cls, values: list[str]) -> list[str]:
        return [relative_path(value) for value in values]

    @field_validator("files", "reference_files")
    @classmethod
    def valid_files(cls, values: dict[str, str]) -> dict[str, str]:
        for name in values:
            relative_path(name)
        return values

    @model_validator(mode="after")
    def valid_reference(self):
        for name, text in self.reference_files.items():
            if name not in self.editable_paths and self.files.get(name) != text:
                raise ValueError("A reference cannot change protected scenario inputs")
        return self

    @property
    def input_hash(self) -> str:
        return content_hash({"task": self.task, "files": self.files})

    @property
    def guidance_hash(self) -> str:
        return content_hash(self.guidance)

    @property
    def scenario_hash(self) -> str:
        return content_hash(self.model_dump())

    def materialize(self, workspace: Path) -> None:
        workspace.mkdir(parents=True, exist_ok=False)
        for name, text in self.files.items():
            target = workspace / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
