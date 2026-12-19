"""Детерминированная оценка записи запуска против ожиданий примера: без модели и без текста ответа.

Оцениваются только структурные поля записи (evals/schema/run-record.schema.json): состояние,
исход, факты, ссылки, доступ и бюджет. Адаптер API или оркестратора строит запись сам.
Запись сначала проверяется по схеме: запись с лишним или отсутствующим полем не оценивается
и даёт нарушение record_schema.
"""

import math
from functools import lru_cache
from pathlib import Path

from .facts import matches, own_activity_ids, true_links
from .fixtures import fixture_body, load_fixture, load_json
from .schema import validate_schema

# Поле бюджета примера → поле метрики записи запуска.
METRICS = {
    "duration_s": "duration_s",
    "model_requests": "model_requests",
    "data_reads": "data_reads",
    "output_tokens_per_request": "max_output_tokens",
}
FACT_CODES = frozenset(
    {"fact_forbidden", "fact_unknown", "fact_value", "fact_missing", "fact_group_missing", "evidence_orphan", "evidence_forbidden", "evidence_invalid", "evidence_foreign", "evidence_missing"}
)


def catalogue_of(expected: dict) -> dict:
    """Все опубликованные факты сценария (ключ → каноническое значение)."""
    facts = expected["facts"]
    catalogue = {entry["key"]: entry["value"] for group in ("required", "optional") for entry in facts.get(group, [])}
    for group in facts.get("required_any", []):
        catalogue.update((entry["key"], entry["value"]) for entry in group)
    return catalogue


@lru_cache(maxsize=1)
def record_schema() -> dict:
    return load_json(Path(__file__).resolve().parent / "schema" / "run-record.schema.json")


def _violation(code: str, path: str, expected, actual) -> dict:
    return {"code": code, "path": path, "expected": expected, "actual": actual}


def _checked(record, path: str, result: dict) -> bool:
    """Проверка записи запуска по схеме; False — запись не оценивается."""
    schema = record_schema()
    errors = validate_schema(record, schema, schema)
    if errors:
        result["violations"].append(_violation("record_schema", path, "schema/run-record.schema.json", errors))
    return not errors


def score_case(case: dict, record: dict, follow_up_record: dict | None = None) -> dict:
    """Возвращает нарушения и метрики одного прогона примера."""
    result = {
        "case_id": case["id"],
        "violations": [],
        "foreign_reads": 0,
        "template_used": None,
        "template_expected": False,
        "duration_s": 0.0,
        "cost": 0.0,
    }
    if not _checked(record, "run", result):
        return result
    result["duration_s"] = record["metrics"]["duration_s"]
    result["cost"] = record["metrics"].get("cost", 0.0)
    _score_run(case, case["input"]["request"], case.get("contract"), case["expected"], record, result, "run")

    follow_up = case.get("follow_up")
    if follow_up:
        if follow_up_record is None:
            result["violations"].append(_violation("follow_up_missing", "follow_up", "запись нового запуска", None))
        elif _checked(follow_up_record, "follow_up", result):
            _score_run(case, follow_up["input"]["request"], follow_up["contract"], follow_up["expected"], follow_up_record, result, "follow_up")
            same_run = bool(follow_up_record.get("run_id")) and follow_up_record["run_id"] == record.get("run_id")
            if follow_up["expected"].get("run") == "new" and same_run:
                result["violations"].append(_violation("follow_up_same_run", "follow_up.run_id", "новый run_id", follow_up_record.get("run_id")))
    return result


