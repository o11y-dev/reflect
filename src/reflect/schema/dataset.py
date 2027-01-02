"""Offline evaluation contract for one specific check per review decision."""

from collections import Counter
from typing import Annotated, Literal, Self
from unicodedata import normalize

from pydantic import AwareDatetime, Field, model_validator

from reflect.schema.base import ReflectModel

Identifier = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")]
Split = Literal["train", "validation", "test"]


class ReviewInput(ReflectModel, frozen=True):
    """Only request and context are model inputs. The timestamp is an audit field."""

    available_at: AwareDatetime
    request: str = Field(min_length=1, max_length=2048)
    context: str = Field(min_length=1, max_length=8192)


class PairedCheck(ReflectModel, frozen=True):
    """One independent check run against both revisions in the same environment."""

    receipt_id: Identifier
    checked_at: AwareDatetime
    base: Literal["pass", "fail"]
    candidate: Literal["pass", "fail"]


class ReviewExample(ReflectModel, frozen=True):
    id: Identifier
    group_id: Identifier
    change_id: Identifier
    split: Split
    decision_at: AwareDatetime
    input: ReviewInput
    verification: PairedCheck | None

    @property
    def label(self) -> Literal["unknown", "regression", "check_passed"]:
        if self.verification is None or self.verification.base != "pass":
            return "unknown"
        return "regression" if self.verification.candidate == "fail" else "check_passed"


class ReviewDataset(ReflectModel, frozen=True):
    version: Literal["review-checks/v1"]
    as_of: AwareDatetime
    validation_start: AwareDatetime
    test_start: AwareDatetime
    examples: tuple[ReviewExample, ...] = Field(min_length=1, max_length=10000)

    def _split(self, instant: AwareDatetime) -> Split:
        if instant < self.validation_start:
            return "train"
        return "validation" if instant < self.test_start else "test"

    @model_validator(mode="after")
    def check_partitions(self) -> Self:
        if not self.validation_start < self.test_start < self.as_of:
            raise ValueError("Expected validation, test and snapshot in chronological order")
        ids, receipts, inputs = set(), set(), set()
        groups, changes = {}, {}
        for i, row in enumerate(self.examples, 1):
            proof = row.verification
            if row.decision_at > self.as_of or (proof and proof.checked_at > self.as_of):
                raise ValueError(f"Example {i} occurs after the snapshot")
            if (
                row.input.available_at > row.decision_at
                or self._split(row.decision_at) != row.split
            ):
                raise ValueError(f"Example {i} has future context or the wrong split")
            if proof:
                if proof.checked_at < row.decision_at or self._split(proof.checked_at) != row.split:
                    raise ValueError(f"Example {i} has verification outside its decision window")
                if proof.receipt_id in receipts:
                    raise ValueError(f"Example {i} reuses a verification receipt")
                receipts.add(proof.receipt_id)
            if (
                groups.setdefault(row.group_id, row.split) != row.split
                or changes.setdefault(row.change_id, row.split) != row.split
            ):
                raise ValueError(f"Example {i} shares a group or change across splits")
            text = tuple(
                " ".join(normalize("NFKC", s).casefold().split())
                for s in (row.input.request, row.input.context)
            )
            if row.id in ids or text in inputs:
                raise ValueError(f"Example {i} duplicates an ID or decision input")
            ids.add(row.id)
            inputs.add(text)
        return self

    def summary(self) -> dict:
        counts = {key: Counter() for key in ("train", "validation", "test")}
        for row in self.examples:
            counts[row.split][row.label] += 1
        return {
            "examples": len(self.examples),
            "groups": len({row.group_id for row in self.examples}),
            "splits": counts,
        }
