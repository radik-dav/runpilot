from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal, get_args

Sport = Literal["run", "bike", "other"]
DiagnosticSeverity = Literal["info", "warning", "error"]
Coverage = Literal["complete", "partial"]
SourceErrorCategory = Literal[
    "auth_error",
    "rate_limited",
    "invalid_limit",
    "tool_error",
    "timeout",
    "protocol_error",
    "source_error",
]
SOURCE_ERROR_CATEGORIES: frozenset[str] = frozenset(get_args(SourceErrorCategory))

DEFAULT_START = 0
DEFAULT_LIMIT = 20
MIN_LIMIT = 1
MAX_LIMIT = 50
MAX_PAGES = 20


@dataclass(frozen=True, slots=True)
class NormalizedActivity:
    external_id: str
    started_at: datetime
    sport: Sport
    distance_m: Decimal | None
    duration_s: Decimal | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "external_id": self.external_id,
            "started_at": self.started_at.isoformat().replace("+00:00", "Z"),
            "sport": self.sport,
            "distance_m": float(self.distance_m) if self.distance_m is not None else None,
            "duration_s": float(self.duration_s) if self.duration_s is not None else None,
        }


@dataclass(frozen=True, slots=True)
class Diagnostic:
    code: str
    message: str
    severity: DiagnosticSeverity = "warning"
    page: int | None = None
    start: int | None = None
    limit: int | None = None
    external_id: str | None = None
    field: str | None = None
    category: SourceErrorCategory | None = None

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
        }
        for key in ("page", "start", "limit", "external_id", "field", "category"):
            value = getattr(self, key)
            if value is not None:
                result[key] = value
        return result


@dataclass(frozen=True, slots=True)
class NormalizationOutcome:
    activity: NormalizedActivity | None
    diagnostics: tuple[Diagnostic, ...] = ()
    partial: bool = False


@dataclass(frozen=True, slots=True)
class PageCall:
    page: int
    start: int
    limit: int
    received: int

    def to_dict(self) -> dict[str, int]:
        return {
            "page": self.page,
            "start": self.start,
            "limit": self.limit,
            "received": self.received,
        }


@dataclass(frozen=True, slots=True)
class PageBatch:
    page: int
    start: int
    limit: int
    received: int
    activities: tuple[NormalizedActivity, ...]
    duplicates_skipped: int
    records_skipped: int
    diagnostics: tuple[Diagnostic, ...]
    records_received: int
    next_offset: int
    overlap_skipped: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "page": self.page,
            "start": self.start,
            "limit": self.limit,
            "received": self.received,
            "activities_count": len(self.activities),
            "duplicates_skipped": self.duplicates_skipped,
            "records_skipped": self.records_skipped,
            "diagnostics": [diagnostic.to_dict() for diagnostic in self.diagnostics],
            "records_received": self.records_received,
            "next_offset": self.next_offset,
        }


@dataclass(slots=True)
class TraversalResult:
    activities: list[NormalizedActivity] = field(default_factory=list)
    diagnostics: list[Diagnostic] = field(default_factory=list)
    calls: list[PageCall] = field(default_factory=list)
    partial: bool = False
    records_received: int = 0
    duplicates_skipped: int = 0
    next_offset: int = DEFAULT_START
    coverage_confirmed: bool = True

    @property
    def coverage(self) -> Coverage:
        return "partial" if self.partial else "complete"

    def to_dict(self) -> dict[str, Any]:
        return {
            "coverage": self.coverage,
            "partial": self.partial,
            "coverage_confirmed": self.coverage_confirmed,
            "pages_fetched": len(self.calls),
            "records_received": self.records_received,
            "activities_count": len(self.activities),
            "duplicates_skipped": self.duplicates_skipped,
            "next_offset": self.next_offset,
            "calls": [call.to_dict() for call in self.calls],
            "activities": [activity.to_dict() for activity in self.activities],
            "diagnostics": [diagnostic.to_dict() for diagnostic in self.diagnostics],
        }