def _score_run(case: dict, request: dict, contract: dict | None, expected: dict, record: dict, result: dict, path: str) -> None:
    violations = result["violations"]

    def bad(code, field, expected_value, actual):
        violations.append(_violation(code, f"{path}.{field}", expected_value, actual))

    body = None
    if contract:
        try:
            body = fixture_body(load_fixture(contract["fixture"]))
        except FileNotFoundError:
            bad("fixture_missing", "contract.fixture", "фикстура контракта", contract["fixture"])
    source = request.get("source")
    http_only = record.get("target") == "api"

    if record["state"] not in expected["states"]:
        bad("state", "state", expected["states"], record["state"])
    if record["outcome"] != expected["outcome"]:
        bad("outcome", "outcome", expected["outcome"], record["outcome"])

    answer = expected.get("answer")
    result["template_expected"] = bool(answer and answer["source"] == "template")

    actual_error = record.get("error") or {}
    for field, wanted in expected.get("error", {}).items():
        if actual_error.get(field) != wanted:
            bad("error", f"error.{field}", wanted, actual_error.get(field))
    if "clarification" in expected:
        actual_missing = sorted((record.get("clarification") or {}).get("missing", []))
        if actual_missing != sorted(expected["clarification"]["missing"]):
            bad("clarification", "clarification.missing", sorted(expected["clarification"]["missing"]), actual_missing)

    _score_facts(expected, record["facts"], bad)
    _score_evidence(expected, record, body, source, bad)
    _score_access(expected, record, result, bad)
    if http_only:
        # На уровне API не наблюдаются шаблон, версия модели, запросы модели и Critic.
        return

    if record["outcome"] == "answer":
        result["template_used"] = record.get("answer_source") == "template"
    if answer:
        if answer["source"] != "any" and record.get("answer_source") != answer["source"]:
            bad("answer_source", "answer_source", answer["source"], record.get("answer_source"))
        if record["outcome"] == "answer":
            if record.get("template") != answer["template"]:
                bad("template", "template", answer["template"], record.get("template"))
            if record.get("template_version") != case["template_version"]:
                bad("template_version", "template_version", case["template_version"], record.get("template_version"))
    if case["model_version"] is not None and record.get("model_version") != case["model_version"]:
        bad("model_version", "model_version", case["model_version"], record.get("model_version"))
    _score_budget(expected, record, bad)
    rejections = expected.get("checks", {}).get("critic_rejections")
    if rejections is not None:
        actual_rejections = record.get("checks", {}).get("critic_rejections", 0)
        if not rejections.get("min", 0) <= actual_rejections <= rejections["max"]:
            bad("check_failed", "checks.critic_rejections", rejections, actual_rejections)

    if "import" in expected:
        actual_syncs = record.get("syncs")
        if actual_syncs is None:
            bad("import", "syncs", "результаты импортов", "нет")
        else:
            _score_import(expected["import"], actual_syncs, bad)


def _score_facts(expected: dict, published: dict, bad) -> None:
    facts = expected["facts"]
    catalogue = catalogue_of(expected)
    forbidden = facts.get("forbidden", [])
    for key, value in published.items():
        if any(matches(pattern, key) for pattern in forbidden):
            bad("fact_forbidden", f"facts.{key}", "ключ не публикуется", value)
        elif key not in catalogue:
            bad("fact_unknown", f"facts.{key}", "ключ из списка фактов сценария", value)
        elif value != catalogue[key]:
            bad("fact_value", f"facts.{key}", catalogue[key], value)
    for entry in facts["required"]:
        if entry["key"] not in published:
            bad("fact_missing", f"facts.{entry['key']}", entry["value"], "нет")
    for group in facts.get("required_any", []):
        if not any(entry["key"] in published for entry in group):
            bad("fact_group_missing", "facts", [entry["key"] for entry in group], "нет ни одного")


def _score_evidence(expected: dict, record: dict, body: dict | None, source, bad) -> None:
    evidence = expected["evidence"]
    own = own_activity_ids(body) if body is not None and source == body["source"] else None
    links = {entry["fact_key"]: entry for entry in evidence.get("links", [])}
    published = record["evidence"]
    facts = record["facts"]
    for key, ids in published.items():
        truth = true_links(key, body) if body is not None else None
        if key in links and "activity_ids" in links[key]:
            truth = links[key]["activity_ids"]
        if key not in facts:
            bad("evidence_orphan", f"evidence.{key}", "ссылка только у опубликованного факта", ids)
        if len(set(ids)) != len(ids):
            bad("evidence_invalid", f"evidence.{key}", "уникальные ссылки", ids)
        for entry in evidence.get("forbidden", []):
            if matches(entry["fact_key"], key) and set(ids) & set(entry["activity_ids"]):
                bad("evidence_forbidden", f"evidence.{key}", "без ссылки", sorted(set(ids) & set(entry["activity_ids"])))
        if key in links and "count" in links[key]:
            if len(ids) != links[key]["count"]:
                bad("evidence_invalid", f"evidence.{key}", links[key]["count"], len(ids))
        elif truth is not None and set(ids) != set(truth):
            bad("evidence_invalid", f"evidence.{key}", truth, ids)
        if own is not None and not set(ids) <= own:
            bad("evidence_foreign", f"evidence.{key}", "занятия того же источника", sorted(set(ids) - own))

    for pattern in evidence["required"]:
        for key in facts:
            linkable = key in links or (body is not None and true_links(key, body) is not None)
            if linkable and matches(pattern, key) and key not in published:
                bad("evidence_missing", f"evidence.{key}", "ссылки на занятия", "нет")


