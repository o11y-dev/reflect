import json
from pathlib import Path

import pytest
from click.testing import CliRunner
from pydantic import ValidationError

from reflect.cli.schema import schema
from reflect.schema.dataset import ReviewDataset

EXAMPLE = Path(__file__).parents[1] / "docs/examples/review-decisions.json"


def test_offline_dataset_schema_and_summary(tmp_path):
    runner = CliRunner()
    path = tmp_path / "schema.json"
    for kind in ([], ["--kind", "decisions"]):
        result = runner.invoke(schema, ["export", "--output", str(path), *kind])
        assert result.exit_code == 0, result.output
        payload = json.loads(path.read_text())
        if kind:
            assert payload["title"] == "ReviewDataset"
            assert payload["additionalProperties"] is False
        else:
            assert "RawEvent" in payload["definitions"]
    result = runner.invoke(schema, ["validate-dataset", str(EXAMPLE)])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {
        "examples": 4,
        "groups": 4,
        "splits": {
            "train": {"regression": 1},
            "validation": {"check_passed": 1},
            "test": {"unknown": 1, "regression": 1},
        },
    }


@pytest.mark.parametrize("field", ["id", "group_id", "change_id", "receipt_id", "input"])
def test_no_duplicate_or_related_examples_across_splits(field):
    data = json.loads(EXAMPLE.read_text())
    first, last = data["examples"][0], data["examples"][-1]
    if field == "receipt_id":
        last["verification"][field] = first["verification"][field]
    elif field == "input":
        for key in ("request", "context"):
            last[field][key] = first[field][key].upper().replace(" ", "  ")
    else:
        last[field] = first[field]
    with pytest.raises(ValidationError):
        ReviewDataset.model_validate_json(json.dumps(data))


@pytest.mark.parametrize(
    "bad_field,value",
    [
        ("decision_at", "2026-01-10T10:00:00"),
        ("input.available_at", "2026-01-10T10:01:00Z"),
        ("input.correction", "Later correction"),
        ("input.request", "   "),
        ("verification.checked_at", "2026-01-10T09:55:00Z"),
        ("verification.checked_at", "2026-02-01T00:00:00Z"),
        ("verification.candidate", "merged"),
        ("split", "test"),
        ("label", "approved"),
    ],
)
def test_no_leakage_or_unsupported_labels(bad_field, value):
    data = json.loads(EXAMPLE.read_text())
    row = data["examples"][0]
    *path, key = bad_field.split(".")
    for part in path:
        row = row[part]
    row[key] = value
    with pytest.raises(ValidationError):
        ReviewDataset.model_validate_json(json.dumps(data))


def test_failed_baseline_is_unknown_and_only_input_can_be_shown():
    data = json.loads(EXAMPLE.read_text())
    data["examples"][0]["verification"]["base"] = "fail"
    row = ReviewDataset.model_validate_json(json.dumps(data)).examples[0]
    assert row.label == "unknown"
    assert row.input.model_dump().keys() == {"available_at", "request", "context"}


@pytest.mark.parametrize("snapshot", ["2026-02-01T00:00:00Z", "2026-03-14T10:10:00Z"])
def test_cutoffs_and_check_dates_must_fit_the_snapshot(snapshot):
    data = json.loads(EXAMPLE.read_text())
    data["as_of"] = snapshot
    with pytest.raises(ValidationError):
        ReviewDataset.model_validate_json(json.dumps(data), strict=True)


@pytest.mark.parametrize(
    "raw", [b'{"private-field":"private-text"}', b"private-text", b"x" * (8 * 1024 * 1024 + 1)]
)
def test_dataset_error_discloses_no_contents_or_path(tmp_path, raw):
    path = tmp_path / "private-file.json"
    path.write_bytes(raw)
    result = CliRunner().invoke(schema, ["validate-dataset", str(path)])
    assert result.exit_code == 1
    assert "private" not in result.output
    assert len(result.output) < 200
