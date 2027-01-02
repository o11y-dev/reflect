"""Source-bound History contracts. Retrieved text never grants instruction authority."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

TICKET = re.compile(r'(?<![\w-])[A-Z][A-Z0-9_]{1,15}-[1-9]\d{0,9}(?![\w-])')


class StaleRevision(ValueError):
    """The cited transcript changed; search again before using its ordinals."""


class PolicyChanged(ValueError):
    """Displayed History permissions changed before their edit was submitted."""


@dataclass(frozen=True, slots=True)
class HistoryPolicy:
    workspace: str
    include_content: bool = False
    include_tools: bool = False
    retention_days: int = 90
    epoch: str = ""


@dataclass(frozen=True, slots=True)
class HistorySource:
    agent: str
    native_id: str
    path: Path
    workspace: str
    parent_id: str = ""
    title: str = ""
    started_at: str | None = None
    updated_at: str | None = None

    def __post_init__(self):
        if not self.native_id or len(self.native_id.encode()) > 512 or not self.agent or len(self.agent) > 64:
            raise ValueError('Invalid native session identity')
        for name in ('started_at', 'updated_at'):
            object.__setattr__(self, name, native_timestamp(getattr(self, name)))

    @property
    def id(self) -> str:
        return f"{self.agent}:{self.native_id}"

    @property
    def link(self) -> str:
        return f"/?tab=sessions&history_session={quote(self.id, safe='')}&history_workspace={quote(self.workspace, safe='')}"


@dataclass(frozen=True, slots=True)
class HistoryMessage:
    ordinal: int
    role: str
    content: str
    timestamp: str | None = None
    kind: str = "message"
    tool_name: str = ""
    tool_use_id: str = ""
    truncated: bool = False

    def __post_init__(self):
        object.__setattr__(self, 'timestamp', native_timestamp(self.timestamp))


@dataclass(frozen=True, slots=True)
class HistoryFilters:
    agent: str | None = None
    since: str | None = None
    until: str | None = None
    role: str | None = None
    tool: str | None = None
    parent_id: str | None = None
    session_id: str | None = None

    def __post_init__(self):
        for field in ('since', 'until'):
            value = getattr(self, field)
            if value is not None:
                try:
                    stamp = datetime.fromisoformat(value)
                    if stamp.tzinfo is None:
                        stamp = stamp.replace(tzinfo=UTC)
                    object.__setattr__(self, field, stamp.astimezone(UTC).isoformat())
                except (TypeError, ValueError) as exc:
                    raise ValueError('Date filters require ISO dates or timestamps') from exc


def native_timestamp(value):
    if not isinstance(value, str) or len(value) > 100:
        return None
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.astimezone(UTC).isoformat() if stamp.tzinfo else None
    except ValueError:
        return None