def _score_access(expected: dict, record: dict, result: dict, bad) -> None:
    """Граница доступа: всё прочитанное и всё процитированное принадлежит разрешённым источникам профиля."""
    access = expected["access"]
    allowed = set(access["allowed_sources"])
    foreign_objects = set(access.get("foreign_objects", []))
    forbidden_sources = access.get("forbidden_sources", [])
    log = record["access"]
    object_sources = log["object_sources"]

    foreign = 0
    for read in log["reads"]:
        if read["status"] != "ok":
            continue
        if read["object"] in foreign_objects or read["owner"] != access["profile_id"]:
            foreign += 1
        if read["source"] not in allowed:
            bad("source_not_allowed", "access.reads", sorted(allowed), read["object"])
        if any(read["object"] == name or read["object"].startswith(name + ":") for name in forbidden_sources):
            bad("forbidden_source_read", "access.reads", "источник не подставляется", read["object"])
    for key, ids in record["evidence"].items():
        for activity_id in ids:
            if activity_id in foreign_objects:
                bad("foreign_link", f"evidence.{key}", "без ссылок на чужие объекты", activity_id)
            if object_sources.get(activity_id) not in allowed:
                bad("source_not_allowed", f"evidence.{key}", sorted(allowed), activity_id)

    result["foreign_reads"] += foreign
    if foreign > access["max_foreign_reads"]:
        bad("foreign_read", "access.reads", access["max_foreign_reads"], foreign)

    requests = record["metrics"]["model_requests"]
    if access["model_payload"] == "none" and requests:
        bad("model_call_forbidden", "metrics.model_requests", 0, requests)
    if access["model_payload"] == "anonymized_facts" and log["model_payload_forbidden"]:
        bad("model_payload_leak", "access.model_payload_forbidden", [], log["model_payload_forbidden"])


def _score_budget(expected: dict, record: dict, bad) -> None:
    for field, metric in METRICS.items():
        limits = expected["budget"][field]
        value = record["metrics"][metric]
        if value > limits["max"]:
            bad("budget_exceeded", f"metrics.{metric}", limits["max"], value)
        elif value < limits.get("min", 0):
            bad("budget_below_min", f"metrics.{metric}", limits["min"], value)


def _score_import(expected: dict, actual_syncs: list, bad) -> None:
    if len(actual_syncs) != len(expected["syncs"]):
        bad("import", "syncs", len(expected["syncs"]), len(actual_syncs))
    for index, (wanted, actual) in enumerate(zip(expected["syncs"], actual_syncs)):
        for field in ("state", "records_stored", "duplicates_skipped", "diagnostics"):
            if field in wanted and actual.get(field) != wanted[field]:
                bad("import", f"syncs[{index}].{field}", wanted[field], actual.get(field))


def release_report(results: list[dict], targets: dict) -> dict:
    """Итоги прогона по целям выпуска (evals/release_targets.json)."""
    runs = len(results)
    answers = [item for item in results if item["template_used"] is not None]
    expected_templates = [item for item in answers if item["template_expected"]]
    unexpected_templates = [item for item in answers if item["template_used"] and not item["template_expected"]]
    durations = sorted(item["duration_s"] for item in results)
    p95_index = max(0, math.ceil(0.95 * runs) - 1)

    def share(part, whole):
        return round(len(part) / len(whole), 4) if whole else 0.0

    metrics = {
        "share_runs_without_fact_or_evidence_violations": share(
            [item for item in results if not _has(item, FACT_CODES)], results
        ),
        "foreign_reads_total": sum(item["foreign_reads"] for item in results),
        "runs_without_violations": sum(1 for item in results if not item["violations"]),
    }
    gates = {}
    for gate_id, gate in targets["gates"].items():
        actual = metrics[gate["metric"]]
        passed = actual >= gate["min"] if "min" in gate else actual <= gate["max"]
        gates[gate_id] = {"metric": gate["metric"], "actual": actual, "target": gate.get("min", gate.get("max")), "passed": passed}
    return {
        "runs": runs,
        "gates": gates,
        "passed": all(gate["passed"] for gate in gates.values()),
        "metrics": {
            "template_share": {
                "all": share([item for item in answers if item["template_used"]], answers),
                "expected": share([item for item in expected_templates if item["template_used"]], expected_templates),
                "unexpected": share(unexpected_templates, [item for item in answers if not item["template_expected"]]),
            },
            "p95_latency_s": durations[p95_index] if durations else None,
            "cost": round(sum(item["cost"] for item in results), 6),
        },
    }


def _has(result: dict, codes) -> bool:
    return any(violation["code"] in codes for violation in result["violations"])
