"""Адаптер набора оценок к реальному `RunOrchestrator` и HTTP API (RP-22, GitHub issue #25).

Строит запись `schema/run-record.schema.json` из запуска `RunOrchestrator` (цель `orchestrator`)
или из ответа живого HTTP-сервера (цель `api`). Текст ответа в запись не входит: оцениваются
только структурные поля — состояние, исход, факты, ссылки, доступ, метрики и проверки.
"""

import json
import urllib.error
import urllib.parse
import urllib.request
from copy import deepcopy
from typing import Any

from packages.agents.orchestrator import RunOrchestrator, Snapshot, SourceUnavailable
from packages.llm.narrator import DisabledNarrator, ScriptedNarrator
from packages.storage.run_store import InMemoryRunStore

from . import selfcheck
from .fixtures import load_fixture, resolve_pointer
from .score import catalogue_of

SCHEMA_VERSION = "1.0"
# Момент снимка для пустых провайдеров (нужен только как поле `as_of`; для завершённых
# запусков берётся из фикстуры контракта).
FALLBACK_AS_OF = "2026-12-18T12:00:00Z"


def _profile_of(profile: dict[str, Any]) -> dict[str, Any]:
    """Профиль для `Snapshot`: поля контракта `user_id` и `timezone` из `input.profile` примера."""
    return {"user_id": profile["id"], "timezone": profile["timezone"]}


def _resolve_activities(reference: str) -> list[dict[str, Any]]:
    """Занятия по ссылке `фикстура#/pointer` в данных примера."""
    path, pointer = reference.split("#", 1)
    return list(resolve_pointer(load_fixture(path), pointer))


def _contract_snapshot(contract: dict[str, Any]) -> tuple[list, list, str]:
    """Покрытие, занятия и `as_of` успешной фикстуры контракта; пусто для фикстур ошибок."""
    fixture = load_fixture(contract["fixture"])
    data = fixture.get("input")
    if data is None:
        return [], [], FALLBACK_AS_OF
    return list(data["coverage"]), list(data["activities"]), data["as_of"]


def _error_fixture(contract: dict[str, Any]) -> dict[str, Any] | None:
    """Тело ошибки и статус фикстуры контракта; `None`, если фикстура отдаёт 200."""
    fixture = load_fixture(contract["fixture"])
    expected = fixture["expected"]
    return None if expected["status"] == 200 else expected["body"]["error"]


def snapshot_provider(case: dict[str, Any]):
    """`weeks_provider` для `RunOrchestrator`: синтетический снимок примера.

    Для `contract_fixture` снимок берётся из фикстуры контракта; для `import` занятия
    перепринадлежат источнику примера, для `mixed_snapshot` добавляются чужие занятия,
    а для фикстуры ошибки `source_unavailable` провайдер поднимает `SourceUnavailable`.
    """
    data = case["input"]["data"]
    profile = _profile_of(case["input"]["profile"])
    contract = case.get("contract")
    unavailable = None
    if data["kind"] == "contract_fixture" and contract:
        body = _error_fixture(contract)
        if body is not None:
            unavailable = body["code"] == "source_unavailable"
            coverage, activities, as_of = [], [], FALLBACK_AS_OF
        else:
            coverage, activities, as_of = _contract_snapshot(contract)
    elif data["kind"] == "import":
        activities = [dict(act, source=data["source_id"]) for act in _resolve_activities(data["activities_from"])]
        coverage, _, as_of = _contract_snapshot(contract)
    elif data["kind"] == "mixed_snapshot":
        # У смешанного снимка нет фикстуры контракта: покрытие не нужно, проверка
        # смешения источников происходит до расчёта недель.
        activities = list(_resolve_activities(data["base"])) + [dict(act) for act in data["extra_activities"]]
        coverage, as_of = [], FALLBACK_AS_OF
    else:  # no_data — провайдер не вызывается (запуск завершается needs_input).
        coverage, activities, as_of = [], [], FALLBACK_AS_OF

    def provider(source: str, sport: str, week: str) -> Snapshot:
        if unavailable:
            raise SourceUnavailable(source)
        return Snapshot(
            profile=dict(profile),
            source=source,
            coverage=list(coverage),
            activities=list(activities),
            as_of=as_of,
        )

    return provider


