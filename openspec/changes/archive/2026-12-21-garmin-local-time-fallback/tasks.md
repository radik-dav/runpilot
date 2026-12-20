# Tasks

## 1. Нормализатор и обход — `packages/integrations`

- [x] 1.1 Добавить опциональный `fallback_timezone` в `normalize_activity` и `traverse_activities`: преобразование `startTimeLocal` через `ZoneInfo` в UTC с диагностикой `LOCAL_TIME_ASSUMED` и `partial=True`, сохранение строгого режима без зоны; проверка — `PYTHONDONTWRITEBYTECODE=1 uv run python -m unittest discover -s packages/integrations/tests` зелёный, включая новые кейсы смещения зоны и строгого режима.
- [x] 1.2 Добавить синтетический сценарий с записями без `startTimeGmt` и обновить `packages/integrations/README.md` (закрыть открытый вопрос о полноте `startTimeGmt`); проверка — `uv run python -m packages.integrations verify --scenario all` возвращает 0.

## 2. Оркестрация и контракт — `packages/sync` и `docs/contracts`

- [x] 2.1 Передавать зону профиля из `SyncService` в обход и переводить `LOCAL_TIME_ASSUMED` в контрактную диагностику `local_time_assumed` (обновить `docs/contracts/sources.md`, схемы `sync-response`/`source-response`, `verify.py` и фикстуру); проверка — `docs/contracts/verify.py` и `PYTHONDONTWRITEBYTECODE=1 uv run python -m unittest discover -s packages/sync/tests` зелёные: импорт страницы без GMT сохраняет занятия, завершается `partial` с `local_time_assumed` и подтверждает покрытие.
- [x] 2.2 Обновить `docs/architecture.md` и прогнать все наборы тестов проекта (`activities`, `integrations`, `storage`, `sync`, `agents`, `llm`, `api`, `evals`, `verify.py`); проверка — все наборы зелёные, `openspec validate garmin-local-time-fallback --type change --strict` проходит.

## Workflow follow-up — [GitHub #28](https://github.com/radik-dav/runpilot/issues/28)

- Проверить реальный импорт Garmin на локальной базе вместе с владельцем, сделать ревью, коммит и PR.
- После проверок заархивировать `garmin-local-time-fallback` через `openspec-archive-change`.
