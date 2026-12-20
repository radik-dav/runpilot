# packages/agents — детерминированное ядро объяснений недели

Аналитик, Narrator и Critic MVP (RP-19, GitHub issue #22) как чистые функции на стандартной
библиотеке Python 3.11+: без сети, базы данных, FastAPI и LLM. Пакет строит каталог фактов
и ссылок из снимка `compare_weeks`, отдаёт шаблонную сводку `weekly-overview@1` и проверяет
план Narrator по словарю [`evals/facts.py`](../../evals/facts.py) и контракту
[`docs/contracts/weeks.md`](../../docs/contracts/weeks.md).

## Публичные функции

```python
from packages.agents import build_catalog, check_plan, render_template

catalog = build_catalog(weeks_body)                     # Catalogue: facts, evidence, own_activity_ids
codes = check_plan(plan, catalog, expected_source="demo")  # list[str]: пусто — план принят
answer = render_template(catalog, sport="run", week="2026-12-07")  # RenderedAnswer: text, template, evidence
```

- `build_catalog(weeks_body: Mapping) -> Catalogue` — опубликованные факты (`key -> value`,
  без `None`), подтверждения `evidence` (`fact_key -> list[activity_id]`, только непустые)
  и множество `own_activity_ids`. При `dynamics_available=False` факты `change_m`,
  `change_percent` и вклады дней не публикуются.
- `check_plan(plan: Mapping, catalog: Catalogue, *, expected_source: str) -> list[str]` —
  коды `unknown_fact_key`, `wrong_direction`, `zero_base_percent`, `foreign_link`,
  `evidence_mismatch`, `missing_required_fact`; пустой список означает принятие плана.
- `render_template(catalog: Catalogue, *, sport: str, week: str, language: str = "ru") -> RenderedAnswer` —
  детерминированная русская сводка для `increase`, `decrease` и нейтральной формулировки
  при `change_m == 0`; метры переводятся в километры только при отображении.

Словарь фактов — `VOCABULARY`, шаблоны — `TEMPLATES = ("increase", "decrease")`,
версия — `TEMPLATE_VERSION = "weekly-overview@1"`.

## Оркестратор запусков

`packages/agents/orchestrator.py` — `RunOrchestrator`, который связывает снимок `compare_weeks`,
хранилище `RunStore`, Critic и адаптер модели `packages.llm`:

```python
from packages.agents.orchestrator import RunOrchestrator
from packages.llm import ScriptedNarrator
from packages.storage.run_store import InMemoryRunStore

orchestrator = RunOrchestrator(store, narrator=ScriptedNarrator([...]), weeks_provider=provider)
run = orchestrator.submit("demo", sport="run", week="2026-12-07")  # queued → фоновый поток
orchestrator.wait(run.id)
```

- `submit(source, sport=None, week=None, question=None) -> Run` создаёт запись `queued` и выполняет
  запуск в фоновом потоке; `recover()` отмечает зависшие `queued`/`running` как `interrupted`.
- Состояния: `queued → running → completed | partial | needs_input | failed` (плюс `cancelled`,
  `interrupted` при перезапуске). Исходы: `answer`, `gaps`, `clarification`, `rejected`, `unavailable`.
- Бюджеты: 20 секунд, ≤2 запросов модели, ≤4 чтений данных, ≤500 выходных токенов на запрос.
- События журнала `started → step → warning → result → done` с монотонным `seq`; метрики
  (`duration_s`, `model_requests`, `data_reads`, `max_output_tokens`, `cost`) — в `runs.metrics`,
  а `answer_source`, `template`, `facts`, `evidence`, `error`, `clarification`, `access`
  (`reads`, `object_sources`, `model_payload_forbidden`) и `checks.critic_rejections` — в `runs.result`.
- Смешение источников отклоняется `mixed_sources`; неполное покрытие даёт `partial` без модели;
  при сбое, таймауте, ошибке формата или исчерпании бюджета возвращается проверенный шаблон
  `weekly-overview@1`.

## Проверка

```sh
PYTHONDONTWRITEBYTECODE=1 uv run python -m unittest discover -s packages/agents/tests -v
```

Тесты сверяют каталог с `evals.facts.fact_value` и `true_links` на всех фикстурах
`docs/contracts/fixtures/weeks/`, проверяют приём и отклонение планов Critic и текст
шаблонных сводок для роста, снижения и нулевой базы.