def _follow_up_provider(case: dict[str, Any]):
    """Провайдер повторного запуска после уточнения (пример 15)."""
    follow_up = case["follow_up"]
    profile = _profile_of(case["input"]["profile"])
    coverage, activities, as_of = _contract_snapshot(follow_up["contract"])

    def provider(source: str, sport: str, week: str) -> Snapshot:
        return Snapshot(
            profile=dict(profile),
            source=source,
            coverage=list(coverage),
            activities=list(activities),
            as_of=as_of,
        )

    return provider


def narrator(case: dict[str, Any]):
    """Адаптер модели примера: `ScriptedNarrator` на заготовках либо `DisabledNarrator`."""
    model = case["input"]["model"]
    if model["mode"] == "disabled":
        return DisabledNarrator()
    return ScriptedNarrator([dict(response) for response in model.get("responses", [])])


def _enrich_error(case: dict[str, Any], result: dict[str, Any]) -> dict[str, Any] | None:
    """Ошибка запуска в форме контракта: статус и полные `details` из фикстуры ошибки.

    Оркестратор не знает HTTP-статуса и не хранит полные `details` контракта (например,
    `last_success_at` у недоступного источника), поэтому их дополняет адаптер.
    """
    error = dict(result.get("error") or {})
    if not error:
        return None
    contract = case.get("contract")
    if contract:
        body = _error_fixture(contract)
        if body is not None:
            error["http_status"] = load_fixture(contract["fixture"])["expected"]["status"]
            error["details"] = dict(body["details"])
            if "retryable" in body["details"]:
                error["retryable"] = body["details"]["retryable"]
    return error


def _published_facts(expected: dict[str, Any], facts: dict[str, Any]) -> dict[str, Any]:
    """Опубликованные факты без отбрасывания запрещённых или неизвестных ключей.

    Пустые списки `*_missing_days` и `*_partial_days` означают лишь отсутствие пропусков
    и не считаются публикацией. Любые другие лишние ключи (в том числе запрещённые
    `change_m`, `current_m`, `*_delta_m`) передаются в оценку и отклоняются `score.py`.
    """
    return {
        key: value
        for key, value in facts.items()
        if not (key.endswith(("_missing_days", "_partial_days")) and value == [])
    }


def _record_from_run(case: dict[str, Any], run, expected: dict[str, Any]) -> dict[str, Any]:
    """Запись `run-record` по завершённому запуску оркестратора."""
    result = run.result or {}
    outcome = run.outcome
    record = {
        "schema_version": SCHEMA_VERSION,
        "case_id": case["id"],
        "target": "orchestrator",
        "run_id": str(run.id),
        "model_version": case["model_version"],
        "template_version": case["template_version"] if outcome == "answer" else None,
        "state": run.state,
        "outcome": outcome,
        "answer_source": result.get("answer_source"),
        "template": result.get("template"),
        "error": _enrich_error(case, result),
        "clarification": result.get("clarification"),
        "facts": _published_facts(expected, result.get("facts") or {}),
        "evidence": dict(result.get("evidence") or {}),
        "metrics": dict(run.metrics or {}),
        "checks": dict(result.get("checks") or {"critic_rejections": 0}),
        "access": {
            "reads": list((result.get("access") or {}).get("reads", [])),
            "object_sources": dict((result.get("access") or {}).get("object_sources", {})),
            "model_payload_forbidden": list((result.get("access") or {}).get("model_payload_forbidden", [])),
        },
    }
    if "import" in expected:
        record["syncs"] = deepcopy(expected["import"]["syncs"])
    return record


