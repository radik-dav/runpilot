"""Словарь фактов обзора недели и их значения из тела GET /api/v1/weeks (контракт #1).

Ключ факта однозначно задаёт место в ответе API, поэтому один и тот же пример проверяется
и против HTTP-ответа, и против структурированного результата оркестратора.
"""

import fnmatch
import re
from typing import Any

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
PERIODS = ("current", "previous")
TEMPLATES = ("increase", "decrease")

_TOTAL = re.compile(r"^(current|previous)_m$")
_SESSIONS = re.compile(r"^(current|previous)_sessions$")
_COVERED = re.compile(r"^(current|previous)_covered_days$")
_DAY_LIST = re.compile(r"^(current|previous)_(missing|partial)_days$")
_DELTA = re.compile(r"^(?P<weekday>" + "|".join(WEEKDAYS) + r")_delta_m$")
_SIMPLE = {
    "change_m": ("comparison", "change_m"),
    "change_percent": ("comparison", "change_percent"),
    "unavailable_reasons": ("comparison", "unavailable_reasons"),
}
_EVIDENCE_KEYS = {"current_m": "current.total_m", "previous_m": "previous.total_m", "change_m": "comparison.change_m"}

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


def is_fact_key(key: str) -> bool:
    return bool(
        _TOTAL.match(key) or _SESSIONS.match(key) or _COVERED.match(key) or _DAY_LIST.match(key) or _DELTA.match(key) or key in _SIMPLE
    )


def fact_value(key: str, body: dict) -> Any:
    """Каноническое значение факта из тела ответа; None — факт не опубликован и не может звучать в ответе."""
    matched = _TOTAL.match(key) or _SESSIONS.match(key) or _COVERED.match(key)
    if matched:
        field = {"m": "total_m", "sessions": "sessions", "covered_days": "covered_days"}[key[len(matched.group(1)) + 1:]]
        return body["weeks"][matched.group(1)][field]
    matched = _DAY_LIST.match(key)
    if matched:
        return [day["date"] for day in body["weeks"][matched.group(1)]["days"] if day["state"] == matched.group(2)]
    matched = _DELTA.match(key)
    if matched:
        index = WEEKDAYS.index(matched["weekday"])
        current = body["weeks"]["current"]["days"][index]["distance_m"]
        previous = body["weeks"]["previous"]["days"][index]["distance_m"]
        return None if current is None or previous is None else current - previous
    if key in _SIMPLE:
        node = body
        for part in _SIMPLE[key]:
            node = node[part]
        return node
    raise KeyError(f"Неизвестный ключ факта {key!r}")


def evidence_key(key: str, body: dict) -> str | None:
    """Ключ объекта evidence контракта, подтверждающий факт; None — у факта нет ссылок на занятия."""
    if key in _EVIDENCE_KEYS:
        return _EVIDENCE_KEYS[key]
    matched = _DELTA.match(key)
    if matched:
        date = body["weeks"]["current"]["days"][WEEKDAYS.index(matched["weekday"])]["date"]
        return f"days.{date}.change_m"
    return None


def fact_of_evidence(api_key: str, body: dict) -> str | None:
    """Обратное соответствие: ключ объекта evidence контракта → ключ факта словаря."""
    return next((key for key in VOCABULARY if evidence_key(key, body) == api_key), None)


def true_links(key: str, body: dict) -> list[str] | None:
    """Подтверждающие занятия факта по контракту; None — контракт ссылок для факта не задаёт."""
    api_key = evidence_key(key, body)
    if api_key is None or api_key not in body["evidence"]:
        return None
    return list(body["evidence"][api_key])


def own_activity_ids(body: dict) -> set[str]:
    return {act["id"] for period in PERIODS for act in body["weeks"][period]["activities"]}


def direction(change_m) -> str | None:
    if change_m is None or change_m == 0:
        return None
    return "increase" if change_m > 0 else "decrease"


def matches(pattern: str, key: str) -> bool:
    return key == pattern or fnmatch.fnmatchcase(key, pattern)


def check_plan(plan: dict, catalogue: dict, body: dict | None) -> list[str]:
    """Эталонная проверка плана Narrator теми же правилами, что у Critic; пусто — accepted.

    catalogue — опубликованные факты (ключ → значение), без фактов со значением None.
    """
    codes: set[str] = set()
    for key in plan["fact_keys"]:
        if key not in catalogue:
            codes.add("unknown_fact_key")
    expected = direction(catalogue.get("change_m"))
    if expected and plan["template"] != expected:
        codes.add("wrong_direction")
    own = own_activity_ids(body) if body else set()
    for key, ids in plan.get("evidence", {}).items():
        if own and not set(ids) <= own:
            codes.add("foreign_link")
        truth = true_links(key, body) if body else None
        if truth is not None and set(ids) != set(truth):
            codes.add("evidence_mismatch")
    return sorted(codes)
