"""Источники данных текущего профиля. Демо-источник встроен: синтетические недели
и занятия берутся из фикстур контракта, учётные записи, сеть и ключи не нужны."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from packages.activities.weeks import compare_weeks
from packages.storage.models import Activity, CoverageInterval, Source, Sync
from packages.storage.repository import Repository

from apps.api.errors import ApiError, invalid_source, source_not_found, source_unavailable

DEMO_SOURCE = "demo"
DEMO_EXAMPLE_WEEK = date(2026, 12, 7)
SUPPORTED_PROVIDERS = frozenset({"garmin"})
DEMO_PROFILE = {"user_id": "demo-user", "timezone": "Europe/Moscow"}
FIXTURES_DIR = Path(__file__).resolve().parents[2] / "docs" / "contracts" / "fixtures" / "weeks"


@dataclass(frozen=True)
class WeekData:
    """Подтверждённое покрытие и нормализованные занятия — вход расчёта одной недели."""

    coverage: list[dict]
    activities: list[dict]


class DemoSource:
    """Синтетическая история профиля `demo-user`: по одной фикстуре на запрос (спорт, неделя).

    Фикстуры другого профиля источнику не принадлежат и не отдаются.
    """

    def __init__(self, fixtures: list[dict]) -> None:
        self._weeks = {(item["request"]["sport"], item["request"]["week"]): item["input"] for item in fixtures}
        self._week_of = {
            activity["id"]: (item["request"]["sport"], item["request"]["week"])
            for item in fixtures
            for activity in item["input"]["activities"]
        }

    @classmethod
    def from_contract(cls) -> "DemoSource":
        fixtures = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(FIXTURES_DIR.glob("*.json"))]
        return cls([
            item
            for item in fixtures
            if item["request"]["source"] == DEMO_SOURCE and item["input"]["profile"] == DEMO_PROFILE
        ])

    def week(self, sport: str, week: str) -> WeekData:
        """Неделя без фикстуры не имеет ни подтверждённого покрытия, ни занятий."""
        item = self._weeks.get((sport, week), {})
        return WeekData(item.get("coverage", []), item.get("activities", []))

    def activity(self, activity_id: str, as_of: str) -> dict | None:
        """Карточка занятия — элемент `weeks.*.activities` ответа его недели."""
        owner = self._week_of.get(activity_id)
        if owner is None:
            return None
        data = self.week(*owner)
        body = compare_weeks(
            source=DEMO_SOURCE, sport=owner[0], week=owner[1], profile=DEMO_PROFILE,
            as_of=as_of, coverage=data.coverage, activities=data.activities,
        )
        return next(
            activity
            for role in ("current", "previous")
            for activity in body["weeks"][role]["activities"]
            if activity["id"] == activity_id
        )


def source_problem(source: str) -> ApiError | None:
    """Проверка ключа источника без обращения к хранилищу: `None` — демо или поддерживаемый провайдер."""
    if not source.strip():
        return invalid_source(source)
    if source != DEMO_SOURCE and source not in SUPPORTED_PROVIDERS:
        return source_not_found(source)
    return None


def format_utc(moment: datetime) -> str:
    """Метка контракта `YYYY-MM-DDTHH:MM:SSZ` в UTC с точностью до секунд."""
    return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sync_resource(sync: Sync, provider: str) -> dict:
    coverage = None
    if sync.coverage_confirmed and sync.covered_from is not None and sync.covered_until is not None:
        coverage = {"from": format_utc(sync.covered_from), "until": format_utc(sync.covered_until)}
    return {
        "id": str(sync.id),
        "source": provider,
        "state": sync.state,
        "started_at": format_utc(sync.started_at),
        "finished_at": None if sync.finished_at is None else format_utc(sync.finished_at),
        "offset": sync.offset_count,
        "received": sync.records_received,
        "saved": sync.records_saved,
        "skipped_duplicate": sync.duplicates_skipped + sync.in_page_duplicates,
        "skipped_invalid": sync.records_skipped,
        "coverage": coverage,
        "error_code": sync.error_code,
        "diagnostics": list(sync.diagnostics),
    }


def source_resource(
    source: Source, *, provider: str, last_sync: Sync | None, coverage: Sequence[CoverageInterval]
) -> dict:
    return {
        "id": provider,
        "state": source.state,
        "last_success_at": None if source.last_success_at is None else format_utc(source.last_success_at),
        "coverage": [
            {"from": format_utc(item.covered_from), "until": format_utc(item.covered_until)}
            for item in coverage
        ],
        "last_sync": None if last_sync is None else sync_resource(last_sync, provider),
    }


def metric_number(value: Decimal | None) -> int | float | None:
    if value is None:
        return None
    return int(value) if value == value.to_integral_value() else float(value)


def weeks_snapshot(
    repo: Repository, source: Source, *, provider: str, starts_at: datetime, ends_at: datetime
) -> tuple[list[dict], list[dict]]:
    """Вход `compare_weeks` по сохранённому снимку: подтверждённое покрытие и занятия окна в UTC."""
    coverage = [
        {"from": format_utc(item.covered_from), "until": format_utc(item.covered_until), "status": "complete"}
        for item in repo.confirmed_coverage(source.id)
    ]
    activities = [
        {
            "id": str(item.id),
            "source": provider,
            "sport": item.sport,
            "started_at_utc": format_utc(item.started_at),
            "distance_m": metric_number(item.distance_m),
            "duration_s": metric_number(item.duration_s),
        }
        for item in repo.activities_in_window(source.id, starts_at=starts_at, ends_at=ends_at)
    ]
    return coverage, activities


demo = DemoSource.from_contract()