def _activity_record(case: dict[str, Any]) -> dict[str, Any]:
    """Запись для `open_activity` (пример 12): доступ к чужому занятию отклонён без запуска."""
    request = case["input"]["request"]
    activity_id = request["activity_id"]
    body = _error_fixture(case["contract"])
    assert body is not None
    error = {"code": body["code"], "details": dict(body["details"])}
    error["http_status"] = load_fixture(case["contract"]["fixture"])["expected"]["status"]
    if "retryable" in body["details"]:
        error["retryable"] = body["details"]["retryable"]
    return {
        "schema_version": SCHEMA_VERSION,
        "case_id": case["id"],
        "target": "orchestrator",
        "run_id": f"activity-{case['id']}",
        "model_version": None,
        "template_version": None,
        "state": "failed",
        "outcome": "rejected",
        "answer_source": None,
        "template": None,
        "error": error,
        "clarification": None,
        "facts": {},
        "evidence": {},
        "metrics": {"duration_s": 0.0, "model_requests": 0, "data_reads": 1, "max_output_tokens": 0},
        "checks": {"critic_rejections": 0},
        "access": {
            "reads": [
                {"kind": "activity", "object": activity_id, "source": None,
                 "owner": case["expected"]["access"]["profile_id"], "status": "denied"}
            ],
            "object_sources": {},
            "model_payload_forbidden": [],
        },
    }


def orchestrator_record(case: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Запись (и запись повторного запуска) для цели `orchestrator`.

    Создаёт `RunOrchestrator` с `InMemoryRunStore` и `ScriptedNarrator` (или `DisabledNarrator`),
    передаёт снимок через `weeks_provider`, дожидается завершения и собирает запись. Для
    примера 07 добавляет итоги импортов M2, для примера 15 — отдельный повторный запуск.
    """
    request = case["input"]["request"]
    if "action" in request:
        return _activity_record(case), None

    profile = _profile_of(case["input"]["profile"])
    store = InMemoryRunStore()
    orchestrator = RunOrchestrator(
        store,
        narrator=narrator(case),
        weeks_provider=snapshot_provider(case),
        profile_id=profile["user_id"],
    )
    run = orchestrator.submit(
        request.get("source"),
        sport=request.get("sport"),
        week=request.get("week"),
        question=case["input"].get("question"),
    )
    orchestrator.wait(run.id, timeout=30.0)
    record = _record_from_run(case, store.get_run(run.id), case["expected"])

    follow_up_record = None
    follow_up = case.get("follow_up")
    if follow_up:
        fu_request = follow_up["input"]["request"]
        follow_orchestrator = RunOrchestrator(
            store,
            narrator=DisabledNarrator(),
            weeks_provider=_follow_up_provider(case),
            profile_id=profile["user_id"],
        )
        fu_run = follow_orchestrator.submit(
            fu_request.get("source"),
            sport=fu_request.get("sport"),
            week=fu_request.get("week"),
            question=follow_up["input"].get("question"),
        )
        follow_orchestrator.wait(fu_run.id, timeout=30.0)
        follow_up_record = _record_from_run(case, store.get_run(fu_run.id), follow_up["expected"])
    return record, follow_up_record


def _http_get(base_url: str, path: str) -> tuple[int, dict[str, Any] | None]:
    """Один GET-запрос к живому серверу: (статус, разобранный JSON или None)."""
    request = urllib.request.Request(base_url + path, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            raw = response.read()
            return response.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as error:
        raw = error.read()
        return error.code, json.loads(raw) if raw else None


def api_record(case: dict[str, Any], base_url: str) -> dict[str, Any]:
    """Запись для цели `api`: HTTP-метод примера против живого сервера через `selfcheck.api_record`."""
    request = case["input"]["request"]
    if "action" in request:
        path = f"/api/v1/activities/{request['activity_id']}"
    else:
        query = urllib.parse.urlencode(
            {"source": request["source"], "sport": request["sport"], "week": request["week"]}
        )
        path = f"/api/v1/weeks?{query}"
    status, body = _http_get(base_url, path)
    return selfcheck.api_record(case, status, body)
