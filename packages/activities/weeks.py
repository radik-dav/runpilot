"""Сравнение двух календарных недель по контракту `docs/contracts/weeks.md`.

Чистый расчёт на нормализованных занятиях: стандартная библиотека, метры и секунды,
без округления и обращений к сети.
"""

from collections.abc import Mapping, Sequence
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

SCHEMA_VERSION = "1.0"
SPORTS: tuple[str, ...] = ("run", "bike")
GAP_REASON = "sync_gap"
UNAVAILABLE_REASONS: tuple[str, ...] = ("incomplete_coverage", "unknown_distance")

DAYS_IN_WEEK = 7

_WEEK_MESSAGE = "Параметр week должен быть понедельником в формате YYYY-MM-DD"
_SPORT_MESSAGE = "Поддерживаются только виды спорта run и bike"
_MIDNIGHT = time(0, 0)

_Activity = Mapping[str, object]
_DayActivities = list[tuple[datetime, str, _Activity]]
_Interval = tuple[datetime, datetime]


class InvalidInputError(ValueError):
    """Недопустимый вход расчёта; `field` и `reason` повторяют поля ошибки контракта."""

    def __init__(self, field: str, value: object, message: str, reason: str | None = None) -> None:
        super().__init__(message)
        self.field = field
        self.value = value
        self.reason = reason


def compare_weeks(
    *,
    source: str,
    sport: str,
    week: str,
    profile: Mapping[str, object],
    as_of: str,
    coverage: Sequence[Mapping[str, object]],
    activities: Sequence[Mapping[str, object]],
) -> dict[str, object]:
    """Возвращает тело ответа `GET /api/v1/weeks` или вызывает `InvalidInputError`.

    `source`, `sport` и `week` — параметры запроса; `profile`, `as_of`, `coverage`
    и `activities` — поля `input` фикстур `docs/contracts/fixtures/weeks/`.
    """
    monday = _parse_monday(week)
    if sport not in SPORTS:
        raise InvalidInputError("sport", sport, _SPORT_MESSAGE)
    tz = _load_zone(profile["timezone"])
    as_of_moment = _parse_instant(as_of, "as_of")
    intervals = sorted(
        (_parse_instant(item["from"], "coverage.from"), _parse_instant(item["until"], "coverage.until"))
        for item in coverage
        if item["status"] == "complete"
    )

    previous_monday = monday - timedelta(days=DAYS_IN_WEEK)
    slots: list[_DayActivities] = [[] for _ in range(2 * DAYS_IN_WEEK)]
    for activity in activities:
        if activity["source"] != source or activity["sport"] != sport:
            continue
        started_at = _parse_instant(activity["started_at_utc"], "started_at_utc")
        offset = (started_at.astimezone(tz).date() - previous_monday).days
        if 0 <= offset < len(slots):
            slots[offset].append((started_at, activity["id"], activity))
    for slot in slots:
        slot.sort(key=lambda item: (item[0], item[1]))

    previous, previous_reasons = _build_week(previous_monday, slots[:DAYS_IN_WEEK], source, sport, tz, as_of_moment, intervals)
    current, current_reasons = _build_week(monday, slots[DAYS_IN_WEEK:], source, sport, tz, as_of_moment, intervals)

    dynamics_available = (
        current["coverage_status"] == "complete"
        and previous["coverage_status"] == "complete"
        and current["total_m"] is not None
        and previous["total_m"] is not None
    )
    change_m: object = None
    change_percent: object = None
    unavailable_reasons: list[str] = []
    if dynamics_available:
        change_m = current["total_m"] - previous["total_m"]
        if previous["total_m"] > 0:
            change_percent = 100 * change_m / previous["total_m"]
    else:
        found = previous_reasons | current_reasons
        unavailable_reasons = [reason for reason in UNAVAILABLE_REASONS if reason in found]

    evidence: dict[str, list[str]] = {}
    if current["total_m"] is not None:
        evidence["current.total_m"] = [activity["id"] for activity in current["activities"]]
    if previous["total_m"] is not None:
        evidence["previous.total_m"] = [activity["id"] for activity in previous["activities"]]
    if dynamics_available:
        evidence["comparison.change_m"] = evidence["previous.total_m"] + evidence["current.total_m"]
        for previous_day, current_day in zip(previous["days"], current["days"], strict=True):
            day_ids = previous_day["activity_ids"] + current_day["activity_ids"]
            if day_ids:
                evidence[f"days.{current_day['date']}.change_m"] = day_ids

    return {
        "schema_version": SCHEMA_VERSION,
        "source": source,
        "sport": sport,
        "timezone": profile["timezone"],
        "as_of": _format_utc(as_of_moment),
        "comparison": {
            "status": "complete" if dynamics_available else "incomplete",
            "dynamics_available": dynamics_available,
            "change_m": change_m,
            "change_percent": change_percent,
            "unavailable_reasons": unavailable_reasons,
        },
        "weeks": {"current": current, "previous": previous},
        "evidence": evidence,
    }


