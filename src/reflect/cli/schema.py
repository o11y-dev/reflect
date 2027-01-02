from __future__ import annotations

import json
from pathlib import Path

import click


@click.group()
def schema() -> None:
    """Schema and model tooling."""


@schema.command("export")
@click.option("--output", type=click.Path(path_type=Path), required=True)
@click.option(
    "--kind", type=click.Choice(["events", "decisions"]), default="events", show_default=True
)
def schema_export(output: Path, kind: str) -> None:
    """Write a JSON Schema without reading any observations."""
    if kind == "decisions":
        from reflect.schema.dataset import ReviewDataset

        payload = ReviewDataset.model_json_schema()
    else:
        from reflect.schema.events import RawEvent

        payload = {"definitions": {"RawEvent": RawEvent.model_json_schema()}}
    payload["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    click.echo(f"Wrote schema to {output}")


@schema.command("validate-dataset")
@click.argument("path", type=click.Path(path_type=Path))
def validate_dataset(path: Path) -> None:
    """Check a local review dataset and report aggregate counts only."""
    from pydantic import ValidationError

    from reflect.schema.dataset import ReviewDataset

    limit = 8 * 1024 * 1024
    try:
        if not path.is_file():
            raise OSError
        with path.open("rb") as stream:
            raw = stream.read(limit + 1)
    except OSError:
        raise click.ClickException("Cannot read a local dataset file.") from None
    if len(raw) > limit:
        raise click.ClickException("Dataset exceeds 8 MiB.")
    try:
        dataset = ReviewDataset.model_validate_json(raw, strict=True)
    except ValidationError as exc:
        # Field names, values and third-party error messages can contain private text.
        error = exc.errors(include_input=False, include_url=False)[0]
        if not error["loc"] and error["type"] == "value_error":
            raise click.ClickException(error["msg"]) from None
        raise click.ClickException(f"Invalid review dataset ({error['type']}).") from None
    click.echo(json.dumps(dataset.summary(), sort_keys=True))
