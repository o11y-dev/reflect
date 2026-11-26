"""Select billable Codex observations across native rollouts, response logs and hooks."""
from collections import defaultdict
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CodexUsageRecord:
    key: str | int
    attrs: dict[str, Any]
    completed: float | None

    @property
    def ids(self) -> dict[str, str]:
        ids = {}
        for kind in ("request", "response"):
            value = self.attrs.get(f"gen_ai.{kind}.id")
            if isinstance(value, str) and value:
                # Reflect's file-position ID is stable within a rollout only.
                parts = value.split(":")
                if kind == "request" and len(parts) == 3 and parts[-1] == "usage" and parts[1].isdigit():
                    continue
                ids[kind] = value
        return ids

    @property
    def turn(self):
        return self.attrs.get("gen_ai.client.turn_id") or self.attrs.get("turn.id") or self.attrs.get("turn_id")

    @property
    def signature(self):
        attrs = self.attrs
        buckets = tuple(attrs.get(key) for key in (
            "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens", "gen_ai.usage.cache_read.input_tokens",
        ))
        if None in buckets:
            return None
        return (attrs.get("gen_ai.response.model") or attrs.get("gen_ai.request.model"),
                *buckets, attrs.get("gen_ai.usage.cache_creation.input_tokens") or 0)


class CodexUsageCoverage:
    def __init__(self, records: list[CodexUsageRecord]):
        self.by_id = defaultdict(list)
        self.id_count = defaultdict(int)
        self.by_signature = defaultdict(list)
        self.count = len(records)
        self.all_requests = all(r.attrs.get("reflect.usage.grain") == "request" for r in records)
        self.turns = {r.turn for r in records}
        times = [r.completed for r in records if r.completed is not None]
        self.bounds = (min(times), max(times)) if times and len(times) == len(records) else None
        for record in records:
            for kind, value in record.ids.items():
                self.by_id[kind, value].append(record)
                self.id_count[kind] += 1
            if record.completed is not None and record.signature is not None:
                self.by_signature[record.signature, int(record.completed)].append(record)

    def matches(self, record: CodexUsageRecord) -> list[CodexUsageRecord]:
        ids = record.ids
        identified = {r.key: r for key in ids.items() for r in self.by_id.get(key, ())}
        if identified:
            return list(identified.values())
        when, signature = record.completed, record.signature
        if when is None or signature is None:
            return []
        return [
            other for second in range(int(when) - 1, int(when) + 2)
            for other in self.by_signature.get((signature, second), ())
            if abs(other.completed - when) < 1
            and not any(ids.get(k, value) != value for k, value in other.ids.items())
            and (not record.turn or not other.turn or record.turn == other.turn)
        ]

    def classify(self, record: CodexUsageRecord):
        """Return the exclusion reason and a unique corroborated record, if available."""
        matches = self.matches(record)
        if matches:
            return "matching_request", matches[0] if len(matches) == 1 else None
        grain = record.attrs.get("reflect.usage.grain")
        request = grain == "request" or (grain not in ("interval", "session", "turn") and bool(record.ids))
        if request and self.all_requests:
            if any(self.id_count[kind] == self.count for kind in record.ids):
                return None, None
            if None not in self.turns and record.turn and record.turn not in self.turns:
                return None, None
        # Cumulative or interval usage can include completions earlier than its timestamp.
        if request and self.bounds and record.completed is not None:
            first, last = self.bounds
            if record.completed > last + 1 or (self.all_requests and record.completed < first - 1):
                return None, None
        return "unresolved_overlap", None


def select_codex_usage(
    sources: Mapping[str, list[CodexUsageRecord]],
) -> Iterator[tuple[CodexUsageRecord, str | None, dict]]:
    """Keep each source's own observations; compare only across sources in precedence order."""
    priority = {"native_session": 0, "native_otlp_log": 1}
    # A retained log can be read again after an upgrade or segment rotation.
    # Only collapse an old/non-stable row when the stable log observation
    # has identical completion, model and usage (or the same provider ID).
    logs = sources.get("native_otlp_log", [])
    stable_logs = CodexUsageCoverage([r for r in logs if r.attrs.get("reflect.usage.codex_log_enrichment")])
    coverage = []
    corroboration = defaultdict(lambda: defaultdict(set))
    selected = []
    for origin in sorted(sources, key=lambda key: (priority.get(key, 2), str(key))):
        accepted = []
        for record in sources[origin]:
            legacy_log = origin == "native_otlp_log" and not record.attrs.get("reflect.usage.codex_log_enrichment")
            if legacy_log and any(other.completed == record.completed for other in stable_logs.matches(record)):
                yield record, "matching_request", {}
                continue
            reason = None
            for source in coverage:
                reason, match = source.classify(record)
                if reason:
                    if match is not None:
                        for key, value in record.attrs.items():
                            if value is None or match.attrs.get(key) is not None:
                                continue
                            observed_tier = key == "gen_ai.response.service_tier" and isinstance(value, str)
                            token = key.startswith("gen_ai.usage.") and type(value) is int and value >= 0
                            if key == "gen_ai.usage.input_tokens" and record.attrs.get("reflect.usage.input_semantics") != "uncached":
                                token = False
                            if observed_tier or token:
                                corroboration[match.key][key].add(value)
                    break
            if reason:
                yield record, reason, {}
            else:
                accepted.append(record)
        if accepted:
            selected.extend(accepted)
            coverage.append(CodexUsageCoverage(accepted))
    for record in selected:
        fields = {}
        for key, values in corroboration[record.key].items():
            if len(values) == 1:
                fields[key] = next(iter(values))
            elif key == "gen_ai.response.service_tier":
                fields[key] = "ambiguous"
        yield record, None, fields
