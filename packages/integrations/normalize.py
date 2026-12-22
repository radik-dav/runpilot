from collections.abc import Mapping
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .models import Diagnostic, NormalizationOutcome, NormalizedActivity, Sport

_METRIC_QUANTUM = Decimal("0.01")
_METRIC_UPPER_BOUND = Decimal("10000000000")

_RUN_TYPE_KEYS = frozenset({
    "running",
    "trail_running",
    "treadmill_running",
    "track_running",
    "street_running",
    "indoor_running",
    "virtual_run",
    "ultra_run",
})

_BIKE_TYPE_KEYS = frozenset({
    "cycling",
    "road_biking",
    "mountain_biking",
    "gravel_cycling",
    "indoor_cycling",
    "stationary_biking",
    "virtual_ride",
    "e_biking",
    "e_mountain_biking",
    "cyclocross",
    "bmx",
    "recumbent_cycling",
    "handcycling",
    "track_cycling",
})


class MissingUtcTimeError(ValueError):
    pass


class InvalidUtcTimeError(ValueError):
    pass


def _field(raw: Mapping[str, Any], camel: str, snake: str) -> Any:
    value = raw.get(camel)
    if value is not None:
        return value
    return raw.get(snake)


def extract_external_id(raw: Mapping[str, Any]) -> str | None:
    value = _field(raw, "activityId", "activity_id")
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value) if value >= 0 else None
    if isinstance(value, str):
        text = value.strip()
        if text.isascii() and text.isdigit():
            return str(int(text))
    return None


def normalize_sport(raw: Mapping[str, Any]) -> Sport:
    activity_type = _field(raw, "activityType", "activity_type")
    type_key: Any = None
    if isinstance(activity_type, Mapping):
        type_key = _field(activity_type, "typeKey", "type_key")
    elif isinstance(activity_type, str):
        type_key = activity_type
    if not isinstance(type_key, str):
        return "other"
    key = type_key.strip().lower()
    if key in _RUN_TYPE_KEYS:
        return "run"
    if key in _BIKE_TYPE_KEYS:
        return "bike"
    return "other"


def _parse_started_at_utc(
    raw: Mapping[str, Any], fallback_timezone: str | None
) -> tuple[datetime, bool]:
    """Возвращает время старта в UTC и признак того, что применена зона профиля."""
    value = _field(raw, "startTimeGmt", "start_time_gmt")
    if value is None or (isinstance(value, str) and not value.strip()):
        if fallback_timezone is None:
            raise MissingUtcTimeError(
                "Нет startTimeGmt: местное время без надёжной зоны не преобразуется в UTC"
            )
        local_value = _field(raw, "startTimeLocal", "start_time_local")
        if not isinstance(local_value, str) or not local_value.strip():
            raise MissingUtcTimeError("Нет ни startTimeGmt, ни пригодного startTimeLocal")
        try:
            zone = ZoneInfo(fallback_timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise InvalidUtcTimeError(f"Неизвестная зона профиля {fallback_timezone!r}") from exc
        try:
            local_parsed = datetime.fromisoformat(local_value.strip())
        except ValueError as exc:
            raise InvalidUtcTimeError("startTimeLocal не является корректным ISO 8601") from exc
        if local_parsed.tzinfo is not None:
            return local_parsed.astimezone(timezone.utc), False
        return local_parsed.replace(tzinfo=zone).astimezone(timezone.utc), True
    if not isinstance(value, str):
        raise InvalidUtcTimeError("startTimeGmt должен быть строкой ISO 8601")
    text = value.strip()
    if "T" not in text and " " not in text:
        raise InvalidUtcTimeError("startTimeGmt не содержит времени суток")
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise InvalidUtcTimeError("startTimeGmt не является корректным ISO 8601") from exc
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc), False
    return parsed.astimezone(timezone.utc), False


def parse_started_at_utc(raw: Mapping[str, Any], *, fallback_timezone: str | None = None) -> datetime:
    return _parse_started_at_utc(raw, fallback_timezone)[0]


def _normalize_metric(value: Any) -> tuple[Decimal | None, bool]:
    if value is None:
        return None, False
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return None, True
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None, True
    if not number.is_finite() or number < 0 or number >= _METRIC_UPPER_BOUND:
        return None, True
    quantized = number.quantize(_METRIC_QUANTUM, rounding=ROUND_HALF_UP)
    if quantized == 0:
        quantized = Decimal("0.00")
    return quantized, False


def normalize_activity(
    raw: Mapping[str, Any],
    *,
    page: int | None = None,
    fallback_timezone: str | None = None,
) -> NormalizationOutcome:
    external_id = extract_external_id(raw)
    if external_id is None:
        return NormalizationOutcome(
            activity=None,
            diagnostics=(
                Diagnostic(
                    code="INVALID_ACTIVITY_ID",
                    message="Запись пропущена: activityId отсутствует или не является неотрицательным целым",
                    severity="error",
                    page=page,
                    field="activityId",
                ),
            ),
            partial=True,
        )

    try:
        started_at, assumed_local = _parse_started_at_utc(raw, fallback_timezone)
    except MissingUtcTimeError as exc:
        return NormalizationOutcome(
            activity=None,
            diagnostics=(
                Diagnostic(
                    code="MISSING_UTC_TIME",
                    message=str(exc),
                    severity="error",
                    page=page,
                    external_id=external_id,
                    field="startTimeGmt",
                ),
            ),
            partial=True,
        )
    except InvalidUtcTimeError as exc:
        return NormalizationOutcome(
            activity=None,
            diagnostics=(
                Diagnostic(
                    code="INVALID_UTC_TIME",
                    message=str(exc),
                    severity="error",
                    page=page,
                    external_id=external_id,
                    field="startTimeGmt",
                ),
            ),
            partial=True,
        )

    diagnostics: list[Diagnostic] = []
    if assumed_local:
        diagnostics.append(
            Diagnostic(
                code="LOCAL_TIME_ASSUMED",
                message=(
                    f"startTimeGmt отсутствует: startTimeLocal интерпретировано "
                    f"в зоне профиля {fallback_timezone}"
                ),
                severity="warning",
                page=page,
                external_id=external_id,
                field="startTimeLocal",
            )
        )
    distance_m, invalid_distance = _normalize_metric(_field(raw, "distance", "distance"))
    duration_s, invalid_duration = _normalize_metric(_field(raw, "duration", "duration"))
    if invalid_distance:
        diagnostics.append(
            Diagnostic(
                code="INVALID_METRIC",
                message="distance заменена на NULL: значение не является неотрицательным numeric(12,2)",
                page=page,
                external_id=external_id,
                field="distance",
            )
        )
    if invalid_duration:
        diagnostics.append(
            Diagnostic(
                code="INVALID_METRIC",
                message="duration заменена на NULL: значение не является неотрицательным numeric(12,2)",
                page=page,
                external_id=external_id,
                field="duration",
            )
        )

    return NormalizationOutcome(
        activity=NormalizedActivity(
            external_id=external_id,
            started_at=started_at,
            sport=normalize_sport(raw),
            distance_m=distance_m,
            duration_s=duration_s,
        ),
        diagnostics=tuple(diagnostics),
        partial=bool(diagnostics),
    )
