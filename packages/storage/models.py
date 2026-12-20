"""Записи хранилища: метрики — Decimal, моменты — datetime с зоной (UTC), идентификаторы — UUID."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

Sport = Literal["run", "bike", "other"]
SourceState = Literal["active", "disconnected"]
SyncState = Literal["running", "complete", "partial", "failed", "interrupted"]
RunState = Literal[
    "queued", "running", "needs_input", "completed", "partial", "failed", "cancelled", "interrupted"
]
RunOutcome = Literal["answer", "gaps", "clarification", "rejected", "unavailable"]
RunEventKind = Literal["started", "step", "warning", "result", "done"]
FeedbackReason = Literal["wrong_number", "missing_activity", "unclear_explanation"]

SPORTS: tuple[str, ...] = ("run", "bike", "other")
FINISHED_SYNC_STATES: tuple[str, ...] = ("complete", "partial", "failed", "interrupted")
SUCCESSFUL_SYNC_STATES: tuple[str, ...] = ("complete", "partial")
RUN_STATES: tuple[str, ...] = (
    "queued", "running", "needs_input", "completed", "partial", "failed", "cancelled", "interrupted"
)
ACTIVE_RUN_STATES: tuple[str, ...] = ("queued", "running")
RUN_OUTCOMES: tuple[str, ...] = ("answer", "gaps", "clarification", "rejected", "unavailable")
RUN_EVENT_KINDS: tuple[str, ...] = ("started", "step", "warning", "result", "done")
FEEDBACK_REASONS: tuple[str, ...] = ("wrong_number", "missing_activity", "unclear_explanation")
ERROR_SOURCE_DISCONNECTED = "source_disconnected"
ERROR_PROCESS_RESTARTED = "process_restarted"

LOCAL_USER_ID = UUID("00000000-0000-4000-8000-000000000001")
LOCAL_ACCOUNT_REF = "local"
LOCAL_LOCALE = "ru"


@dataclass(frozen=True, slots=True)
class User:
    id: UUID
    timezone: str
    locale: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Source:
    id: UUID
    provider: str
    account_ref: str
    state: SourceState
    last_success_at: datetime | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Sync:
    id: UUID
    source_id: UUID
    state: SyncState
    started_at: datetime
    finished_at: datetime | None
    offset_count: int
    records_received: int
    records_saved: int
    duplicates_skipped: int
    in_page_duplicates: int
    records_skipped: int
    covered_from: datetime | None
    covered_until: datetime | None
    coverage_confirmed: bool
    error_code: str | None
    diagnostics: list[dict[str, Any]]


@dataclass(frozen=True, slots=True)
class Activity:
    id: UUID
    source_id: UUID
    external_id: str
    started_at: datetime
    sport: Sport
    distance_m: Decimal | None
    duration_s: Decimal | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class ActivityRecord:
    """Занятие на входе записи страницы; подходит и `NormalizedActivity` из `packages.integrations`."""

    external_id: str
    started_at: datetime
    sport: str
    distance_m: Decimal | None
    duration_s: Decimal | None


@dataclass(frozen=True, slots=True)
class CoverageInterval:
    covered_from: datetime
    covered_until: datetime


@dataclass(frozen=True, slots=True)
class Run:
    """Запуск объяснения недели; `metrics` — объект, `snapshot`/`result` допускают NULL."""

    id: UUID
    source_id: UUID | None
    source_key: str
    sport: str | None
    week_start: date | None
    timezone: str
    state: RunState
    outcome: RunOutcome | None
    question: str | None
    snapshot: dict[str, Any] | None
    result: dict[str, Any] | None
    model: str | None
    template_version: str | None
    error_code: str | None
    clarification: dict[str, Any] | None
    metrics: dict[str, Any]
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


@dataclass(frozen=True, slots=True)
class RunEvent:
    """Событие журнала запуска; `seq` монотонно растёт в пределах запуска."""

    run_id: UUID
    seq: int
    kind: RunEventKind
    payload: dict[str, Any]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class RunFeedback:
    """Оценка ответа: одна на запуск, повторная оценка заменяет прежнюю."""

    run_id: UUID
    helpful: bool
    reason: FeedbackReason | None
    updated_at: datetime
