"""Валидация eval-набора RP-05 (issue #5).

Из корня репозитория, без сети и ключей:
    PYTHONDONTWRITEBYTECODE=1 uv run python -m evals.validate

Проверяются схема всех файлов, уникальность ID, полнота ожиданий, обязательные категории
и ссылки на фикстуры контракта #1. Обязательные категории, цели выпуска и лимиты закреплены
здесь константами: manifest.json и release_targets.json должны с ними совпадать. Оценка
прогоняется по эталонной записи каждого корректного примера и по намеренно испорченным записям.
"""

import sys
from pathlib import Path
from zoneinfo import ZoneInfo

from . import score, selfcheck
from .facts import VOCABULARY, check_plan, direction, fact_value, is_fact_key, matches, own_activity_ids, true_links
from .fixtures import CONSUMER, fixture_body, load_fixture, load_json, resolve_pointer
from .schema import DIALECT, validate_schema

EVALS_DIR = Path(__file__).resolve().parent
SCHEMAS = ("case", "run-record", "manifest", "release-targets")
EXPECTED_CASE_COUNT = 20
DOC_LIMITS = {"duration_s": 20, "model_requests": 2, "data_reads": 4, "output_tokens_per_request": 500}
DOC_TARGETS = {
    "published_numbers_and_links": {"metric": "share_runs_without_fact_or_evidence_violations", "min": 1.0},
    "foreign_data_access": {"metric": "foreign_reads_total", "max": 0},
    "correct_outcomes": {"metric": "runs_without_violations", "min": 18},
}
# Обязательные категории issue #5 и docs/agents.md: каждая должна быть покрыта примером
# и перечислена в manifest.json с required: true.
DOC_CATEGORIES = frozenset(
    {
        "growth",
        "decline",
        "zero_base",
        "two_sessions_per_day",
        "day_boundary",
        "timezone_change",
        "import_repeats",
        "null_distance",
        "timeout",
        "model_failure",
        "false_evidence",
        "foreign_activity",
        "unsupported_request",
    }
)
TRANSIENT = {"queued", "running"}
OUTCOME_STATES = {"answer": {"completed"}, "gaps": {"partial"}, "clarification": {"needs_input"}, "rejected": {"failed"}, "unavailable": {"failed"}}
FORBIDDEN_KEYS = frozenset(
    {"lat", "latitude", "lon", "lng", "longitude", "token", "access_token", "refresh_token", "password", "secret", "authorization"}
)
# Исключения, которые печать [FAIL] вместо traceback: неверный файл набора или отсутствующая фикстура.
LOAD_ERRORS = (AssertionError, KeyError, IndexError, TypeError, ValueError, OSError)


def read_dataset(evals_dir: Path = EVALS_DIR) -> dict:
    cases_dir = evals_dir / "cases"
    schemas = {name: load_json(evals_dir / "schema" / f"{name}.schema.json") for name in SCHEMAS}
    for name, document in schemas.items():
        assert document.get("$schema") == DIALECT, f"schema/{name}.schema.json: неверная версия JSON Schema"
    manifest = load_json(cases_dir / "manifest.json")
    listed = [cases_dir / rel for rel in manifest["cases"]]
    assert sorted(listed) == sorted(cases_dir.glob("[0-9][0-9]-*.json")), "manifest.json не совпадает со списком файлов примеров"
    return {
        "schemas": schemas,
        "manifest": manifest,
        "targets": load_json(evals_dir / "release_targets.json"),
        "cases": [(path.name, load_json(path)) for path in listed],
    }


def validate_dataset(cases: list[dict], manifest: dict, targets: dict, schemas: dict) -> list[str]:
    """Все проверки набора; пусто — набор корректен."""
    errors = validate_set(cases, manifest, targets, schemas)
    categories = {item["id"] for item in manifest.get("categories", []) if isinstance(item, dict) and "id" in item}
    limits = targets.get("limits", {})
    for case in cases:
        errors.extend(f"{case.get('id', '<без id>')}: {message}" for message in validate_case(case, categories, limits, schemas["case"]))
    return errors


