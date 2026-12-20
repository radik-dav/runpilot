"""Записи хранилища: метрики — Decimal, моменты — datetime с зоной (UTC), идентификаторы — UUID."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

Sport = Literal["run", "bike", "other"]
SourceState = Literal["active", "disconnected"]
SyncState = Literal["running", "complete", "partial", "failed", "interrupted"]

SPORTS: tuple[str, ...] = ("run", "bike", "other")
FINISHED_SYNC_STATES: tuple[str, ...] = ("complete", "partial", "failed", "interrupted")
SUCCESSFUL_SYNC_STATES: tuple[str, ...] = ("complete", "partial")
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
