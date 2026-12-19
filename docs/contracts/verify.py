"""Проверка контракта GET /api/v1/weeks и синтетических фикстур (RP-01, issue #1)."""

import json
import math
import re
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

CONTRACTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = CONTRACTS_DIR.parents[1]
sys.path.insert(0, str(REPO_ROOT))

from packages.activities.demo import WEEKS  # noqa: E402

FORBIDDEN_KEYS = {"lat", "latitude", "lon", "lng", "longitude", "token", "access_token", "refresh_token", "password", "secret", "authorization"}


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


def main() -> int:
    json_files = sorted(CONTRACTS_DIR.rglob("*.json"))
    parsed = {}
    for path in json_files:
        parsed[path] = load_json(path)
    print(f"[OK] Распарсено JSON-файлов: {len(parsed)}")

    response_schema = parsed[CONTRACTS_DIR / "schemas/weeks-response.schema.json"]
    error_schema = parsed[CONTRACTS_DIR / "schemas/error.schema.json"]
    for schema_path, schema in ((CONTRACTS_DIR / "schemas/weeks-response.schema.json", response_schema), (CONTRACTS_DIR / "schemas/error.schema.json", error_schema)):
        assert schema.get("$schema") == "https://json-schema.org/draft/2020-12/schema", f"Неверная версия схемы {schema_path}"
        assert_no_forbidden_fields(schema, str(schema_path))

    manifest = parsed[CONTRACTS_DIR / "fixtures/manifest.json"]
    listed = [REPO_ROOT / rel for rel in manifest["success_fixtures"] + manifest["error_fixtures"]]
    on_disk = sorted((CONTRACTS_DIR / "fixtures").glob("*/*.json"))
    assert sorted(listed) == on_disk, "manifest.json не совпадает со списком файлов фикстур"

    fixtures_by_id: dict[str, dict] = {}
    seen_requests: set[tuple[str, str, str]] = set()

    for path in listed:
        fixture = parsed[path]
        rel = path.relative_to(REPO_ROOT)
        assert_no_forbidden_fields(fixture, str(rel))
        meta = fixture["meta"]
        assert meta["synthetic"] is True, f"{rel}: фикстура должна быть помечена synthetic=true"
        assert meta["id"] not in fixtures_by_id, f"Повторяющийся id фикстуры {meta['id']}"
        assert set(meta["prd"]) <= {"P1", "P2", "P3", "P4", "P5", "P6"}
        assert set(meta["consumers"]) <= {"RP-02", "RP-04", "RP-05", "RP-06"}
        fixtures_by_id[meta["id"]] = fixture

        expected = fixture["expected"]
        if expected["status"] == 200:
            key = (fixture["request"]["source"], fixture["request"]["sport"], fixture["request"]["week"])
            assert key not in seen_requests, f"Повторяющийся запрос {key}"
            seen_requests.add(key)
            check_success_invariants(fixture, expected["body"], response_schema)
        else:
            errs = validate_schema(expected["body"], error_schema, error_schema)
            assert not errs, f"{rel}: ошибка схемы ошибки: {errs}"
            assert expected["status"] in (422, 404, 503)
            assert "activities" not in expected["body"] and "weeks" not in expected["body"], f"{rel}: ошибка не должна содержать данные занятий"
        print(f"[OK] {rel} ({meta['id']}, HTTP {expected['status']}, {', '.join(meta['prd'])})")

    check_prd_and_demo(fixtures_by_id)
    print("[OK] Сверка с PRD P1/P3/P5, packages/activities/demo.py и docs/agents.md пройдена")
    check_cross_fixture_consistency(fixtures_by_id)
    print("[OK] Межфикстурная согласованность синтетических занятий и демо-недель пройдена")
    print(f"ИТОГ: все {len(listed)} фикстур и {len(parsed)} JSON-файлов валидны; пересчёт, схемы, evidence и ошибки совпадают.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        sys.exit(1)
