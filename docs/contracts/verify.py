"""Проверка контрактов и синтетических фикстур.

GET /api/v1/weeks (RP-01, issue #1) и управление источником с импортом истории
(RP-07, issue #8): схемы, инварианты и независимый пересчёт каждого ответа.
"""

import json
import math
import re
import sys
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

CONTRACTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = CONTRACTS_DIR.parents[1]
sys.path.insert(0, str(REPO_ROOT))

from packages.activities.demo import WEEKS  # noqa: E402

FORBIDDEN_KEYS = {"lat", "latitude", "lon", "lng", "longitude", "token", "access_token", "refresh_token", "password", "secret", "authorization"}

# --- Контракт управления источником и импортом (sources.md) ---

SYNC_STATES = ("running", "complete", "partial", "failed", "interrupted")
SUCCESSFUL_SYNC_STATES = ("complete", "partial")
SOURCE_STATES = ("active", "disconnected")
SOURCE_FAILURE_CODES = ("auth_error", "rate_limited", "invalid_limit", "tool_error", "timeout", "protocol_error", "source_error")
INTERRUPTION_CODES = ("source_disconnected", "process_restarted")
# Диагностики в порядке следования внутри одной страницы.
DIAGNOSTIC_CODES = (
    "page_repeated",
    "page_overlap",
    "duplicate_record",
    "invalid_record",
    "local_time_assumed",
    "invalid_metric",
    "page_limit_reached",
)
# Повтор или пересечение страниц и пропуск из-за времени или идентификатора отменяют подтверждение покрытия.
COVERAGE_BREAKING_CODES = ("page_repeated", "page_overlap", "invalid_record")
DUPLICATE_DIAGNOSTICS = ("page_repeated", "page_overlap", "duplicate_record")
PAGE_LIMIT = 20
PAGE_SIZE = 20
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
UTC_STAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
SOURCE_PATH_RE = re.compile(r"^/api/v1/sources/(?P<id>[a-z][a-z0-9_]*)(?P<action>/sync|/disconnect)?$")
SYNC_PATH_RE = re.compile(r"^/api/v1/syncs/(?P<id>[^/]+)$")

# Код ошибки контракта источников → HTTP-статус.
SOURCE_ERROR_STATUS = {"source_not_found": 404, "sync_not_found": 404, "source_disconnected": 409, "confirmation_required": 422, "source_unavailable": 503, "storage_unavailable": 503}
# Маршрут → статус → коды ошибок (пустое множество — успешный ответ). Совпадает с таблицей в sources.md.
ROUTE_RESPONSES = {
    ("GET", "/api/v1/sources"): {200: set(), 503: {"storage_unavailable"}},
    ("GET", "/api/v1/sources/{id}"): {200: set(), 404: {"source_not_found"}, 503: {"storage_unavailable"}},
    ("POST", "/api/v1/sources/{id}/sync"): {202: set(), 404: {"source_not_found"}, 409: {"source_disconnected"}, 503: {"source_unavailable", "storage_unavailable"}},
    ("GET", "/api/v1/syncs/{id}"): {200: set(), 404: {"sync_not_found"}, 503: {"storage_unavailable"}},
    ("POST", "/api/v1/sources/{id}/disconnect"): {200: set(), 404: {"source_not_found"}, 503: {"storage_unavailable"}},
    ("DELETE", "/api/v1/sources/{id}"): {204: set(), 404: {"source_not_found"}, 422: {"confirmation_required"}, 503: {"storage_unavailable"}},
}


