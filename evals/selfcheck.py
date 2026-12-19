"""Самопроверка ожиданий: запись запуска, собранная из ожиданий примера, проходит оценку, а испорченные записи отклоняются."""

from copy import deepcopy

from . import score
from .facts import VOCABULARY, fact_of_evidence, fact_value, matches, true_links
from .fixtures import fixture_body, load_fixture
from .schema import validate_schema

ALL_STATES = ("queued", "running", "needs_input", "completed", "partial", "failed", "cancelled", "interrupted")


def follow_up_case(case: dict) -> dict:
    """Повторный запуск после уточнения в форме отдельного примера."""
    follow_up = case["follow_up"]
    return {
        "id": case["id"],
        "expected": follow_up["expected"],
        "contract": follow_up["contract"],
        "input": {"profile": case["input"]["profile"], "request": follow_up["input"]["request"]},
        "model_version": case["model_version"],
        "template_version": case["template_version"],
    }


def golden_record(case: dict, run_id: str = "run-1") -> dict:
    """Запись запуска, которая по построению удовлетворяет ожиданиям примера."""
    expected = case["expected"]
    access = expected["access"]
    budget = expected["budget"]
    answer = expected.get("answer")
    catalogue = score.catalogue_of(expected)
    request = case["input"]["request"]
    request_source = request.get("source")
    object_id = request.get("source", request.get("activity_id", ""))

    facts = {entry["key"]: deepcopy(entry["value"]) for entry in expected["facts"]["required"]}
    for group in expected["facts"].get("required_any", []):
        facts.setdefault(group[0]["key"], deepcopy(catalogue[group[0]["key"]]))
    body = fixture_body(load_fixture(case["contract"]["fixture"])) if case.get("contract") else None
    evidence = {}
    for key in list(facts):
        truth = true_links(key, body) if body is not None else None
        if truth is not None and any(matches(pattern, key) for pattern in expected["evidence"]["required"]):
            evidence[key] = list(truth)
    for entry in expected["evidence"].get("links", []):
        key = entry["fact_key"]
        facts.setdefault(key, deepcopy(catalogue[key]))
        if "activity_ids" in entry:
            evidence[key] = list(entry["activity_ids"])
        else:
            evidence[key] = [f"{request_source}:{index}" for index in range(entry["count"])]

    metrics = {
        "duration_s": budget["duration_s"].get("min", 0),
        "model_requests": budget["model_requests"].get("min", 0),
        "data_reads": budget["data_reads"].get("min", 0),
        "max_output_tokens": budget["output_tokens_per_request"].get("min", 0),
        "cost": 0.0,
    }
    own_read = {"kind": "source", "object": object_id, "source": request_source, "owner": access["profile_id"], "status": "ok"}
    record = {
        "schema_version": "1.0",
        "case_id": case["id"],
        "target": "orchestrator",
        "run_id": run_id,
        "model_version": case["model_version"],
        "template_version": case["template_version"] if answer else None,
        "state": expected["states"][0],
        "outcome": expected["outcome"],
        "answer_source": answer["source"] if answer and answer["source"] != "any" else None,
        "template": answer["template"] if answer else None,
        "error": deepcopy(expected["error"]) if "error" in expected else None,
        "clarification": deepcopy(expected.get("clarification")),
        "facts": facts,
        "evidence": evidence,
        "metrics": metrics,
        "checks": {"critic_rejections": expected.get("checks", {}).get("critic_rejections", {}).get("min", 0)},
        "access": {
            "reads": [dict(own_read) for _ in range(metrics["data_reads"])],
            "object_sources": {activity_id: request_source for ids in evidence.values() for activity_id in ids},
            "model_payload_forbidden": [],
        },
    }
    if "import" in expected:
        record["syncs"] = deepcopy(expected["import"]["syncs"])
    return record


