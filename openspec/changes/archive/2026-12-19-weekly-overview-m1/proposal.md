# Proposal

## Why

Текущее демо возвращает только текущую дневную серию и разницу объёма, а пользователю нужны две сопоставимые недели с проверяемыми занятиями и явными пробелами данных. Изменение синхронизирует контракт, расчёты, клиент и проверки до начала параллельной реализации M1.

## What Changes

- Зафиксировать `GET /api/v1/weeks`, дневные поля обеих недель, полноту, evidence, ошибки и синтетические фикстуры.
- Реализовать детерминированное сравнение недель на занятиях в `packages/activities`.
- Добавить в `apps/web` выбор недели, сравнение серий и раскрытие занятий дня.
- Подготовить 20 синтетических eval-задач с независимой проверкой чисел, ссылок и доступа.
- Подключить расчёт и клиент к новому маршруту и проверить сквозной демо-сценарий.

## Capabilities

### New Capabilities

- `weekly-comparison`: сравнение двух календарных недель одного источника и вида спорта, включая агрегаты, полноту данных и ссылки на подтверждающие занятия.

### Modified Capabilities

Нет.

## Impact

- Критерии PRD: P1, P3, P5.
- Roadmap: RP-01, RP-02, RP-04, RP-05, RP-06; этап M1.
- GitHub issues: [#1](https://github.com/radik-dav/runpilot/issues/1), [#3](https://github.com/radik-dav/runpilot/issues/3), [#4](https://github.com/radik-dav/runpilot/issues/4), [#5](https://github.com/radik-dav/runpilot/issues/5), [#6](https://github.com/radik-dav/runpilot/issues/6).
- Orca Run: `run_7c78bf27a822`; существующий DAG сохраняется.
- Области реализации: `docs/contracts`, `packages/activities`, `apps/web`, `evals`, `apps/api`.
- Документы для синхронизации: `docs/PRD.md`, `docs/architecture.md`, `docs/data-model.md`, `docs/agents.md`, `docs/roadmap.md`.
- Существующий `/api/week` сохраняется до завершения миграции клиента.