def parse_dt(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise AssertionError(f"Ошибка парсинга JSON {path.relative_to(REPO_ROOT)}: {exc}") from exc


def validate_schema(instance, schema: dict, root_schema: dict, path: str = "$") -> list[str]:
    errors: list[str] = []
    if "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/"):
            return [f"{path}: неподдерживаемый $ref {ref}"]
        target = root_schema
        for part in ref[2:].split("/"):
            target = target[part]
        return validate_schema(instance, target, root_schema, path)

    if "anyOf" in schema:
        # Ветка подходит, если ни одна не дала ошибок (используется для «объект или null»).
        branches = [validate_schema(instance, branch, root_schema, path) for branch in schema["anyOf"]]
        if all(branches):
            errors.append(f"{path}: не соответствует ни одной ветке anyOf")
        return errors

    if "const" in schema and instance != schema["const"]:
        errors.append(f"{path}: ожидалось {schema['const']!r}, получено {instance!r}")
    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: значение {instance!r} вне {schema['enum']!r}")

    expected_type = schema.get("type")
    if expected_type:
        types = expected_type if isinstance(expected_type, list) else [expected_type]
        if not any(_matches_type(instance, t) for t in types):
            errors.append(f"{path}: ожидался тип {types}, получено {type(instance).__name__}")
            return errors

    if isinstance(instance, dict):
        for req in schema.get("required", []):
            if req not in instance:
                errors.append(f"{path}: отсутствует обязательное поле {req!r}")
        props = schema.get("properties", {})
        add_props = schema.get("additionalProperties", True)
        for key, value in instance.items():
            if key in props:
                errors.extend(validate_schema(value, props[key], root_schema, f"{path}.{key}"))
            elif isinstance(add_props, dict):
                errors.extend(validate_schema(value, add_props, root_schema, f"{path}.{key}"))
            elif add_props is False:
                errors.append(f"{path}: запрещённое поле {key!r}")

    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append(f"{path}: элементов {len(instance)} < {schema['minItems']}")
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            errors.append(f"{path}: элементов {len(instance)} > {schema['maxItems']}")
        if schema.get("uniqueItems"):
            seen = [json.dumps(item, sort_keys=True) for item in instance]
            if len(seen) != len(set(seen)):
                errors.append(f"{path}: элементы не уникальны")
        if "items" in schema:
            for idx, item in enumerate(instance):
                errors.extend(validate_schema(item, schema["items"], root_schema, f"{path}[{idx}]"))

    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append(f"{path}: строка короче {schema['minLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            errors.append(f"{path}: строка {instance!r} не соответствует {schema['pattern']}")
        if schema.get("format") == "date-time":
            try:
                dt = parse_dt(instance)
                if dt.tzinfo is None:
                    errors.append(f"{path}: date-time без часового пояса: {instance!r}")
            except ValueError:
                errors.append(f"{path}: некорректный date-time {instance!r}")

    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}: {instance} < {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append(f"{path}: {instance} > {schema['maximum']}")

    return errors


def _matches_type(value, type_name: str) -> bool:
    if type_name == "object":
        return isinstance(value, dict)
    if type_name == "array":
        return isinstance(value, list)
    if type_name == "string":
        return isinstance(value, str)
    if type_name == "boolean":
        return isinstance(value, bool)
    if type_name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if type_name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    if type_name == "null":
        return value is None
    return False


def compute_gaps(day_start: datetime, day_end: datetime, covered_intervals: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    pieces = [(day_start, day_end)]
    for c_start, c_end in sorted(covered_intervals):
        updated = []
        for p_start, p_end in pieces:
            if c_end <= p_start or c_start >= p_end:
                updated.append((p_start, p_end))
            else:
                if p_start < c_start:
                    updated.append((p_start, c_start))
                if c_end < p_end:
                    updated.append((c_end, p_end))
        pieces = updated
    return pieces


def recompute_week(monday: date, request: dict, inp: dict, tz: ZoneInfo, as_of: datetime, coverage: list[tuple[datetime, datetime]], reasons: set[str]):
    days = []
    week_activities = []
    covered_days = 0
    total_sessions = 0

    for offset in range(7):
        day = monday + timedelta(days=offset)
        d_start = datetime.combine(day, time(0, 0), tzinfo=tz)
        d_end = d_start + timedelta(days=1)
        as_of_local = as_of.astimezone(tz)
        if d_start >= as_of_local:
            gaps = [(d_start, d_end)]
        else:
            # Подтверждённым считается только время до as_of: интервалы покрытия обрезаются этим моментом.
            confirmed_until = min(d_end, as_of_local)
            clipped = [
                (max(d_start, c0), min(confirmed_until, c1))
                for c0, c1 in coverage
                if max(d_start, c0) < min(confirmed_until, c1)
            ]
            gaps = compute_gaps(d_start, d_end, clipped)

        day_acts = []
        for act in inp["activities"]:
            if act["source"] != request["source"] or act["sport"] != request["sport"]:
                continue
            start_utc = parse_dt(act["started_at_utc"])
            if start_utc.astimezone(tz).date() == day:
                day_acts.append((start_utc, act))
        day_acts.sort(key=lambda pair: pair[0])

        sessions = len(day_acts)
        total_sessions += sessions
        if any(act["distance_m"] is None for _, act in day_acts):
            reasons.add("unknown_distance")
        if gaps:
            # Известное занятие делает сутки partial; missing — когда о сутках неизвестно ничего.
            state = "missing" if len(gaps) == 1 and gaps[0] == (d_start, d_end) and sessions == 0 else "partial"
            distance_m = None
            duration_s = None
            reasons.add("incomplete_coverage")
        else:
            covered_days += 1
            if sessions == 0:
                state = "rest"
                distance_m = 0
                duration_s = 0
            else:
                dists = [act["distance_m"] for _, act in day_acts]
                durs = [act["duration_s"] for _, act in day_acts]
                distance_m = sum(dists) if all(d is not None for d in dists) else None
                duration_s = sum(durs) if all(d is not None for d in durs) else None
                if distance_m is None:
                    state = "partial"
                else:
                    state = "active"

        for start_utc, act in day_acts:
            week_activities.append({
                "id": act["id"],
                "source": act["source"],
                "sport": act["sport"],
                "started_at": start_utc.astimezone(tz).isoformat(timespec="seconds"),
                "started_at_utc": start_utc.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "distance_m": act["distance_m"],
                "duration_s": act["duration_s"],
                "url": f"/api/v1/activities/{act['id']}",
            })

        days.append({
            "date": day.isoformat(),
            "weekday": offset + 1,
            "state": state,
            "distance_m": distance_m,
            "duration_s": duration_s,
            "sessions": sessions,
            "activity_ids": [act["id"] for _, act in day_acts],
            "gaps": [
                {
                    "from": g0.astimezone(tz).isoformat(timespec="seconds"),
                    "until": g1.astimezone(tz).isoformat(timespec="seconds"),
                    "reason": "sync_gap",
                }
                for g0, g1 in gaps
            ],
        })

    coverage_status = "complete" if covered_days == 7 else "incomplete"
    total_m = sum(d["distance_m"] for d in days) if coverage_status == "complete" and all(d["distance_m"] is not None for d in days) else None
    duration_s = sum(d["duration_s"] for d in days) if coverage_status == "complete" and all(d["duration_s"] is not None for d in days) else None

    return {
        "week_start": monday.isoformat(),
        "week_end": (monday + timedelta(days=6)).isoformat(),
        "starts_at": datetime.combine(monday, time(0, 0), tzinfo=tz).isoformat(timespec="seconds"),
        "ends_at": datetime.combine(monday + timedelta(days=7), time(0, 0), tzinfo=tz).isoformat(timespec="seconds"),
        "coverage_status": coverage_status,
        "covered_days": covered_days,
        "total_m": total_m,
        "duration_s": duration_s,
        "sessions": total_sessions,
        "days": days,
        "activities": week_activities,
    }


def recompute_response(request: dict, inp: dict) -> dict:
    tz = ZoneInfo(inp["profile"]["timezone"])
    as_of = parse_dt(inp["as_of"])
    monday = date.fromisoformat(request["week"])
    coverage = [
        (parse_dt(c["from"]), parse_dt(c["until"]))
        for c in inp["coverage"]
        if c["status"] == "complete"
    ]
    reasons: set[str] = set()
    current = recompute_week(monday, request, inp, tz, as_of, coverage, reasons)
    previous = recompute_week(monday - timedelta(days=7), request, inp, tz, as_of, coverage, reasons)

    dynamics = (
        current["coverage_status"] == "complete"
        and previous["coverage_status"] == "complete"
        and current["total_m"] is not None
        and previous["total_m"] is not None
    )
    if dynamics:
        change_m = current["total_m"] - previous["total_m"]
        change_percent = 100 * change_m / previous["total_m"] if previous["total_m"] > 0 else None
        status = "complete"
        unavailable = []
    else:
        change_m = None
        change_percent = None
        status = "incomplete"
        unavailable = [r for r in ("incomplete_coverage", "unknown_distance") if r in reasons]

    evidence = {}
    if current["total_m"] is not None:
        evidence["current.total_m"] = [a["id"] for a in current["activities"]]
    if previous["total_m"] is not None:
        evidence["previous.total_m"] = [a["id"] for a in previous["activities"]]
    if dynamics:
        evidence["comparison.change_m"] = [a["id"] for a in previous["activities"]] + [a["id"] for a in current["activities"]]
        for p_day, c_day in zip(previous["days"], current["days"]):
            ids = p_day["activity_ids"] + c_day["activity_ids"]
            if not p_day["gaps"] and not c_day["gaps"] and ids:
                evidence[f"days.{c_day['date']}.change_m"] = ids

    return {
        "schema_version": "1.0",
        "source": request["source"],
        "sport": request["sport"],
        "timezone": inp["profile"]["timezone"],
        "as_of": inp["as_of"],
        "comparison": {
            "status": status,
            "dynamics_available": dynamics,
            "change_m": change_m,
            "change_percent": change_percent,
            "unavailable_reasons": unavailable,
        },
        "weeks": {"current": current, "previous": previous},
        "evidence": evidence,
    }


def assert_no_forbidden_fields(node, where: str):
    if isinstance(node, dict):
        for key, value in node.items():
            assert key.lower() not in FORBIDDEN_KEYS, f"{where}: запрещённое поле {key!r}"
            assert_no_forbidden_fields(value, where)
    elif isinstance(node, list):
        for item in node:
            assert_no_forbidden_fields(item, where)


def check_success_invariants(fixture: dict, body: dict, response_schema: dict):
    schema_errors = validate_schema(body, response_schema, response_schema)
    assert not schema_errors, f"Ошибки схемы ответа: {schema_errors}"

    req = fixture["request"]
    assert date.fromisoformat(req["week"]).weekday() == 0, "week в запросе должен быть понедельником"
    assert body["source"] == req["source"] and body["sport"] == req["sport"]

    expected_body = recompute_response(req, fixture["input"])
    assert body == expected_body, f"Ответ не совпадает с независимым пересчётом из input:\nожидалось {json.dumps(expected_body, ensure_ascii=False, sort_keys=True)}\nполучено {json.dumps(body, ensure_ascii=False, sort_keys=True)}"

    known_ids: dict[str, dict] = {}
    for period in ("current", "previous"):
        week = body["weeks"][period]
        for act in week["activities"]:
            assert act["id"] not in known_ids, f"Повторяющийся id занятия {act['id']}"
            assert act["source"] == req["source"], f"Занятие {act['id']} из чужого источника"
            assert act["sport"] == req["sport"], f"Занятие {act['id']} другого спорта"
            assert act["url"] == f"/api/v1/activities/{act['id']}"
            known_ids[act["id"]] = act

        day_ids = [aid for day in week["days"] for aid in day["activity_ids"]]
        assert sorted(day_ids) == sorted(a["id"] for a in week["activities"]), f"{period}: activity_ids дней не покрывают activities недели"
        assert week["sessions"] == sum(d["sessions"] for d in week["days"])

    comp = body["comparison"]
    if not comp["dynamics_available"]:
        assert comp["change_m"] is None and comp["change_percent"] is None, "При неполных данных динамика должна быть null"
        assert comp["unavailable_reasons"], "При недоступной динамике нужна причина"
    elif body["weeks"]["previous"]["total_m"] == 0:
        assert comp["change_percent"] is None, "При нулевой базе процент должен быть скрыт"
    else:
        exact = 100 * comp["change_m"] / body["weeks"]["previous"]["total_m"]
        assert comp["change_percent"] == exact, "Процент должен быть без округления"

    for fact_key, ids in body["evidence"].items():
        assert len(ids) == len(set(ids)), f"Дубликаты ссылок в evidence[{fact_key!r}]"
        for aid in ids:
            assert aid in known_ids, f"Битая ссылка evidence: {aid}"
        if fact_key == "comparison.change_m":
            assert comp["change_m"] is not None, "evidence для неопубликованного change_m"
        elif fact_key in ("current.total_m", "previous.total_m"):
            period = fact_key.split(".")[0]
            assert body["weeks"][period]["total_m"] is not None, f"evidence для null-итога {fact_key}"


def check_prd_and_demo(fixtures_by_id: dict[str, dict]):
    run = fixtures_by_id["weeks-run-growth"]["expected"]["body"]
    bike = fixtures_by_id["weeks-bike-decline"]["expected"]["body"]
    zero = fixtures_by_id["weeks-zero-base"]["expected"]["body"]
    multi = fixtures_by_id["weeks-two-sessions-one-day"]["expected"]["body"]
    null_dist = fixtures_by_id["weeks-null-distance"]["expected"]["body"]
    gap = fixtures_by_id["weeks-incomplete-coverage"]["expected"]["body"]
    tz_change = fixtures_by_id["weeks-timezone-change"]["expected"]["body"]

    # P1 + packages/activities/demo.py
    for sport, body, cur_total, prev_total in (("run", run, 36000, 31000), ("bike", bike, 45000, 50000)):
        assert body["weeks"]["current"]["total_m"] == cur_total, f"P1 {sport}: current != {cur_total}"
        assert body["weeks"]["previous"]["total_m"] == prev_total, f"P1 {sport}: previous != {prev_total}"
        assert body["comparison"]["change_m"] == cur_total - prev_total
        for period, key in (("current", "current"), ("previous", "previous")):
            actual_days = [d["distance_m"] for d in body["weeks"][period]["days"]]
            assert actual_days == WEEKS[key][sport], f"demo.py расхождение: {sport} {period}: {actual_days} != {WEEKS[key][sport]}"
            expected_sessions = sum(v > 0 for v in WEEKS[key][sport])
            assert body["weeks"][period]["sessions"] == expected_sessions

    # docs/agents.md: воскресенье 12 и 14 км, sunday_delta_m = 2000
    assert run["evidence"]["days.2026-12-13.change_m"] == ["demo:previous:7", "demo:current:7"]
    sun_delta = run["weeks"]["current"]["days"][6]["distance_m"] - run["weeks"]["previous"]["days"][6]["distance_m"]
    assert sun_delta == 2000
    assert run["comparison"]["change_percent"] == 100 * 5000 / 31000
    assert bike["comparison"]["change_percent"] == -10.0

    # P3: нулевая база, несколько занятий в день, NULL-дистанция
    assert zero["weeks"]["previous"]["total_m"] == 0
    assert all(d["state"] == "rest" for d in zero["weeks"]["previous"]["days"])
    assert zero["comparison"]["dynamics_available"] is True
    assert zero["comparison"]["change_m"] == 31000
    assert zero["comparison"]["change_percent"] is None
    assert zero["evidence"]["previous.total_m"] == []

    monday = multi["weeks"]["current"]["days"][0]
    assert monday["sessions"] == 2 and monday["distance_m"] == 10000
    assert multi["weeks"]["previous"]["days"][6]["distance_m"] == 5000, "Старт 21:00:00Z в UTC+3 должен уйти в понедельник"
    assert multi["weeks"]["current"]["days"][2]["distance_m"] == 8000, "Старт вторника 21:30 UTC должен попасть в локальную среду"

    thursday = null_dist["weeks"]["current"]["days"][3]
    assert thursday["state"] == "partial" and thursday["distance_m"] is None and thursday["duration_s"] == 2400
    assert null_dist["weeks"]["current"]["sessions"] == 3
    assert null_dist["weeks"]["current"]["coverage_status"] == "complete"
    assert null_dist["weeks"]["current"]["total_m"] is None
    assert null_dist["comparison"]["dynamics_available"] is False
    assert null_dist["comparison"]["change_m"] is None
    assert "comparison.change_m" not in null_dist["evidence"]

    # P5: пропуски против дней отдыха
    days_by_date = {d["date"]: d for d in gap["weeks"]["current"]["days"]}
    assert days_by_date["2026-10-21"]["state"] == "missing" and days_by_date["2026-10-21"]["distance_m"] is None
    assert days_by_date["2026-10-24"]["state"] == "partial" and days_by_date["2026-10-24"]["sessions"] == 1
    assert days_by_date["2026-10-25"]["state"] == "rest" and days_by_date["2026-10-25"]["distance_m"] == 0
    assert gap["weeks"]["current"]["covered_days"] == 5
    assert gap["comparison"]["dynamics_available"] is False
    assert gap["comparison"]["change_m"] is None and gap["comparison"]["change_percent"] is None
    assert set(gap["evidence"]) == {"previous.total_m"}

    # Переход суток и часового пояса (DST)
    ny_start = parse_dt(tz_change["weeks"]["current"]["starts_at"])
    ny_end = parse_dt(tz_change["weeks"]["current"]["ends_at"])
    assert (ny_end.astimezone(timezone.utc) - ny_start.astimezone(timezone.utc)).total_seconds() == 167 * 3600
    assert tz_change["weeks"]["current"]["days"][0]["distance_m"] == 6000
    assert tz_change["weeks"]["current"]["days"][6]["sessions"] == 2
    assert tz_change["weeks"]["current"]["days"][6]["distance_m"] == 16000


def check_cross_fixture_consistency(fixtures_by_id: dict[str, dict]):
    seen_activities: dict[str, dict] = {}
    for fixture in fixtures_by_id.values():
        for act in fixture.get("input", {}).get("activities", []):
            aid = act["id"]
            if aid in seen_activities:
                assert seen_activities[aid] == act, f"Противоречие в определении занятия {aid} между фикстурами"
            seen_activities[aid] = act

    zero_body = fixtures_by_id["weeks-zero-base"]["expected"]["body"]
    run_body = fixtures_by_id["weeks-run-growth"]["expected"]["body"]
    assert zero_body["weeks"]["current"]["activities"] == run_body["weeks"]["previous"]["activities"], "Неделя 2026-11-30 должна совпадать в zero-base и run-growth"
    assert [d["distance_m"] for d in zero_body["weeks"]["current"]["days"]] == [d["distance_m"] for d in run_body["weeks"]["previous"]["days"]]


def check_utc_stamps(node, where: str) -> None:
    """Метки времени ресурса — ISO 8601 в UTC с точностью до секунд и суффиксом Z."""
    if isinstance(node, dict):
        for key, value in node.items():
            if (key.endswith("_at") or key in ("from", "until")) and value is not None:
                assert isinstance(value, str) and UTC_STAMP_RE.match(value), f"{where}.{key}: метка {value!r} не в формате YYYY-MM-DDTHH:MM:SSZ"
            check_utc_stamps(value, f"{where}.{key}")
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            check_utc_stamps(item, f"{where}[{idx}]")


def route_of(request: dict) -> tuple[str, str]:
    """Метод и шаблон маршрута контракта источников по запросу фикстуры."""
    method, path = request["method"], request["path"]
    if path == "/api/v1/sources":
        return method, path
    source_match = SOURCE_PATH_RE.match(path)
    if source_match:
        return method, "/api/v1/sources/{id}" + (source_match["action"] or "")
    assert SYNC_PATH_RE.match(path), f"Маршрут вне контракта: {path}"
    return method, "/api/v1/syncs/{id}"


def simulate_sync(scenario: dict) -> dict:
    """Независимый пересчёт ресурса импорта из синтетического сценария страниц.

    Страница `{"size": n}` — чистая; `overlap`, `duplicate`, `invalid`, `invalid_metric` — число
    записей страницы с аномалией; `{"size": 0}` — пустая страница, конец истории; `repeated` —
    страница повторила уже полученные идентификаторы; `error` — сбой источника с категорией;
    `interrupted` — остановка с кодом. Отсутствие `finished_at` — импорт ещё идёт.
    """
    pages = scenario["pages"]
    assert len(pages) <= PAGE_LIMIT, "в сценарии больше 20 страниц"
    received = saved = duplicates = invalid = 0
    diagnostics: list[dict] = []
    broken = False
    state = error_code = None
    for number, page in enumerate(pages, start=1):
        assert state is None, f"страница {number}: после конечного события страниц быть не должно"
        if "error" in page or "interrupted" in page:
            assert len(page) == 1 and number == len(pages), f"страница {number}: сбой или остановка — последнее событие сценария"
            failed = "error" in page
            state = "failed" if failed else "interrupted"
            error_code = page["error" if failed else "interrupted"]
            continue
        size = page["size"]
        assert 0 <= size <= PAGE_SIZE, f"страница {number}: размер вне 0–20"
        received += size
        if page.get("repeated"):
            assert size > 0 and set(page) == {"size", "repeated"}, f"страница {number}: повторная страница содержит только размер"
            duplicates += size
            diagnostics.append({"code": "page_repeated", "page": number, "count": size})
            broken, state = True, "partial"
            continue
        counts = {
            code: page.get(key, 0)
            for key, code in (
                ("overlap", "page_overlap"),
                ("duplicate", "duplicate_record"),
                ("invalid", "invalid_record"),
                ("local_time", "local_time_assumed"),
                ("invalid_metric", "invalid_metric"),
            )
        }
        skipped = counts["page_overlap"] + counts["duplicate_record"] + counts["invalid_record"]
        assert skipped <= size and (size > 0 or not any(counts.values())), f"страница {number}: аномалий больше, чем записей"
        duplicates += counts["page_overlap"] + counts["duplicate_record"]
        invalid += counts["invalid_record"]
        saved += size - skipped
        broken = broken or bool(counts["page_overlap"] or counts["invalid_record"])
        diagnostics.extend({"code": code, "page": number, "count": counts[code]} for code in DIAGNOSTIC_CODES[1:6] if counts[code])

    empty_pages = [page for page in pages if page.get("size") == 0]
    assert len(empty_pages) <= 1 and (not empty_pages or pages[-1] is empty_pages[0]), "пустая страница может быть только последней"
    running = scenario["finished_at"] is None
    if state is None:
        if running:
            assert len(pages) < PAGE_LIMIT and not empty_pages, "идущий импорт не может содержать пустую страницу или достичь лимита страниц"
            state = "running"
        elif empty_pages:
            state = "partial" if diagnostics else "complete"
        else:
            assert len(pages) == PAGE_LIMIT, "обход остановлен не на пустой странице и не на лимите"
            diagnostics.append({"code": "page_limit_reached", "page": PAGE_LIMIT})
            state = "partial"
    else:
        assert not running, "у завершённого импорта должно быть finished_at"

    confirmed = not running and saved > 0 and not broken
    assert ("oldest_activity_at" in scenario) == confirmed, "oldest_activity_at нужен только при подтверждённом покрытии"
    return {
        "id": scenario["id"],
        "source": scenario["source"],
        "state": state,
        "started_at": scenario["started_at"],
        "finished_at": scenario["finished_at"],
        "offset": received,
        "received": received,
        "saved": saved,
        "skipped_duplicate": duplicates,
        "skipped_invalid": invalid,
        "coverage": {"from": scenario["oldest_activity_at"], "until": scenario["started_at"]} if confirmed else None,
        "error_code": error_code,
        "diagnostics": diagnostics,
    }


def check_intervals(intervals: list, where: str) -> None:
    """Интервалы упорядочены, не пересекаются, объединены и заданы корректными границами."""
    previous_until = None
    for idx, interval in enumerate(intervals):
        assert set(interval) == {"from", "until"}, f"{where}[{idx}]: интервал задаётся полями from и until"
        start, end = parse_dt(interval["from"]), parse_dt(interval["until"])
        assert start < end, f"{where}[{idx}]: from не раньше until"
        if previous_until is not None:
            assert previous_until < start, f"{where}: интервалы {idx - 1} и {idx} пересекаются или соприкасаются и должны быть объединены"
        previous_until = end


def check_sync_invariants(sync: dict, where: str) -> None:
    """Правила ресурса импорта; применяются и к вложенному last_sync источника."""
    state = sync["state"]
    assert state in SYNC_STATES, f"{where}: недопустимое состояние {state!r}"
    check_utc_stamps(sync, where)
    assert sync["offset"] == sync["received"], f"{where}: смещение должно равняться числу полученных записей"
    assert sync["received"] == sync["saved"] + sync["skipped_duplicate"] + sync["skipped_invalid"], (
        f"{where}: получено ≠ сохранено + пропущено как дубликат + пропущено из-за времени или идентификатора"
    )
    started = parse_dt(sync["started_at"])
    finished = sync["finished_at"]
    assert (finished is None) == (state == "running"), f"{where}: время окончания есть только у завершённого импорта"
    if finished is not None:
        assert parse_dt(finished) >= started, f"{where}: окончание раньше начала"

    code = sync["error_code"]
    if state == "failed":
        assert code in SOURCE_FAILURE_CODES, f"{where}: у failed код ошибки — категория сбоя источника, получено {code!r}"
    elif state == "interrupted":
        assert code in INTERRUPTION_CODES, f"{where}: у interrupted код ошибки — причина остановки, получено {code!r}"
    else:
        assert code is None, f"{where}: у {state} код ошибки должен быть null"

    counts: Counter = Counter()
    order = []
    for item in sync["diagnostics"]:
        assert item["code"] in DIAGNOSTIC_CODES, f"{where}: недопустимый код диагностики {item['code']!r}"
        order.append((item["page"], DIAGNOSTIC_CODES.index(item["code"])))
        if item["code"] == "page_limit_reached":
            assert "count" not in item and item["page"] == PAGE_LIMIT, f"{where}: page_limit_reached относится к странице {PAGE_LIMIT} и не считает записи"
        else:
            assert item["count"] >= 1, f"{where}: у диагностики {item['code']} нужен счётчик записей"
            counts[item["code"]] += item["count"]
    assert order == sorted(order), f"{where}: диагностики идут по страницам, внутри страницы — в фиксированном порядке"
    assert sync["skipped_invalid"] == counts["invalid_record"], f"{where}: пропущено из-за времени или идентификатора ≠ сумма invalid_record"
    assert sync["skipped_duplicate"] == sum(counts[name] for name in DUPLICATE_DIAGNOSTICS), f"{where}: пропущено дублей ≠ сумма диагностиок о дублях"

    coverage = sync["coverage"]
    if state == "running":
        assert coverage is None, f"{where}: у идущего импорта покрытие ещё не подтверждено"
    else:
        broken = any(counts[name] for name in COVERAGE_BREAKING_CODES)
        assert (coverage is None) == (sync["saved"] == 0 or broken), f"{where}: подтверждение покрытия не соответствует правилу"
        if coverage is not None:
            check_intervals([coverage], f"{where}.coverage")
            assert parse_dt(coverage["until"]) == started, f"{where}: покрытие подтверждено до момента запуска импорта"
    if state == "complete":
        assert not sync["diagnostics"] and sync["saved"] == sync["received"], f"{where}: complete — пустая последняя страница без пропусков"
    if state == "partial":
        assert sync["diagnostics"], f"{where}: у partial нужна диагностика"


def merge_intervals(intervals: list) -> list:
    merged: list[dict] = []
    for interval in sorted(intervals, key=lambda item: parse_dt(item["from"])):
        if merged and parse_dt(interval["from"]) <= parse_dt(merged[-1]["until"]):
            if parse_dt(interval["until"]) > parse_dt(merged[-1]["until"]):
                merged[-1] = {"from": merged[-1]["from"], "until": interval["until"]}
        else:
            merged.append(dict(interval))
    return merged


def build_source(source_id: str, state: str, syncs: list) -> dict:
    """Ресурс источника по истории импортов: последний импорт, время успеха и объединение покрытия."""
    ordered = sorted(syncs, key=lambda item: parse_dt(item["started_at"]))
    assert len({item["id"] for item in ordered}) == len(ordered), "идентификаторы импортов в истории уникальны"
    assert all(item["source"] == source_id for item in ordered), "импорт принадлежит другому источнику"
    successes = [item for item in ordered if item["state"] in SUCCESSFUL_SYNC_STATES]
    return {
        "id": source_id,
        "state": state,
        "last_success_at": successes[-1]["finished_at"] if successes else None,
        "coverage": merge_intervals([item["coverage"] for item in ordered if item["coverage"] is not None]),
        "last_sync": ordered[-1] if ordered else None,
    }


def check_source_invariants(source: dict, where: str) -> None:
    assert source["state"] in SOURCE_STATES, f"{where}: недопустимое состояние {source['state']!r}"
    check_utc_stamps(source, where)
    check_intervals(source["coverage"], f"{where}.coverage")
    last_sync, last_success = source["last_sync"], source["last_success_at"]
    if last_sync is None:
        assert last_success is None and not source["coverage"], f"{where}: без импортов нет ни времени успеха, ни покрытия"
        return
    check_sync_invariants(last_sync, f"{where}.last_sync")
    assert last_sync["source"] == source["id"], f"{where}: last_sync принадлежит другому источнику"
    if last_sync["state"] in SUCCESSFUL_SYNC_STATES:
        assert last_success == last_sync["finished_at"], f"{where}: время последнего успеха должно совпадать с окончанием последнего импорта"
    elif last_success is not None:
        assert parse_dt(last_success) <= parse_dt(last_sync["started_at"]), f"{where}: сбой, остановка или идущий импорт не меняет время последнего успеха"
    if last_sync["coverage"] is not None:
        bounds = (parse_dt(last_sync["coverage"]["from"]), parse_dt(last_sync["coverage"]["until"]))
        assert any(parse_dt(i["from"]) <= bounds[0] and bounds[1] <= parse_dt(i["until"]) for i in source["coverage"]), f"{where}: интервал последнего импорта не входит в покрытие источника"


def check_source_fixture(fixture: dict, schema: dict, by_id: dict, rel: str) -> None:
    body, expected = fixture["expected"]["body"], fixture["expected"]
    if expected["status"] == 204:
        assert body is None, f"{rel}: удаление отвечает 204 без тела"
        assert fixture["request"]["body"] == {"source": SOURCE_PATH_RE.match(fixture["request"]["path"])["id"]}, f"{rel}: подтверждение удаления повторяет идентификатор источника"
        return
    schema_errors = validate_schema(body, schema, schema)
    assert not schema_errors, f"Ошибки схемы ответа: {schema_errors}"
    request, inp = fixture["request"], fixture["input"]
    route = route_of(request)[1]
    assert expected["status"] in ROUTE_RESPONSES[route_of(request)], f"{rel}: статус {expected['status']} не предусмотрен маршрутом {route}"
    match = SOURCE_PATH_RE.match(request["path"])
    source_id = match["id"] if match else None

    if route == "/api/v1/sources":
        assert body["sources"] == [by_id[name]["expected"]["body"]["source"] for name in inp["sources"]], f"{rel}: элемент списка должен совпадать с ресурсом источника"
        for source in body["sources"]:
            check_source_invariants(source, f"{rel}.sources[{source['id']}]")
        keys = [source["id"] for source in body["sources"]]
        assert keys == sorted(set(keys)), f"{rel}: источники упорядочены по ключу без повторов"
        return

    history = [by_id[name]["expected"]["body"]["sync"] for name in inp["syncs"]]
    for sync in history:
        check_sync_invariants(sync, f"{rel}.history[{sync['id']}]")
    if route == "/api/v1/sources/{id}":
        assert body["source"] == build_source(source_id, inp["state"], history), f"{rel}: источник не совпадает с пересчётом из истории импортов"
    elif route == "/api/v1/sources/{id}/disconnect":
        assert body["source"] == build_source(source_id, "disconnected", history), f"{rel}: после отключения источник не совпадает с пересчётом из истории импортов"
    else:
        assert expected["status"] == 204 and body is None, f"{rel}: удаление отвечает 204 без тела"
        assert request["body"] == {"source": source_id}, f"{rel}: подтверждение удаления повторяет идентификатор источника"
        return
    check_source_invariants(body["source"], f"{rel}.source")


def check_sync_fixture(fixture: dict, schema: dict, rel: str) -> None:
    body, expected = fixture["expected"]["body"], fixture["expected"]
    schema_errors = validate_schema(body, schema, schema)
    assert not schema_errors, f"Ошибки схемы ответа: {schema_errors}"
    request = fixture["request"]
    method, route = route_of(request)
    assert expected["status"] in ROUTE_RESPONSES[method, route], f"{rel}: статус {expected['status']} не предусмотрен маршрутом {route}"
    sync = body["sync"]
    check_sync_invariants(sync, f"{rel}.sync")
    assert sync == simulate_sync(fixture["scenario"]), (
        f"Импорт не совпадает с независимым пересчётом из scenario:\nожидалось {json.dumps(simulate_sync(fixture['scenario']), ensure_ascii=False, sort_keys=True)}"
        f"\nполучено {json.dumps(sync, ensure_ascii=False, sort_keys=True)}"
    )
    if route == "/api/v1/sources/{id}/sync":
        assert sync["state"] == "running" and sync["source"] == SOURCE_PATH_RE.match(request["path"])["id"], f"{rel}: запуск чтения возвращает идущий импорт этого источника"
    else:
        assert sync["id"] == SYNC_PATH_RE.match(request["path"])["id"], f"{rel}: импорт не соответствует идентификатору в пути"


def check_source_error_fixture(fixture: dict, error_schema: dict, rel: str) -> None:
    request, expected = fixture["request"], fixture["expected"]
    body = expected["body"]
    errs = validate_schema(body, error_schema, error_schema)
    assert not errs, f"{rel}: ошибка схемы ошибки: {errs}"
    assert "activities" not in body and "weeks" not in body, f"{rel}: ошибка не должна содержать данные занятий"
    error = body["error"]
    code, details = error["code"], error["details"]
    assert code in SOURCE_ERROR_STATUS, f"{rel}: код {code!r} не относится к контракту источников"
    assert expected["status"] == SOURCE_ERROR_STATUS[code], f"{rel}: код {code} должен идти со статусом {SOURCE_ERROR_STATUS[code]}"

    if request["path"] == "/api/v1/weeks":
        assert code == "storage_unavailable" and request["query"]["source"] != "demo", f"{rel}: обзор реального источника при недоступном хранилище"
        assert details == {"retryable": True}, f"{rel}: details кода {code}"
        return
    method, route = route_of(request)
    assert code in ROUTE_RESPONSES[method, route].get(expected["status"], set()), f"{rel}: код {code} не предусмотрен маршрутом {method} {route}"
    source_match, sync_match = SOURCE_PATH_RE.match(request["path"]), SYNC_PATH_RE.match(request["path"])
    source_id = source_match["id"] if source_match else None
    if code == "source_not_found":
        assert details == {"source": source_id}, f"{rel}: details повторяет ключ источника из пути"
    elif code == "sync_not_found":
        assert details == {"sync_id": sync_match["id"]}, f"{rel}: details повторяет идентификатор импорта из пути"
    elif code == "source_disconnected":
        assert route == "/api/v1/sources/{id}/sync" and details == {"source": source_id}, f"{rel}: 409 возникает только при запуске чтения"
    elif code == "confirmation_required":
        assert route == "/api/v1/sources/{id}" and details["field"] == "source", f"{rel}: подтверждение требуется только при удалении"
        if details["reason"] == "missing":
            assert set(details) == {"field", "reason"} and "source" not in request.get("body", {}), f"{rel}: подтверждение отсутствует в теле"
        else:
            assert details["reason"] == "mismatch" and set(details) == {"field", "value", "reason"}, f"{rel}: неизвестная причина {details['reason']!r}"
            assert details["value"] != source_id and request["body"] == {"source": details["value"]}, f"{rel}: подтверждение не совпадает с источником"
    elif code == "source_unavailable":
        assert route == "/api/v1/sources/{id}/sync" and details["reason"] == "connector_not_configured" and details["retryable"] is False, f"{rel}: source_unavailable при запуске — не задана команда коннектора"
        assert details["source"] == source_id and set(details) == {"source", "reason", "retryable", "last_success_at"}, f"{rel}: details кода {code}"
        check_utc_stamps({"last_success_at": details["last_success_at"]}, f"{rel}.details")
    else:
        assert details == {"retryable": True}, f"{rel}: details кода {code}"


def check_snapshot_fixture(fixture: dict, body: dict, by_id: dict) -> None:
    """Обзор реального источника: вход — сохранённый снимок, а не демо."""
    request, inp = fixture["request"], fixture["input"]
    assert inp["profile"]["user_id"] != "demo-user", "Снимок реального источника не может принадлежать демо-профилю"
    source = by_id[fixture["snapshot"]]["expected"]["body"]["source"]
    assert source["id"] == request["source"], "Покрытие снимка должно принадлежать источнику запроса"
    confirmed = [(item["from"], item["until"]) for item in inp["coverage"] if item["status"] == "complete"]
    assert confirmed == [(item["from"], item["until"]) for item in source["coverage"]], "Покрытие снимка должно совпадать с покрытием источника"
    for activity in inp["activities"]:
        assert UUID_RE.fullmatch(activity["id"]), f"Занятие реального источника адресуется UUID: {activity['id']}"
        assert activity["source"] == request["source"], f"Занятие {activity['id']} из другого источника"
    # P5: время до самого старого занятия не подтверждено — это пробел, а не день отдыха.
    tz = ZoneInfo(inp["profile"]["timezone"])
    coverage_start = min(parse_dt(item["from"]) for item in inp["coverage"])
    for role, week in body["weeks"].items():
        for day in week["days"]:
            day_start = datetime.combine(date.fromisoformat(day["date"]), time(0), tzinfo=tz)
            if day_start < coverage_start:
                assert day["gaps"] and day["state"] in ("partial", "missing"), f"weeks.{role}.{day['date']}: до покрытия должен быть пробел, получен {day['state']}"
    assert body["comparison"]["dynamics_available"] is False and "comparison.change_m" not in body["evidence"], "При пробелах вывод о динамике запрещён"


def check_prd_sources(by_id: dict) -> None:
    def sync_of(name: str) -> dict:
        return by_id[name]["expected"]["body"]["sync"]

    def source_of(name: str) -> dict:
        return by_id[name]["expected"]["body"]["source"]

    # P2: запуск чтения идемпотентен — повтор во время работы возвращает тот же импорт
    first, repeat = sync_of("sync-start"), sync_of("sync-start-repeat")
    assert first["id"] == repeat["id"] and first["started_at"] == repeat["started_at"], "Повтор во время работы должен возвращать тот же идентификатор"
    assert by_id["sync-start"]["expected"]["status"] == by_id["sync-start-repeat"]["expected"]["status"] == 202
    assert (first["received"], first["saved"], repeat["received"], repeat["saved"]) == (0, 0, 20, 20)

    # P2: успешный импорт — 45 записей на трёх страницах и пустая четвёртая
    complete = sync_of("sync-complete")
    assert [page["size"] for page in by_id["sync-complete"]["scenario"]["pages"]] == [20, 20, 5, 0]
    assert (complete["received"], complete["saved"], complete["offset"]) == (45, 45, 45)

    # P2: время последнего успешного обновления меняется после complete и partial и не меняется после failed и interrupted
    limit, failed, interrupted = sync_of("sync-partial-page-limit"), sync_of("sync-failed-timeout"), sync_of("sync-interrupted-disconnected")
    assert build_source("garmin", "active", [complete, limit])["last_success_at"] == limit["finished_at"], "partial должен обновлять время последнего успеха"
    assert build_source("garmin", "active", [complete, failed])["last_success_at"] == complete["finished_at"], "failed не должен менять время последнего успеха"
    assert build_source("garmin", "active", [complete, interrupted])["last_success_at"] == complete["finished_at"], "interrupted не должен менять время последнего успеха"

    # P2: сбой источника виден по коду, сохранённые страницы остаются
    assert failed["error_code"] == "timeout" and failed["coverage"] is not None and failed["received"] == failed["saved"] == 40
    no_history = source_of("source-active-no-history")
    assert no_history["state"] == "active" and no_history["last_success_at"] is None and no_history["coverage"] == []
    assert no_history["last_sync"]["state"] == "failed" and no_history["last_sync"]["error_code"] == "auth_error"

    # P6: отключение сохраняет историю и время успеха; удаление требует подтверждения
    active, disconnected = source_of("source-active"), source_of("source-disconnect")
    assert disconnected["state"] == "disconnected" and disconnected["last_success_at"] == active["last_success_at"], "Отключение не должно менять время последнего успеха"
    assert disconnected["coverage"] and disconnected["last_sync"]["error_code"] == "source_disconnected", "Отключение сохраняет историю и прерывает импорт"
    assert by_id["sources-active"]["expected"]["body"]["sources"] == [active], "Элемент списка совпадает с ресурсом источника"
    assert by_id["sources-empty"]["expected"]["body"] == {"schema_version": "1.0", "sources": []}, "Пустой список — обычный ответ 200"
    delete = by_id["source-delete"]
    assert delete["expected"] == {"status": 204, "body": None} and delete["request"]["body"] == {"source": "garmin"}

    # P6: данные реального источника демо не подменяются
    snapshot = by_id["weeks-garmin-snapshot"]["expected"]["body"]
    assert snapshot["source"] == "garmin" and all(a["source"] == "garmin" for w in snapshot["weeks"].values() for a in w["activities"])
    assert all(day["state"] == "missing" for day in snapshot["weeks"]["previous"]["days"]), "Неделя раньше самого старого занятия — пробелы, а не дни отдыха"


def check_contract_coverage(by_id: dict, kind_by_id: dict) -> None:
    """Каждое состояние, маршрут, код ошибки и код диагностики закреплён фикстурой."""
    states, routes, codes, diagnostics = set(), set(), set(), set()
    for meta_id, kind in kind_by_id.items():
        request, expected = by_id[meta_id]["request"], by_id[meta_id]["expected"]
        if kind not in ("sources", "syncs", "source-errors") or request.get("path") == "/api/v1/weeks":
            continue
        routes.add(route_of(request)[1])
        if kind == "syncs":
            sync = expected["body"]["sync"]
            states.add(sync["state"])
            diagnostics.update(item["code"] for item in sync["diagnostics"])
        elif kind == "source-errors":
            codes.add(expected["body"]["error"]["code"])
    assert states == set(SYNC_STATES), f"Состояния импорта без фикстуры: {set(SYNC_STATES) - states}"
    missing_routes = [route for _, route in ROUTE_RESPONSES if route not in routes]
    assert not missing_routes, f"Маршруты без фикстуры: {missing_routes}"
    assert codes == set(SOURCE_ERROR_STATUS), f"Коды ошибок без фикстуры: {set(SOURCE_ERROR_STATUS) - codes}"
    assert diagnostics == set(DIAGNOSTIC_CODES), f"Коды диагностик без фикстуры: {set(DIAGNOSTIC_CODES) - diagnostics}"


def allowed_consumers(kind: str, fixture: dict) -> set:
    """Допустимые потребители по типу фикстуры и источнику недельных данных."""
    if kind == "weeks":
        return {"RP-02", "RP-04", "RP-05", "RP-06"} | (set() if fixture["request"]["source"] == "demo" else {"RP-11", "RP-12"})
    if kind == "errors":
        return {"RP-02", "RP-04", "RP-05", "RP-06"}
    return {"RP-10", "RP-11", "RP-12"} if kind == "syncs" else {"RP-11", "RP-12"}


def main() -> int:
    json_files = sorted(CONTRACTS_DIR.rglob("*.json"))
    parsed = {}
    for path in json_files:
        parsed[path] = load_json(path)
    print(f"[OK] Распарсено JSON-файлов: {len(parsed)}")

    schemas_dir = CONTRACTS_DIR / "schemas"
    for path in sorted(schemas_dir.glob("*.schema.json")):
        assert parsed[path].get("$schema") == "https://json-schema.org/draft/2020-12/schema", f"Неверная версия схемы {path}"
        assert_no_forbidden_fields(parsed[path], str(path))
    response_schema = parsed[schemas_dir / "weeks-response.schema.json"]
    error_schema = parsed[schemas_dir / "error.schema.json"]
    source_schemas = {
        "sources": parsed[schemas_dir / "sources-response.schema.json"],
        "source": parsed[schemas_dir / "source-response.schema.json"],
        "sync": parsed[schemas_dir / "sync-response.schema.json"],
    }
    definitions = [schema["$defs"] for schema in source_schemas.values()]
    assert definitions[0] == definitions[1] == definitions[2], "Определения $defs источника и импорта разошлись между схемами ответов"
    error_codes = set(error_schema["properties"]["error"]["properties"]["code"]["enum"])
    assert {code for codes in ROUTE_RESPONSES.values() for codes in codes.values() for code in codes} <= error_codes, "Коды маршрутов отсутствуют в error.schema.json"

    manifest = parsed[CONTRACTS_DIR / "fixtures/manifest.json"]
    listed = [REPO_ROOT / rel for rel in manifest["success_fixtures"] + manifest["error_fixtures"]]
    on_disk = sorted((CONTRACTS_DIR / "fixtures").glob("*/*.json"))
    assert sorted(listed) == on_disk, "manifest.json не совпадает со списком файлов фикстур"
    assert sorted(manifest["schemas"].values()) == sorted(f"docs/contracts/schemas/{path.name}" for path in schemas_dir.glob("*.schema.json")), "manifest.json не перечисляет все схемы"
    assert all((REPO_ROOT / rel).is_file() for rel in manifest["contracts"].values()), "manifest.json ссылается на отсутствующий контракт"

    # Сначала регистрируются все фикстуры: источники ссылаются на импорты по id.
    by_id: dict[str, dict] = {}
    kind_by_id: dict[str, str] = {}
    for path in listed:
        fixture = parsed[path]
        rel = path.relative_to(REPO_ROOT)
        kind = path.parent.name
        assert kind in ("weeks", "errors", "sources", "syncs", "source-errors"), f"{rel}: неизвестный каталог фикстур"
        assert_no_forbidden_fields(fixture, str(rel))
        meta = fixture["meta"]
        assert meta["synthetic"] is True, f"{rel}: фикстура должна быть помечена synthetic=true"
        assert meta["id"] not in by_id, f"Повторяющийся id фикстуры {meta['id']}"
        assert set(meta["prd"]) <= {"P1", "P2", "P3", "P4", "P5", "P6"}, f"{rel}: неизвестный критерий PRD"
        assert set(meta["consumers"]) <= allowed_consumers(kind, fixture), f"{rel}: недопустимые потребители {meta['consumers']}"
        by_id[meta["id"]] = fixture
        kind_by_id[meta["id"]] = kind

    def check_m1_error(rel, expected: dict) -> None:
        errs = validate_schema(expected["body"], error_schema, error_schema)
        assert not errs, f"{rel}: ошибка схемы ошибки: {errs}"
        assert expected["status"] in (422, 404, 503)
        assert "activities" not in expected["body"] and "weeks" not in expected["body"], f"{rel}: ошибка не должна содержать данные занятий"

    seen_requests: set[tuple[str, str, str]] = set()
    for path in listed:
        fixture = parsed[path]
        rel = path.relative_to(REPO_ROOT)
        kind = path.parent.name
        meta = fixture["meta"]
        expected = fixture["expected"]

        if kind == "weeks":
            if expected["status"] == 200:
                key = (fixture["request"]["source"], fixture["request"]["sport"], fixture["request"]["week"])
                assert key not in seen_requests, f"Повторяющийся запрос {key}"
                seen_requests.add(key)
                check_success_invariants(fixture, expected["body"], response_schema)
                if fixture["request"]["source"] != "demo":
                    check_snapshot_fixture(fixture, expected["body"], by_id)
            else:
                check_m1_error(rel, expected)
        elif kind == "errors":
            check_m1_error(rel, expected)
        elif kind == "sources":
            check_source_fixture(fixture, source_schemas["sources" if "sources" in (expected["body"] or {}) else "source"], by_id, rel)
        elif kind == "syncs":
            check_sync_fixture(fixture, source_schemas["sync"], rel)
        else:
            check_source_error_fixture(fixture, error_schema, rel)
        print(f"[OK] {rel} ({meta['id']}, HTTP {expected['status']}, {', '.join(meta['prd'])})")

    check_prd_and_demo(by_id)
    print("[OK] Сверка с PRD P1/P3/P5, packages/activities/demo.py и docs/agents.md пройдена")
    check_cross_fixture_consistency(by_id)
    print("[OK] Межфикстурная согласованность синтетических занятий и демо-недель пройдена")
    check_prd_sources(by_id)
    print("[OK] Сверка источников, импортов и обзора по снимку с PRD P2/P5/P6 пройдена")
    check_contract_coverage(by_id, kind_by_id)
    print("[OK] Каждое состояние, маршрут, код ошибки и код диагностики закреплён фикстурой")
    print(f"ИТОГ: все {len(listed)} фикстур и {len(parsed)} JSON-файлов валидны; пересчёт недель, состояния и счётчики импортов, источники, evidence и ошибки совпадают.")
    return 0

if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        sys.exit(1)