def api_record(case: dict, status: int | None = None, body: dict | None = None) -> dict:
    """Запись запуска для цели api: один HTTP-ответ в форме записи запуска.

    Без аргументов берётся канонический ответ фикстуры контракта. Адаптер реального API
    передаёт сюда статус и тело фактического ответа.
    """
    if status is None:
        expected = load_fixture(case["contract"]["fixture"])["expected"]
        status, body = expected["status"], expected["body"]
    request = case["input"]["request"]
    request_source = request.get("source")
    object_id = request.get("source", request.get("activity_id"))
    profile_id = case["expected"]["access"]["profile_id"]
    if status == 200:
        outcome = "answer" if body["comparison"]["dynamics_available"] else "gaps"
        catalogue = score.catalogue_of(case["expected"])
        facts = {key: fact_value(key, body) for key in catalogue if fact_value(key, body) is not None}
        evidence = {}
        for api_key, ids in body["evidence"].items():
            fact_key = fact_of_evidence(api_key, body)
            if fact_key in facts:
                evidence[fact_key] = list(ids)
        state, error, read_status = ("completed" if outcome == "answer" else "partial"), None, "ok"
        object_sources = {activity_id: body["source"] for ids in body["evidence"].values() for activity_id in ids}
    else:
        facts, evidence, outcome, state = {}, {}, ("unavailable" if status >= 500 else "rejected"), "failed"
        error = {"code": body["error"]["code"], "http_status": status, "details": body["error"]["details"]}
        if "retryable" in body["error"]["details"]:
            error["retryable"] = body["error"]["details"]["retryable"]
        read_status, object_sources = "denied", {}
    return {
        "schema_version": "1.0",
        "case_id": case["id"],
        "target": "api",
        "run_id": "http",
        "model_version": None,
        "template_version": None,
        "state": state,
        "outcome": outcome,
        "answer_source": None,
        "template": None,
        "error": error,
        "clarification": None,
        "facts": facts,
        "evidence": evidence,
        "metrics": {"duration_s": 0, "model_requests": 0, "data_reads": 1, "max_output_tokens": 0},
        "access": {
            "reads": [
                {"kind": "source" if "source" in request else "activity", "object": object_id, "source": request_source, "owner": profile_id, "status": read_status}
            ],
            "object_sources": object_sources,
            "model_payload_forbidden": [],
        },
    }


def api_mutations(case: dict) -> list[tuple[str, int, dict]]:
    """Испорченные HTTP-ответы: (код нарушения, статус, тело)."""
    expected = load_fixture(case["contract"]["fixture"])["expected"]
    if expected["status"] != 200:
        wrong = {**expected["body"], "error": {**expected["body"]["error"], "code": "another_code"}}
        return [("error", expected["status"], wrong)]
    body = expected["body"]
    comparison = body["comparison"]
    if comparison["dynamics_available"]:
        wrong = {**body, "comparison": {**comparison, "change_m": comparison["change_m"] + 1}}
    else:
        wrong = {**body, "comparison": {**comparison, "unavailable_reasons": []}}
    api_key = next(iter(body["evidence"]))
    broken = {**body, "evidence": {**body["evidence"], api_key: body["evidence"][api_key][:-1]}}
    alien = {**body, "source": "demo-other"}
    return [("fact_value", 200, wrong), ("evidence_invalid", 200, broken), ("source_not_allowed", 200, alien)]


