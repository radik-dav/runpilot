"""Адаптер модели Narrator: протокол выбора фактов и шаблона без генерации чисел.

Narrator выбирает допустимые ключи фактов и шаблон изложения, а числа и ссылки всегда
подставляет сервер. Полезная нагрузка модели — только обезличенные ключи и значения фактов
и список допустимых шаблонов: без названий занятий, координат, токенов и идентификаторов.
Внешний провайдер выключен по умолчанию и включается только явной настройкой `RUNPILOT_LLM_*`.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from packages.ai_trace import token_count
from packages.agents.facts import TEMPLATES, VOCABULARY

PROVIDER_ENV = "RUNPILOT_LLM_PROVIDER"
MODEL_ENV = "RUNPILOT_LLM_MODEL"
API_KEY_ENV = "RUNPILOT_LLM_API_KEY"
BASE_URL_ENV = "RUNPILOT_LLM_BASE_URL"
_ENV_NAMES = (PROVIDER_ENV, MODEL_ENV, API_KEY_ENV, BASE_URL_ENV)

# Поля, которых не должно быть в полезной нагрузке модели: имена, координаты, секреты и ID.
# Короткие составные части координат (`lat`, `lon`, `coord`) намеренно опущены, чтобы не
# ловить ложные совпадения вроде «template»; координаты закрываются полными словами.
FORBIDDEN_FIELDS = (
    "name",
    "title",
    "label",
    "latitude",
    "longitude",
    "coordinate",
    "token",
    "api_key",
    "secret",
    "password",
    "authorization",
    "access_token",
    "refresh_token",
    "user_id",
    "profile_id",
    "db_url",
    "dsn",
    "database",
)


@dataclass(frozen=True, slots=True)
class ModelPlan:
    """План Narrator: шаблон, выбранные ключи фактов и ссылки на занятия.

    `model_version`, `output_tokens` и `cost` берутся из ответа адаптера; для шаблона
    оркестратор не создаёт `ModelPlan` (запросов к модели не было).
    """

    template: str
    fact_keys: list[str]
    evidence: dict[str, list[str]]
    model_version: str
    output_tokens: int
    cost: float
    input_tokens: int | None = None
    reported_output_tokens: int | None = None


class NarratorModel(Protocol):
    """Протокол адаптера модели: один запрос `complete` на выбор плана ответа."""

    def complete(self, payload: Mapping[str, object], *, max_tokens: int, timeout_s: float) -> ModelPlan: ...


class NarratorError(Exception):
    """Базовая ошибка адаптера модели."""


class ModelDisabled(NarratorError):
    """Модель выключена: запросов к провайдеру не было."""


class ProviderError(NarratorError):
    """Сбой провайдера; `retryable` разрешает повтор в пределах бюджета."""

    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


class ModelTimeout(NarratorError):
    """Провайдер не ответил в пределах бюджета времени запуска."""


class InvalidModelResponse(NarratorError):
    """Нечитаемый план: не JSON, обрезан по токенам или не проходит типы."""

    def __init__(self, message: str = "Нечитаемый план модели", *, output_tokens: int = 0,
                 input_tokens: int | None = None, reported_output_tokens: int | None = None) -> None:
        super().__init__(message)
        self.output_tokens = output_tokens
        self.input_tokens = input_tokens
        self.reported_output_tokens = reported_output_tokens


class ModelPayloadError(NarratorError):
    """Полезная нагрузка содержит запрещённые поля и не отправляется."""


def build_payload(facts: Mapping[str, object], *, templates: tuple[str, ...] = TEMPLATES) -> dict[str, Any]:
    """Обезличенная нагрузка модели: словарь фактов `{fact_key: value}` и допустимые шаблоны."""
    return {"facts": dict(facts), "templates": list(templates)}


def _anonymized(value: object) -> bool:
    if isinstance(value, bool) or isinstance(value, (int, float)):
        return True
    if isinstance(value, (list, tuple)):
        return all(isinstance(item, str) for item in value)
    return False


def _forbidden_name(key: str) -> bool:
    lowered = key.lower()
    return any(field in lowered for field in FORBIDDEN_FIELDS)


def validate_payload(payload: Mapping[str, object]) -> list[str]:
    """Возвращает имена запрещённых полей полезной нагрузки; пусто — нагрузка чистая.

    Проверяются имена ключей рекурсивно, принадлежность ключей фактов словарю `VOCABULARY`,
    обезличенность значений (числа либо списки строк) и допустимость шаблонов.
    """
    problems: list[str] = []

    def walk_keys(node: object) -> None:
        if isinstance(node, Mapping):
            for key, value in node.items():
                if _forbidden_name(str(key)):
                    problems.append(str(key))
                walk_keys(value)
        elif isinstance(node, (list, tuple)):
            for item in node:
                walk_keys(item)

    if not isinstance(payload, Mapping):
        return ["payload"]
    walk_keys(payload)

    for key in set(payload) - {"facts", "templates"}:
        problems.append(str(key))
    facts = payload.get("facts")
    if isinstance(facts, Mapping):
        for key, value in facts.items():
            if key not in VOCABULARY:
                problems.append(str(key))
            elif not _anonymized(value):
                problems.append(str(key))
    templates = payload.get("templates")
    if templates is not None and (
        not isinstance(templates, (list, tuple)) or any(item not in TEMPLATES for item in templates)
    ):
        problems.append("templates")

    return sorted(set(problems))


class DisabledNarrator:
    """Модель выключена: `complete` сразу сообщает об отключении, запросов ноль."""

    def complete(self, payload: Mapping[str, object], *, max_tokens: int, timeout_s: float) -> ModelPlan:
        raise ModelDisabled(f"Модель отключена: задайте {', '.join(_ENV_NAMES)} для включения")


def _scripted_response(response: Mapping[str, object], *, model_version: str) -> ModelPlan:
    kind = response.get("kind")
    if kind == "plan":
        plan = response["plan"]
        fact_keys = [str(key) for key in plan.get("fact_keys", [])]
        evidence = {str(key): [str(activity_id) for activity_id in ids] for key, ids in (plan.get("evidence") or {}).items()}
        output_tokens = int(response.get("output_tokens", len(fact_keys) + 3))
        return ModelPlan(
            template=str(plan["template"]),
            fact_keys=fact_keys,
            evidence=evidence,
            model_version=model_version,
            output_tokens=output_tokens,
            cost=float(response.get("cost", 0.0)),
        )
    if kind == "timeout":
        raise ModelTimeout("Модель не ответила в пределах бюджета времени")
    if kind == "provider_error":
        raise ProviderError("Сбой провайдера", retryable=bool(response.get("retryable", True)))
    if kind == "truncated":
        raise InvalidModelResponse("Ответ модели обрезан по лимиту выходных токенов", output_tokens=int(response.get("output_tokens", 0)))
    if kind == "invalid_format":
        raise InvalidModelResponse("Ответ модели не является читаемым планом")
    raise InvalidModelResponse(f"Неизвестная заготовка ответа {kind!r}")


class ScriptedNarrator:
    """Модель на заготовках: отвечает строго по очереди для тестов и `evals/`.

    Заготовка — объект `{"kind": "plan"|"timeout"|"provider_error"|"truncated"|"invalid_format", ...}`;
    очередь расходуется по одному ответу на вызов `complete`, как в `evals/cases/*.json`.
    """

    def __init__(self, responses: list[Mapping[str, object]], *, model_version: str = "scripted@1") -> None:
        self._queue = [dict(response) for response in responses]
        self._model_version = model_version

    @property
    def remaining(self) -> int:
        return len(self._queue)

    def complete(self, payload: Mapping[str, object], *, max_tokens: int, timeout_s: float) -> ModelPlan:
        if not self._queue:
            raise ProviderError("Заготовки ScriptedNarrator исчерпаны", retryable=False)
        return _scripted_response(self._queue.pop(0), model_version=self._model_version)


class HttpNarrator:
    """HTTP-адаптер провайдера: включается только явной настройкой всех `RUNPILOT_LLM_*`.

    Запрос `POST {base_url}/chat/completions` отправляется через `urllib.request` с таймаутом
    из бюджета запуска; перед отправкой нагрузка проверяется на отсутствие запрещённых полей.
    """

    def __init__(self, *, provider: str, model: str, api_key: str, base_url: str) -> None:
        if not all((provider, model, api_key, base_url)):
            raise ValueError("HttpNarrator требует provider, model, api_key и base_url")
        self._provider = provider
        self._model = model
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")

    @property
    def model_name(self) -> str:
        return self._model

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "HttpNarrator | None":
        """Адаптер по `RUNPILOT_LLM_*`; `None`, если хоть одна переменная не задана (выключено)."""
        env = os.environ if environ is None else environ
        values = {name: (env.get(name) or "").strip() for name in _ENV_NAMES}
        if not all(values.values()):
            return None
        return cls(
            provider=values[PROVIDER_ENV],
            model=values[MODEL_ENV],
            api_key=values[API_KEY_ENV],
            base_url=values[BASE_URL_ENV],
        )

    def complete(self, payload: Mapping[str, object], *, max_tokens: int, timeout_s: float) -> ModelPlan:
        problems = validate_payload(payload)
        if problems:
            raise ModelPayloadError(f"Полезная нагрузка содержит запрещённые поля: {', '.join(problems)}")
        if timeout_s <= 0:
            raise ModelTimeout("Бюджет времени запуска исчерпан до запроса модели")
        body = json.dumps(
            {
                "model": self._model,
                "max_tokens": max_tokens,
                "messages": [{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            f"{self._base_url}/chat/completions",
            data=body,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self._api_key}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout_s) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise ProviderError(f"Провайдер вернул HTTP {exc.code}", retryable=500 <= exc.code < 600) from exc
        except urllib.error.URLError as exc:
            raise ProviderError(f"Провайдер недоступен: {exc.reason}", retryable=True) from exc
        except (TimeoutError, OSError) as exc:
            raise ModelTimeout("Провайдер не ответил в пределах бюджета времени") from exc
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise InvalidModelResponse("Нечитаемый ответ провайдера") from exc
        return self._parse(data)

    def _parse(self, data: Mapping[str, object]) -> ModelPlan:
        usage = data.get("usage") if isinstance(data, Mapping) else None
        usage = usage if isinstance(usage, Mapping) else {}
        input_tokens = token_count(usage.get("prompt_tokens"))
        reported_output_tokens = token_count(usage.get("completion_tokens"))
        output_tokens = reported_output_tokens if reported_output_tokens is not None else 0
        token_meta = {"input_tokens": input_tokens, "output_tokens": output_tokens,
                      "reported_output_tokens": reported_output_tokens}
        try:
            content = data["choices"][0]["message"]["content"]
            plan = json.loads(content) if isinstance(content, str) else content
            template = plan["template"]
            fact_keys = [str(key) for key in plan.get("fact_keys", [])]
            evidence = {str(key): [str(activity_id) for activity_id in ids] for key, ids in (plan.get("evidence") or {}).items()}
            cost = float(usage.get("cost", 0.0))
        except (KeyError, IndexError, TypeError, ValueError, AttributeError, json.JSONDecodeError) as exc:
            raise InvalidModelResponse("Нечитаемый ответ провайдера", **token_meta) from exc
        if template not in TEMPLATES:
            raise InvalidModelResponse(f"Неизвестный шаблон {template!r}", **token_meta)
        if not isinstance(fact_keys, list) or not all(isinstance(key, str) for key in fact_keys):
            raise InvalidModelResponse("fact_keys должен быть списком строк", **token_meta)
        return ModelPlan(
            template=template,
            fact_keys=fact_keys,
            evidence=evidence,
            model_version=self._model,
            output_tokens=output_tokens,
            cost=cost,
            input_tokens=input_tokens,
            reported_output_tokens=reported_output_tokens,
        )
