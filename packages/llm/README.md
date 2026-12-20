# packages/llm — адаптер модели Narrator

Адаптер модели для объяснения недели (RP-20, GitHub issue #23) на стандартной библиотеке Python.
Narrator выбирает допустимые ключи фактов и шаблон изложения, а числа и ссылки всегда подставляет
сервер. Внешний провайдер выключен по умолчанию и включается только явной настройкой `RUNPILOT_LLM_*`.

## Протокол

```python
from packages.llm import NarratorModel, ModelPlan, build_payload

plan: ModelPlan = narrator.complete(build_payload(facts), max_tokens=500, timeout_s=20.0)
```

`ModelPlan` — неизменяемый план `template`, `fact_keys`, `evidence`, `model_version`,
`output_tokens` и `cost`. Ошибки — `ModelDisabled`, `ProviderError` (`retryable`), `ModelTimeout`,
`InvalidModelResponse` (включая обрезанный по токенам ответ) и `ModelPayloadError`.

## Реализации

- `DisabledNarrator` — модель выключена: `complete` сразу поднимает `ModelDisabled`, запросов ноль.
- `ScriptedNarrator(responses, *, model_version="scripted@1")` — отвечает заготовками строго по очереди
  для тестов и `evals/`; поддерживает `plan`, `timeout`, `provider_error`, `truncated` и `invalid_format`.
- `HttpNarrator(provider, model, api_key, base_url)` — `POST {base_url}/chat/completions` через
  `urllib.request` с таймаутом из бюджета запуска. `HttpNarrator.from_env()` возвращает `None`,
  пока не заданы все `RUNPILOT_LLM_PROVIDER`, `RUNPILOT_LLM_MODEL`, `RUNPILOT_LLM_API_KEY` и
  `RUNPILOT_LLM_BASE_URL`.

## Полезная нагрузка

`build_payload(facts)` строит `{"facts": {fact_key: value}, "templates": ["increase", "decrease"]}`.
Перед отправкой `HttpNarrator` проверяет нагрузку через `validate_payload`: ключи фактов должны
входить в словарь `packages.agents.facts.VOCABULARY`, значения — числа либо списки строк, шаблоны —
только `increase`/`decrease`, а имена ключей не должны содержать названий, координат, токенов
и идентификаторов. Нарушение поднимает `ModelPayloadError` до обращения к сети.

## Проверка

```sh
PYTHONDONTWRITEBYTECODE=1 uv run python -m unittest discover -s packages/llm/tests -v
```

Тесты проверяют отключение по умолчанию, порядок заготовок, ошибки модели, фильтр полезной
нагрузки и отправку/разбор HTTP-ответа на локальном сервере.