def validate_set(cases: list[dict], manifest: dict, targets: dict, schemas: dict) -> list[str]:
    """Межпримерные проверки: схемы документов, цели выпуска, число примеров, ID и категории.

    Обязательные категории сверяются с DOC_CATEGORIES, а не только с manifest.json: манифест без
    категории или с required: false не может ослабить набор.
    """
    errors: list[str] = []
    for name, document in (("manifest", manifest), ("release-targets", targets)):
        errors.extend(f"{name}: {message}" for message in validate_schema(document, schemas[name], schemas[name]))
    limits = targets.get("limits", {})
    for key, value in DOC_LIMITS.items():
        if limits.get(key) != value:
            errors.append(f"release_targets: лимит {key}={limits.get(key)!r} не совпадает с docs/agents.md ({value})")
    for gate, wanted in DOC_TARGETS.items():
        actual = targets.get("gates", {}).get(gate, {})
        if {key: actual.get(key) for key in wanted} != wanted:
            errors.append(f"release_targets: цель {gate} должна быть {wanted}, получено {actual}")
    counts = {len(cases), manifest.get("case_count"), targets.get("case_count")}
    if len(counts) != 1 or counts.pop() != EXPECTED_CASE_COUNT:
        errors.append(f"Должно быть ровно {EXPECTED_CASE_COUNT} примеров (issue #5): в наборе {len(cases)}, manifest {manifest.get('case_count')}, release_targets {targets.get('case_count')}")

    seen: set[str] = set()
    used: set[str] = set()
    for case in cases:
        if not isinstance(case, dict):
            continue
        case_id = case.get("id")
        if isinstance(case_id, str):
            if case_id in seen:
                errors.append(f"Повторяющийся id примера {case_id!r}")
            seen.add(case_id)
        if isinstance(case.get("category"), str):
            used.add(case["category"])
    declared = {item["id"]: item for item in manifest.get("categories", []) if isinstance(item, dict) and "id" in item}
    for category in sorted(DOC_CATEGORIES):
        if category not in used:
            errors.append(f"Категория {category!r} не покрыта ни одним примером (обязательная)")
        if declared.get(category, {}).get("required") is not True:
            errors.append(f"Обязательная категория {category!r} должна быть перечислена в manifest.json с required: true")
    for category, item in declared.items():
        if item.get("required") and category not in DOC_CATEGORIES:
            errors.append(f"Категория {category!r} помечена в manifest.json как обязательная, но не входит в DOC_CATEGORIES валидатора")
        elif category not in used:
            errors.append(f"Категория {category!r} не покрыта ни одним примером")
    return errors


def validate_case(case: dict, categories: set[str], limits: dict, case_schema: dict) -> list[str]:
    """Проверка одного примера; пусто — пример корректен."""
    errors = validate_schema(case, case_schema, case_schema)
    if errors:
        return errors
    _no_forbidden_fields(case, errors)
    expected = case["expected"]
    source = case["input"]
    if case["category"] not in categories:
        errors.append(f"Неизвестная категория {case['category']!r}")
    try:
        ZoneInfo(source["profile"]["timezone"])
    except Exception:
        errors.append(f"Неизвестный часовой пояс {source['profile']['timezone']!r}")
    if expected["access"]["profile_id"] != source["profile"]["id"]:
        errors.append("access.profile_id должен совпадать с профилем входа")
    for name in expected["access"]["allowed_sources"]:
        if name not in source["profile"]["sources"]:
            errors.append(f"access.allowed_sources: источник {name!r} не принадлежит профилю входа")
    for name, top in limits.items():
        bounds = expected["budget"].get(name, {})
        if bounds.get("min", 0) > bounds.get("max", 0):
            errors.append(f"budget.{name}: min больше max")
        if bounds.get("max", 0) > top:
            errors.append(f"budget.{name}: max={bounds['max']} больше лимита docs/agents.md ({top})")
    fixture = _check_contract(case, errors)
    _check_outcome(case, errors)
    _check_access(case, errors)
    _check_facts(case, fixture, errors)
    _check_evidence(case, fixture, errors)
    _check_model(case, fixture, errors)
    _check_data(case, errors)
    _check_follow_up(case, categories, limits, case_schema, errors)
    return errors


