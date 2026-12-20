# Tasks

## 1. Хранение запусков — RP-18 / [GitHub #21](https://github.com/radik-dav/runpilot/issues/21)

- [x] 1.1 RP-18: добавить `migrations/0006_runs.sql` с таблицами `runs`, `run_events`, `evidence`, `feedback` по `docs/data-model.md` (составные FK с `user_id`, каскад от `sources`, `PK(run_id, seq)`, `PK(run_id)` у оценки) и реализовать репозиторий запусков в `packages/storage` с PostgreSQL- и in-memory-реализациями общего протокола; проверка — `PYTHONDONTWRITEBYTECODE=1 uv run python -m unittest discover -s packages/storage/tests` зелёный, включая каскадное удаление запусков при удалении источника и повторную оценку.
- [x] 1.2 RP-18: реализовать метод отметки зависших `queued`/`running` запусков как `interrupted` при старте и добавить HTTP-тесты отсутствия 500 при отсутствии базы; проверка — тесты репозитория на PostgreSQL и in-memory проходят.

## 2. Аналитик, Narrator и Critic — RP-19 / [GitHub #22](https://github.com/radik-dav/runpilot/issues/22), параллельно с группой 1

- [x] 2.1 RP-19: создать `packages/agents` с детерминированным построением каталога фактов и ссылок из `compare_weeks` по словарю `evals/facts.py` (исключение `null`-фактов и процента при нулевой базе); проверка — модульные тесты на фикстурах M1 совпадают с `evidence` контракта.
- [x] 2.2 RP-19: реализовать шаблонную сводку `weekly-overview@1` (`increase`, `decrease`) и детерминированного Critic (неизвестный ключ, неверное направление, запрет процента при нулевой базе, чужая или несовпадающая ссылка); проверка — тесты Critic отклоняют испорченные планы и принимают эталонные из `evals/selfcheck.py`.

## 3. Оркестратор и адаптер LLM — RP-20 / [GitHub #23](https://github.com/radik-dav/runpilot/issues/23), после групп 1 и 2

- [x] 3.1 RP-20: реализовать `packages/llm` (`DisabledNarrator`, `ScriptedNarrator` для `evals/`, `HttpNarrator` с включением только через `RUNPILOT_LLM_*` и фильтром запрещённых полей полезной нагрузки); проверка — модульные тесты подтверждают отсутствие ключей/названий/координат в payload и отключение по умолчанию.
- [x] 3.2 RP-20: реализовать `RunOrchestrator` с фоновым выполнением, состояниями `queued`/`running`/`completed`/`partial`/`needs_input`/`failed`/`cancelled`/`interrupted`, бюджетами (20 с, ≤2 запроса модели, ≤4 чтений, ≤500 токенов) и записью событий `started`/`step`/`warning`/`result`/`done` в журнал; проверка — модульные тесты на синтетических снимках покрывают полный снимок, пропуски без модели, уточнение, смешение источников, чужое занятие, таймаут, сбой и двукратную ошибку формата.

## 4. HTTP API и SSE — RP-21 / [GitHub #24](https://github.com/radik-dav/runpilot/issues/24), после группы 3

- [x] 4.1 RP-21: добавить `POST /api/v1/runs` (202 + `run_id`, валидация источника/спорта/недели и `needs_input`), `GET /api/v1/runs/{id}` и `POST /api/v1/runs/{id}/feedback`; проверка — HTTP-тесты на живом uvicorn для демо и PostgreSQL возвращают корректные состояния и ошибки 404/422/503.
- [x] 4.2 RP-21: реализовать SSE-маршрут `GET /api/v1/runs/{id}/events` с монотонным `seq` и досылкой событий по `Last-Event-ID` (или `?after_seq=`); проверка — HTTP-тест потока подтверждает порядок событий и отсутствие повторов при переподключении.

## 5. Прогон набора оценок — RP-22 / [GitHub #25](https://github.com/radik-dav/runpilot/issues/25), после группы 4

- [x] 5.1 RP-22: реализовать адаптер `evals/` к реальному `RunOrchestrator` (с `ScriptedNarrator` и журналом чтений) и HTTP API, добавить команду `python -m evals.run` и тесты в `evals/tests/`; проверка — отчёт `evals.score.release_report` по всем 20 примерам достигает 100 % верных чисел и ссылок, 0 чужих чтений и ≥18/20 верных исходов.

## 6. Интерфейс и сквозная проверка M4 — RP-23 / [GitHub #26](https://github.com/radik-dav/runpilot/issues/26), после группы 4

- [x] 6.1 RP-23: добавить в SvelteKit компонент `ExplanationPanel.svelte` (запуск объяснения, SSE-шаги без скрытых рассуждений, ответ с пометкой модель/шаблон и ссылками на день/занятие, состояния `partial` и `needs_input`, оценка с причинами) и модульные тесты `node --test`; проверка — `cd apps/web && npm run check && npm run build` и `node --test` зелёные.
- [x] 6.2 RP-23: пройти браузерные сценарии M4 через Playwright (шаблон без ключа, открытие подтверждения, отрицательная оценка с причиной, каскадное исчезновение запусков после удаления источника), обновить `README.md`, `apps/web/README.md`, `docs/architecture.md`, `docs/agents.md` и статус M4 в `docs/roadmap.md`; проверка — все наборы тестов проекта зелёные, документированные команды выполняются.

## Workflow follow-up

- Провести независимое ревью соответствия P3, P4, P5 и P6, исправить замечания, сделать коммит и PR.
- После ревью заархивировать `agent-explanations-m4` через `openspec-archive-change` и проверить результат через `openspec validate --archived --strict`.
