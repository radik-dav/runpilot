"""Источники данных текущего профиля. Демо-источник встроен: синтетические недели
и занятия берутся из фикстур контракта, учётные записи, сеть и ключи не нужны."""

import json
from dataclasses import dataclass
from pathlib import Path

from packages.activities.weeks import compare_weeks

from apps.api.errors import ApiError, invalid_source, source_not_found, source_unavailable

DEMO_SOURCE = "demo"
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
        return cls([item for item in fixtures if item["request"]["source"] == DEMO_SOURCE and item["input"]["profile"] == DEMO_PROFILE])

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
    """Первая проблема источника по контракту; `None` — доступен источник демо.

    Данные реального источника демонстрационными не подменяются.
    """
    if not source.strip():
        return invalid_source(source)
    if source == "garmin":
        return source_unavailable(source)
    if source != DEMO_SOURCE:
        return source_not_found(source)
    return None


demo = DemoSource.from_contract()