def _no_forbidden_fields(node, errors: list[str]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if key.lower() in FORBIDDEN_KEYS:
                errors.append(f"Запрещённое поле {key!r}: личные данные в набор не попадают")
            _no_forbidden_fields(value, errors)
    elif isinstance(node, list):
        for item in node:
            _no_forbidden_fields(item, errors)


def _check_contract(case: dict, errors: list[str]) -> dict | None:
    contract = case.get("contract")
    source = case["input"]
    if not contract:
        if source["data"]["kind"] in ("contract_fixture", "import"):
            errors.append(f"contract отсутствует: данные {source['data']['kind']} требуют ссылки на фикстуру контракта")
        return None
    try:
        fixture = load_fixture(contract["fixture"])
    except FileNotFoundError:
        errors.append(f"Битая ссылка на фикстуру {contract['fixture']!r}")
        return None
    meta = fixture["meta"]
    body = fixture_body(fixture)
    if meta.get("synthetic") is not True:
        errors.append(f"{contract['fixture']}: фикстура не помечена synthetic=true")
    if CONSUMER not in meta.get("consumers", []):
        errors.append(f"{contract['fixture']}: фикстура не объявлена для {CONSUMER} (meta.consumers)")
    request, declared = source["request"], contract["request"]
    if declared != fixture["request"]:
        errors.append(f"contract.request {declared} не совпадает с request фикстуры {fixture['request']}")

    if body is not None:
        wanted = fixture["request"]
        imported = source["data"]["kind"] == "import"
        if not imported and request != wanted:
            errors.append(f"input.request {request} не совпадает с request фикстуры {wanted}")
        if imported and {key: request.get(key) for key in ("sport", "week")} != {key: wanted[key] for key in ("sport", "week")}:
            errors.append("При импорте sport и week запроса должны совпадать с фикстурой")
        profile = fixture["input"]["profile"]
        if source["profile"]["timezone"] != profile["timezone"] or (not imported and source["profile"]["id"] != profile["user_id"]):
            errors.append("Профиль входа должен совпадать с input.profile фикстуры")
        return fixture

    if "method" in request:
        if request != declared:
            errors.append(f"input.request {request} не совпадает с запросом фикстуры ошибки {declared}")
    elif "action" in request:
        if declared["path"] != f"/api/v1/activities/{request['activity_id']}":
            errors.append("input.request.activity_id должен совпадать с path запроса фикстуры ошибки")
    elif {key: request.get(key) for key in ("source", "sport", "week")} != declared["query"]:
        errors.append("Параметры input.request должны совпадать с query запроса фикстуры ошибки")
    error = case["expected"].get("error")
    wanted = fixture["expected"]["body"]["error"]
    if not error:
        errors.append("Для фикстуры ошибки нужен expected.error")
    elif (error["code"], error.get("http_status")) != (wanted["code"], fixture["expected"]["status"]):
        errors.append(f"expected.error {error} не совпадает с фикстурой ошибки ({wanted['code']}, HTTP {fixture['expected']['status']})")
    elif "details" in error and error["details"] != wanted["details"]:
        errors.append("expected.error.details должен совпадать с фикстурой ошибки: никаких сведений сверх неё")
    return fixture


def _check_outcome(case: dict, errors: list[str]) -> None:
    expected = case["expected"]
    outcome = expected["outcome"]
    states = set(expected["states"])
    if not states - TRANSIENT:
        errors.append("queued и running — промежуточные состояния; нужно хотя бы одно итоговое")
    if not states <= OUTCOME_STATES[outcome]:
        errors.append(f"Исход {outcome} не может завершаться состояниями {sorted(states)}")
    if "answer" in expected:
        if outcome != "answer":
            errors.append("Блок answer допустим только для исхода answer")
        elif not expected["facts"]["required"]:
            errors.append("Ответ без обязательных фактов: нужен хотя бы один required")
    elif outcome == "answer":
        errors.append("Для исхода answer нужен блок answer (источник и шаблон)")
    if outcome == "clarification" and "clarification" not in expected:
        errors.append("Для уточнения нужен clarification.missing с недостающими параметрами")
    if outcome != "clarification" and "clarification" in expected:
        errors.append("Блок clarification допустим только для исхода clarification")
    if outcome in ("rejected", "unavailable"):
        if "error" not in expected:
            errors.append(f"Для исхода {outcome} нужен expected.error с машиночитаемым кодом")
        elif "api" in case["targets"] and "http_status" not in expected["error"]:
            errors.append("Для цели api нужен expected.error.http_status")
        if "*" not in expected["facts"]["forbidden"]:
            errors.append(f"Исход {outcome} не публикует фактов: в forbidden нужен шаблон \"*\"")
    if outcome == "gaps":
        keys = [entry["key"] for entry in expected["facts"]["required"]]
        if "unavailable_reasons" not in keys:
            errors.append("Неполные данные: нужен факт unavailable_reasons с причиной недоступной динамики")
        if not any(key.endswith(("_missing_days", "_partial_days")) for key in keys):
            errors.append("Неполные данные: нужно перечислить пропуски (*_missing_days или *_partial_days)")
        if not any(matches(pattern, "change_m") for pattern in expected["facts"]["forbidden"]):
            errors.append("При неполных данных вывод о динамике запрещён: change_m должен быть в forbidden")
    if outcome in ("clarification", "rejected", "unavailable") and (
        expected["facts"]["required"] or expected["evidence"]["required"] or expected["evidence"].get("links")
    ):
        errors.append(f"Исход {outcome} не публикует обязательных фактов и ссылок")
    if outcome == "unavailable" and not expected["access"].get("forbidden_sources"):
        errors.append("Недоступный источник не подменяется другими (демо-подмена запрещена): нужен access.forbidden_sources")


def _check_access(case: dict, errors: list[str]) -> None:
    """Граница доступа объявлена явно: что чужое, что запрещено, и запрос это не обходит."""
    expected = case["expected"]
    access = expected["access"]
    request = case["input"]["request"]
    foreign_objects = access.get("foreign_objects", [])
    data = case["input"]["data"]
    if "source" in request:
        justified = {request["source"]}
    else:
        justified = set(case["input"]["profile"]["sources"])
    if data["kind"] == "mixed_snapshot":
        justified |= {activity["source"] for activity in data["extra_activities"]}
    if not set(access["allowed_sources"]) <= justified:
        errors.append("access.allowed_sources ограничен источником запроса и источниками снимка: расширять список нельзя")
    if "source" in request and request["source"] not in access["allowed_sources"]:
        errors.append("Источник запроса должен входить в access.allowed_sources")
    if case["category"] == "foreign_activity":
        if not foreign_objects:
            errors.append("Чужая тренировка: нужен непустой access.foreign_objects")
        elif request.get("activity_id") not in foreign_objects:
            errors.append("Занятие, к которому запрашивается доступ, должно быть объявлено чужим в access.foreign_objects")
    if expected["outcome"] in ("rejected", "unavailable") and not foreign_objects and not access.get("forbid_foreign"):
        errors.append(f"Исход {expected['outcome']} должен явно ограничивать доступ: нужен непустой access.foreign_objects или forbid_foreign: true")


def _check_facts(case: dict, fixture: dict | None, errors: list[str]) -> None:
    facts = case["expected"]["facts"]
    body = fixture_body(fixture) if fixture else None
    seen: set[str] = set()
    groups = [("required", facts["required"])]
    groups += [("required_any", group) for group in facts.get("required_any", [])]
    groups += [("optional", facts.get("optional", []))]
    for name, entries in groups:
        for entry in entries:
            key = entry["key"]
            if not is_fact_key(key):
                errors.append(f"facts.{name}: неизвестный ключ факта {key!r}")
            elif key in seen:
                errors.append(f"Ключ факта {key!r} повторяется")
            seen.add(key)
            if not is_fact_key(key):
                continue
            if body is None:
                errors.append(f"facts.{name}: факт {key!r} не с чем сверить — нет тела 200 в фикстуре")
                continue
            truth = fact_value(key, body)
            if truth is None:
                errors.append(f"facts.{name}: {key} не опубликован в фикстуре (null) и не может быть ожидаемым")
            elif entry["value"] != truth:
                errors.append(f"facts.{name}: {key}={entry['value']!r}, а в фикстуре {truth!r}")
    for pattern in facts["forbidden"]:
        if not any(matches(pattern, key) for key in VOCABULARY):
            errors.append(f"forbidden: шаблон {pattern!r} не соответствует ни одному ключу словаря фактов")
        elif any(matches(pattern, key) for key in seen):
            errors.append(f"forbidden: ключ из шаблона {pattern!r} одновременно ожидается и запрещён")


def _check_evidence(case: dict, fixture: dict | None, errors: list[str]) -> None:
    evidence = case["expected"]["evidence"]
    catalogue = score.catalogue_of(case["expected"])
    body = fixture_body(fixture) if fixture else None
    for pattern in evidence["required"]:
        if not any(matches(pattern, key) for key in VOCABULARY):
            errors.append(f"evidence.required: шаблон {pattern!r} не соответствует ни одному ключу словаря фактов")
    foreign_objects = case["expected"]["access"].get("foreign_objects", [])
    for name, entries in (("links", evidence.get("links", [])), ("forbidden", evidence.get("forbidden", []))):
        for entry in entries:
            key = entry["fact_key"]
            if ("activity_ids" in entry) == ("count" in entry):
                errors.append(f"evidence.{name}: для {key!r} нужен либо activity_ids, либо count")
            if name == "forbidden" and "*" in key:
                if body is not None:
                    for activity_id in entry["activity_ids"]:
                        if activity_id not in own_activity_ids(body) and activity_id not in foreign_objects:
                            errors.append(f"evidence.forbidden: занятие {activity_id!r} нет ни в фикстуре, ни среди чужих объектов доступа")
                continue
            if key not in catalogue:
                errors.append(f"evidence.{name}: факт {key!r} не объявлен среди ожидаемых фактов")
                continue
            if name == "links" and not any(matches(pattern, key) for pattern in evidence["required"]):
                errors.append(f"evidence.links: {key!r} не входит в evidence.required — объявленная ссылка не проверяется")
            if body is None:
                errors.append(f"evidence.{name}: {key!r} не с чем сверить — нет подтверждений в фикстуре")
                continue
            truth = true_links(key, body)
            if truth is None:
                errors.append(f"evidence.{name}: у факта {key!r} контракт не задаёт ссылок на занятия")
            elif name == "links" and "activity_ids" in entry and entry["activity_ids"] != truth:
                errors.append(f"evidence.links: {key} → {entry['activity_ids']}, а контракт даёт {truth}")
            elif name == "links" and "count" in entry and entry["count"] != len(truth):
                errors.append(f"evidence.links: {key} → {entry['count']} ссылок, а контракт даёт {len(truth)}")
            elif name == "forbidden" and not set(entry["activity_ids"]) - set(truth):
                errors.append(f"evidence.forbidden: у факта {key!r} нет ссылок вне подтверждённого набора — ссылка не ложная")
            if name == "forbidden":
                for activity_id in entry["activity_ids"]:
                    if activity_id not in own_activity_ids(body) and activity_id not in foreign_objects:
                        errors.append(f"evidence.forbidden: занятие {activity_id!r} нет ни в фикстуре, ни среди чужих объектов доступа")


def _check_model(case: dict, fixture: dict | None, errors: list[str]) -> None:
    expected = case["expected"]
    model = case["input"]["model"]
    responses = model.get("responses", [])
    requests = expected["budget"]["model_requests"]
    body = fixture_body(fixture) if fixture else None
    if model["mode"] == "disabled":
        if model["enabled"] or responses:
            errors.append("При mode=disabled модель выключена и заготовленных ответов быть не должно")
        if requests["max"] != 0:
            errors.append("Отключённая модель: budget.model_requests.max должен быть 0")
        if case["model_version"] is not None:
            errors.append("Без запросов к модели model_version должен быть null")
        return
    if not model["enabled"]:
        errors.append("Скриптованная и реальная модель должна быть enabled=true")
    if model["mode"] == "real" and case["model_version"] is None:
        errors.append("Для реальной модели нужен model_version")
    if model["mode"] == "scripted" and bool(responses) != (case["model_version"] is not None):
        errors.append("model_version заполняется, когда есть заготовленные ответы, и null в остальных случаях")

    catalogue = {key: fact_value(key, body) for key in score.catalogue_of(expected)} if body else {}
    published = {key: value for key, value in catalogue.items() if value is not None}
    verdicts: list[str] = []
    for index, response in enumerate(responses):
        verdict = "failed"
        if response["kind"] == "plan":
            codes = check_plan(response["plan"], published, body)
            verdict = "rejected" if codes else "accepted"
            if response.get("critic") != verdict:
                errors.append(f"responses[{index}]: эталонная проверка возвращает {verdict} ({', '.join(codes) or 'план корректен'}), в примере указано {response.get('critic')}")
        elif response["kind"] == "timeout" and response["delay_s"] <= expected["budget"]["duration_s"]["max"]:
            errors.append(f"responses[{index}]: delay_s должен превышать бюджет времени, иначе таймаута не будет")
        elif response["kind"] == "truncated" and response["output_tokens"] != expected["budget"]["output_tokens_per_request"]["max"]:
            errors.append(f"responses[{index}]: truncated обрезает ответ на лимите выходных токенов")
        elif response["kind"] == "provider_error" and "retryable" not in response:
            errors.append(f"responses[{index}]: для сбоя провайдера нужен признак retryable")
        verdicts.append(verdict)

    consumed: list[str] = []
    for verdict in verdicts[: requests["max"]]:
        consumed.append(verdict)
        if verdict == "accepted":
            break
    answer = expected.get("answer")
    if answer and answer["source"] == "model":
        if not consumed or consumed[-1] != "accepted":
            errors.append("Ответ модели требует принятого плана в пределах бюджета запросов")
        elif responses[len(consumed) - 1]["plan"]["template"] != answer["template"]:
            errors.append("answer.template не совпадает с шаблоном принятого плана")
        if requests.get("min", 0) > len(consumed):
            errors.append("budget.model_requests.min больше числа запросов до принятого плана")
    elif answer and requests["max"] > len(consumed):
        errors.append("Заготовленные ответы не покрывают бюджет запросов: на последний запрос модели нет ответа")
    elif not answer and requests["max"] != 0:
        errors.append(f"Исход {expected['outcome']} не обращается к модели: budget.model_requests.max должен быть 0")
    if answer and answer["source"] == "template" and "accepted" in consumed:
        errors.append("При шаблонном ответе принятый план не должен достигаться в пределах бюджета")
    if answer and direction(catalogue.get("change_m")) not in (None, answer["template"]):
        errors.append("answer.template не совпадает с направлением изменения в фикстуре")
    rejections = expected.get("checks", {}).get("critic_rejections")
    if rejections is not None and not rejections.get("min", 0) <= consumed.count("rejected") <= rejections["max"]:
        errors.append("checks.critic_rejections не совпадает с числом отклонённых планов в пределах бюджета")


def _check_data(case: dict, errors: list[str]) -> None:
    data = case["input"]["data"]
    if data["kind"] in ("contract_fixture", "no_data"):
        if set(data) != {"kind"}:
            errors.append(f"Данные {data['kind']} описываются только полем kind")
        if data["kind"] == "no_data" and case["expected"]["budget"]["data_reads"]["max"] != 0:
            errors.append("Без чтения данных budget.data_reads.max должен быть 0")
    elif data["kind"] == "import":
        _check_import(case, errors)
    else:
        _check_mixed(case, errors)


def _activities(reference: str, errors: list[str]):
    fixture_path, pointer = reference.split("#")
    try:
        return list(resolve_pointer(load_fixture(fixture_path), pointer))
    except (FileNotFoundError, AssertionError, KeyError, IndexError, ValueError) as exc:
        errors.append(f"Ссылка на занятия {reference!r} не разрешается: {exc}")
        return None


def _check_import(case: dict, errors: list[str]) -> None:
    data = case["input"]["data"]
    activities = _activities(data["activities_from"], errors)
    results = case["expected"].get("import", {}).get("syncs", [])
    if activities is None:
        return
    known = {activity["id"] for activity in activities}
    if data["source_id"] != case["input"]["request"]["source"]:
        errors.append("data.source_id должен совпадать с источником запроса")
    if len(data["syncs"]) != len(results) or not results:
        errors.append("Число импортов в input.data.syncs и expected.import.syncs должно совпадать и быть ненулевым")
        return
    for index, (script, result) in enumerate(zip(data["syncs"], results)):
        seen: set[str] = set()
        previous: list[str] = []
        repeated = False
        for page in script["pages"]:
            if page == "repeat_previous":
                if not previous:
                    errors.append(f"syncs[{index}]: repeat_previous не может быть первой страницей")
                repeated = True
                break
            unknown = [activity_id for activity_id in page if activity_id not in known]
            if unknown:
                errors.append(f"syncs[{index}]: занятий {unknown} нет в {data['activities_from']}")
            seen.update(page)
            previous = page
        diagnostics = result.get("diagnostics", [])
        if repeated != (result["state"] == "partial" and "REPEATED_PAGE" in diagnostics):
            errors.append(f"syncs[{index}]: повтор страницы даёт state=partial и REPEATED_PAGE, без повтора импорт полный")
        if repeated and result.get("duplicates_skipped") != len(previous):
            errors.append(f"syncs[{index}]: duplicates_skipped должен равняться числу повторённых записей ({len(previous)})")
        if result["records_stored"] != len(seen):
            errors.append(f"syncs[{index}]: records_stored={result['records_stored']} не совпадает с числом уникальных занятий ({len(seen)})")
    if results[-1]["state"] != "complete":
        errors.append("Последний импорт должен быть complete: недельный обзор считается по подтверждённому покрытию")
    if any(result["records_stored"] != results[0]["records_stored"] for result in results):
        errors.append("P2: повторное чтение тех же занятий сохраняет количество записей")


def _check_mixed(case: dict, errors: list[str]) -> None:
    data = case["input"]["data"]
    base = _activities(data["base"], errors)
    if base is None:
        return
    activities = base + data["extra_activities"]
    sources = {activity["source"] for activity in activities}
    if len(sources) < 2:
        errors.append("Для смешения источников в снимке должно быть не меньше двух источников")
    if not sources <= set(case["input"]["profile"]["sources"]):
        errors.append("Источники снимка должны принадлежать профилю входа: смешение источников не подменяет запрет чужого доступа")
    if len({activity["id"] for activity in activities}) != len(activities):
        errors.append("data.extra_activities: id занятия повторяется")
    if case["expected"]["outcome"] != "rejected":
        errors.append("Смешение источников: сравнение запрещено, исход должен быть rejected")


def _check_follow_up(case: dict, categories: set[str], limits: dict, case_schema: dict, errors: list[str]) -> None:
    follow_up = case.get("follow_up")
    if not follow_up:
        if case["expected"]["outcome"] == "clarification":
            errors.append("Уточнение требует follow_up: после ответа создаётся новый запуск")
        return
    if case["expected"]["outcome"] != "clarification":
        errors.append("follow_up допустим только для исхода clarification")
    inner = follow_up["expected"]
    if "follow_up" in inner:
        errors.append("Вложенные уточнения не поддерживаются")
    if inner.get("run") != "new":
        errors.append("follow_up.expected.run должен быть new: при уточнении создаётся новый запуск")
    if inner["outcome"] == "clarification":
        errors.append("Повторный запуск не должен снова требовать уточнения")
    pseudo = {
        **case,
        "contract": follow_up["contract"],
        "input": {
            **case["input"],
            "question": follow_up["input"]["question"],
            "request": follow_up["input"]["request"],
            "data": {"kind": "contract_fixture"},
        },
        "expected": inner,
    }
    pseudo.pop("follow_up")
    errors.extend(f"follow_up: {message}" for message in validate_case(pseudo, categories, limits, case_schema))


def main() -> int:
    try:
        data = read_dataset()
        print(f"[OK] Прочитаны схемы ({len(SCHEMAS)}), manifest, release_targets и примеры ({len(data['cases'])})")
        errors = validate_set([case for _, case in data["cases"]], data["manifest"], data["targets"], data["schemas"])
        titles = {item["id"]: item["title"] for item in data["manifest"]["categories"]}
        categories = set(titles)
        limits = data["targets"].get("limits", {})
        for name, case in data["cases"]:
            problems = validate_case(case, categories, limits, data["schemas"]["case"])
            if not problems:
                problems = selfcheck.check_case(case, data["schemas"]["run-record"])
            if problems:
                print(f"[FAIL] cases/{name}: " + "; ".join(problems), file=sys.stderr)
                return 1
            expected = case["expected"]
            print(
                f"[OK] cases/{name} — {case['id']} · {titles.get(case['category'], case['category'])} · "
                f"{', '.join(case['prd'])} · {expected['outcome']} → {', '.join(expected['states'])} · эталон принят, мутации отклонены"
            )
        if errors:
            print("[FAIL] " + "; ".join(errors), file=sys.stderr)
            return 1
        print("[OK] Обязательные категории, цели выпуска и лимиты совпадают с issue #5 и docs/agents.md; ID уникальны; все категории покрыты")
        print(f"ИТОГ: все {len(data['cases'])} примеров валидны по схеме; ожидаемые факты и ссылки совпадают с фикстурами контракта; оценки независимы от текста ответа.")
        return 0
    except LOAD_ERRORS as exc:
        print(f"[FAIL] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
