"""Словарь фактов недельного обзора и детерминированный каталог по снимку `compare_weeks`.

Ключ факта однозначно задаёт место в теле ответа `GET /api/v1/weeks` (контракт #1),
как в `evals/facts.py`. Продакшен-код не импортирует `evals`: каталог строится только
из снимка, без обращений к модели, базе и сети.
"""

from collections.abc import Mapping
from dataclasses import dataclass

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
PERIODS = ("current", "previous")
TEMPLATES = ("increase", "decrease")
TEMPLATE_VERSION = "weekly-overview@1"

VOCABULARY = (
    "current_m",
    "previous_m",
    "change_m",
    "change_percent",
    "current_sessions",
    "previous_sessions",
    "current_covered_days",
    "previous_covered_days",
    "current_missing_days",
    "previous_missing_days",
    "current_partial_days",
    "previous_partial_days",
    "unavailable_reasons",
    *(f"{weekday}_delta_m" for weekday in WEEKDAYS),
)

# Факты, без которых ответ не считается полным, если они есть в каталоге.
REQUIRED_ANSWER_FACTS = ("current_m", "previous_m", "change_m")

_EVIDENCE_KEYS = {
    "current_m": "current.total_m",
    "previous_m": "previous.total_m",
    "change_m": "comparison.change_m",
}


@dataclass(frozen=True)
class Catalogue:
    """Опубликованные факты и подтверждения снимка без обращений к модели."""

    source: str
    facts: dict[str, object]
    evidence: dict[str, list[str]]
    own_activity_ids: frozenset[str]
    activity_sources: dict[str, str]
    dynamics_available: bool


def _day_dates(week: Mapping[str, object], state: str) -> list[str]:
    return [day["date"] for day in week["days"] if day["state"] == state]


def build_catalog(body: Mapping[str, object]) -> Catalogue:
    """Возвращает каталог фактов, подтверждений и занятий из тела `compare_weeks`.

    В `facts` входят только факты со значением, отличным от `None`; в `evidence` — только
    непустые списки занятий. При `dynamics_available=False` факты `change_m`, `change_percent`
    и вклады дней не публикуются, а даты пропусков и `unavailable_reasons` остаются для
    исхода `gaps`.
    """
    source = body["source"]
    comparison = body["comparison"]
    dynamics_available = bool(comparison["dynamics_available"])

    facts: dict[str, object] = {}
    own_activity_ids: set[str] = set()
    activity_sources: dict[str, str] = {}

    for period in PERIODS:
        week = body["weeks"][period]
        total_m = week["total_m"]
        if total_m is not None:
            facts[f"{period}_m"] = total_m
        facts[f"{period}_sessions"] = week["sessions"]
        facts[f"{period}_covered_days"] = week["covered_days"]
        facts[f"{period}_missing_days"] = _day_dates(week, "missing")
        facts[f"{period}_partial_days"] = _day_dates(week, "partial")
        for activity in week["activities"]:
            own_activity_ids.add(activity["id"])
            activity_sources[activity["id"]] = activity["source"]

    facts["unavailable_reasons"] = list(comparison["unavailable_reasons"])

    evidence: dict[str, list[str]] = {}
    raw_evidence = body.get("evidence", {})

    def link(fact_key: str, api_key: str) -> None:
        ids = raw_evidence.get(api_key)
        if fact_key in facts and ids:
            evidence[fact_key] = list(ids)

    link("current_m", "current.total_m")
    link("previous_m", "previous.total_m")

    if dynamics_available:
        change_m = comparison["change_m"]
        if change_m is not None:
            facts["change_m"] = change_m
        change_percent = comparison["change_percent"]
        if change_percent is not None:
            facts["change_percent"] = change_percent
        link("change_m", "comparison.change_m")

        current_days = body["weeks"]["current"]["days"]
        previous_days = body["weeks"]["previous"]["days"]
        for index, weekday in enumerate(WEEKDAYS):
            current_distance = current_days[index]["distance_m"]
            previous_distance = previous_days[index]["distance_m"]
            if current_distance is not None and previous_distance is not None:
                facts[f"{weekday}_delta_m"] = current_distance - previous_distance
            api_key = f"days.{current_days[index]['date']}.change_m"
            ids = raw_evidence.get(api_key)
            if ids:
                evidence[f"{weekday}_delta_m"] = list(ids)

    return Catalogue(
        source=source,
        facts=facts,
        evidence=evidence,
        own_activity_ids=frozenset(own_activity_ids),
        activity_sources=activity_sources,
        dynamics_available=dynamics_available,
    )


def direction(change_m: object) -> str | None:
    """Направление изменения: `increase`, `decrease` или `None` при отсутствии динамики."""
    if change_m is None or change_m == 0:
        return None
    return "increase" if change_m > 0 else "decrease"