def _parse_monday(week: str) -> date:
    try:
        parsed = date.fromisoformat(week)
    except ValueError as exc:
        raise InvalidInputError("week", week, _WEEK_MESSAGE, "invalid_format") from exc
    if parsed.isoformat() != week:
        raise InvalidInputError("week", week, _WEEK_MESSAGE, "invalid_format")
    if parsed.weekday() != 0:
        raise InvalidInputError("week", week, _WEEK_MESSAGE, "not_monday")
    return parsed


def _load_zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise InvalidInputError("timezone", name, "Зона профиля должна быть валидной зоной IANA") from exc


def _parse_instant(value: str, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise InvalidInputError(field, value, f"Поле {field} должно быть меткой времени ISO 8601") from exc
    if parsed.utcoffset() is None:
        raise InvalidInputError(field, value, f"Поле {field} должно содержать часовой пояс")
    return parsed


def _format_utc(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _known_total(values: Sequence[object]) -> object:
    return None if any(value is None for value in values) else sum(values)


def _day_gaps(
    day_start: datetime,
    day_end: datetime,
    as_of: datetime,
    intervals: Sequence[_Interval],
) -> list[_Interval]:
    """Непокрытые части суток; подтверждённым считается только время до `as_of`."""
    if as_of <= day_start:
        return [(day_start, day_end)]
    gaps: list[_Interval] = []
    cursor = day_start
    for start, end in intervals:
        if start >= day_end or cursor >= day_end:
            break
        if start >= end or end <= cursor or start >= as_of:
            continue
        if start > cursor:
            gaps.append((cursor, start))
        cursor = min(end, as_of)
    if cursor < day_end:
        gaps.append((cursor, day_end))
    return gaps


def _build_week(
    monday: date,
    day_slots: Sequence[_DayActivities],
    source: str,
    sport: str,
    tz: ZoneInfo,
    as_of: datetime,
    intervals: Sequence[_Interval],
) -> tuple[dict[str, object], set[str]]:
    days: list[dict[str, object]] = []
    week_activities: list[dict[str, object]] = []
    reasons: set[str] = set()
    covered_days = 0

    for index, acts in enumerate(day_slots):
        day = monday + timedelta(days=index)
        day_start = datetime.combine(day, _MIDNIGHT, tzinfo=tz)
        day_end = datetime.combine(day + timedelta(days=1), _MIDNIGHT, tzinfo=tz)
        gaps = _day_gaps(day_start, day_end, as_of, intervals)
        distances = [activity["distance_m"] for _, _, activity in acts]
        durations = [activity["duration_s"] for _, _, activity in acts]
        known_distance = _known_total(distances)
        known_duration = _known_total(durations)
        if known_distance is None:
            reasons.add("unknown_distance")

        if gaps:
            reasons.add("incomplete_coverage")
            # missing — только когда о сутках неизвестно ничего; известные занятия делают день partial.
            wholly_uncovered = gaps == [(day_start, day_end)]
            state = "missing" if wholly_uncovered and not acts else "partial"
            distance_m = duration_s = None
        else:
            covered_days += 1
            state = "rest" if not acts else "active" if known_distance is not None else "partial"
            distance_m, duration_s = known_distance, known_duration

        for started_at, activity_id, activity in acts:
            week_activities.append({
                "id": activity_id,
                "source": source,
                "sport": sport,
                "started_at": started_at.astimezone(tz).isoformat(),
                "started_at_utc": _format_utc(started_at),
                "distance_m": activity["distance_m"],
                "duration_s": activity["duration_s"],
                "url": f"/api/v1/activities/{activity_id}",
            })
        days.append({
            "date": day.isoformat(),
            "weekday": index + 1,
            "state": state,
            "distance_m": distance_m,
            "duration_s": duration_s,
            "sessions": len(acts),
            "activity_ids": [activity_id for _, activity_id, _ in acts],
            "gaps": [
                {"from": gap_start.astimezone(tz).isoformat(), "until": gap_end.astimezone(tz).isoformat(), "reason": GAP_REASON}
                for gap_start, gap_end in gaps
            ],
        })

    coverage_status = "complete" if covered_days == DAYS_IN_WEEK else "incomplete"
    total_m: object = None
    if coverage_status == "complete" and all(day["state"] in ("rest", "active") for day in days):
        total_m = sum(day["distance_m"] for day in days)
    duration_total: object = None
    if coverage_status == "complete" and all(day["duration_s"] is not None for day in days):
        duration_total = sum(day["duration_s"] for day in days)

    week = {
        "week_start": monday.isoformat(),
        "week_end": (monday + timedelta(days=DAYS_IN_WEEK - 1)).isoformat(),
        "starts_at": datetime.combine(monday, _MIDNIGHT, tzinfo=tz).isoformat(),
        "ends_at": datetime.combine(monday + timedelta(days=DAYS_IN_WEEK), _MIDNIGHT, tzinfo=tz).isoformat(),
        "coverage_status": coverage_status,
        "covered_days": covered_days,
        "total_m": total_m,
        "duration_s": duration_total,
        "sessions": sum(day["sessions"] for day in days),
        "days": days,
        "activities": week_activities,
    }
    return week, reasons