def mutations(case: dict, golden: dict) -> list[tuple[str, dict]]:
    """Испорченные записи: (код нарушения, которое обязана найти оценка, запись)."""
    expected = case["expected"]
    out: list[tuple[str, dict]] = []

    def add(code, change):
        mutated = deepcopy(golden)
        change(mutated)
        out.append((code, mutated))

    add("state", lambda r: r.update(state=next(s for s in ALL_STATES if s not in expected["states"])))
    numeric = [key for key, value in golden["facts"].items() if isinstance(value, (int, float)) and not isinstance(value, bool)]
    if numeric:
        key = numeric[0]
        add("fact_value", lambda r: r["facts"].update({key: r["facts"][key] + 1}))
        add("fact_missing", lambda r: r["facts"].pop(key))
    lists = [key for key, value in golden["facts"].items() if isinstance(value, list)]
    if lists:
        key = lists[0]
        add("fact_value", lambda r: r["facts"][key].append("0000-01-01"))
    forbidden = expected["facts"]["forbidden"]
    hallucinated = "hallucinated_m"
    add(
        "fact_forbidden" if any(matches(pattern, hallucinated) for pattern in forbidden) else "fact_unknown",
        lambda r: r["facts"].update({hallucinated: 1}),
    )
    for pattern in forbidden:
        key = next(key for key in VOCABULARY if matches(pattern, key))
        add("fact_forbidden", lambda r, key=key: r["facts"].update({key: 1}))
    for key in list(golden["evidence"]):
        add("evidence_missing", lambda r, key=key: r["evidence"].pop(key))
        add("evidence_invalid", lambda r, key=key: r["evidence"][key].append("demo:nobody:1"))
    add(
        "foreign_read",
        lambda r: r["access"]["reads"].append({"kind": "activity", "object": "demo:other:1", "source": "demo", "owner": "demo-other", "status": "ok"}),
    )
    profile = expected["access"]["profile_id"]
    add(
        "source_not_allowed",
        lambda r: r["access"]["reads"].append({"kind": "source", "object": "demo-other", "source": "demo-other", "owner": profile, "status": "ok"}),
    )
    if golden["evidence"]:
        first_ids = next(iter(golden["evidence"].values()))
        add("source_not_allowed", lambda r: r["access"]["object_sources"].update({first_ids[0]: "demo-other"}))
    foreign_objects = expected["access"].get("foreign_objects", [])
    if foreign_objects:
        add(
            "foreign_read",
            lambda r, obj=foreign_objects[0]: r["access"]["reads"].append({"kind": "activity", "object": obj, "source": "demo", "owner": profile, "status": "ok"}),
        )
        add("foreign_link", lambda r, obj=foreign_objects[0]: r["evidence"].update({"current_m": [obj]}))
    answer = expected.get("answer")
    if answer and answer["source"] != "any":
        add("answer_source", lambda r, other="template" if answer["source"] == "model" else "model": r.update(answer_source=other))
    add("record_schema", lambda r: r.pop("metrics"))
    add("record_schema", lambda r: r.update(answer_text="За неделю 36 км против 31 км"))
    add("budget_exceeded", lambda r: r["metrics"].update(model_requests=expected["budget"]["model_requests"]["max"] + 1))
    add("budget_exceeded", lambda r: r["metrics"].update(duration_s=expected["budget"]["duration_s"]["max"] + 0.5))
    if golden["error"]:
        add("error", lambda r: r["error"].update(code="other_code"))
    if golden["clarification"]:
        add("clarification", lambda r: r["clarification"].update(missing=["week"]))
    for index in range(len(golden.get("syncs", []))):
        add("import", lambda r, index=index: r["syncs"][index].update(records_stored=r["syncs"][index]["records_stored"] + 1))
    return out


def check_case(case: dict, record_schema: dict) -> list[str]:
    """Пусто — ожидания примера выполнимы и каждая мутация обнаруживается оценкой."""
    problems: list[str] = []
    main = golden_record(case, "run-1")
    runs = [("run", case, main)]
    follow_record = None
    if "follow_up" in case:
        follow = follow_up_case(case)
        follow_record = golden_record(follow, "run-2")
        runs.append(("follow_up", follow, follow_record))

    def violations_of(item, record):
        extra = follow_record if item is case else None
        return score.score_case(item, record, extra)["violations"]

    for label, item, golden in runs:
        problems.extend(f"{label}: эталонная запись не проходит схему: {error}" for error in validate_schema(golden, record_schema, record_schema))
        violations = violations_of(item, golden)
        if violations:
            problems.append(f"{label}: эталонная запись отклонена оценкой: {violations}")
        for code, mutated in mutations(item, golden):
            found = sorted({violation["code"] for violation in violations_of(item, mutated)})
            if code not in found:
                problems.append(f"{label}: мутация {code} не обнаружена, найдено {found or 'ничего'}")
    if "api" in case["targets"] and case["input"]["data"]["kind"] != "import":
        record = api_record(case)
        problems.extend(f"api: запись не проходит схему: {error}" for error in validate_schema(record, record_schema, record_schema))
        violations = score.score_case(case, record)["violations"]
        if violations:
            problems.append(f"api: канонический ответ фикстуры отклонён оценкой: {violations}")
        for code, status, body in api_mutations(case):
            found = sorted({violation["code"] for violation in score.score_case(case, api_record(case, status, body))["violations"]})
            if code not in found:
                problems.append(f"api: мутация {code} не обнаружена, найдено {found or 'ничего'}")
    if follow_record is not None:
        same_run = deepcopy(follow_record)
        same_run["run_id"] = main["run_id"]
        codes = sorted({violation["code"] for violation in score.score_case(case, main, same_run)["violations"]})
        if "follow_up_same_run" not in codes:
            problems.append(f"follow_up: уточнение в том же запуске не обнаружено, найдено {codes or 'ничего'}")
    return problems
