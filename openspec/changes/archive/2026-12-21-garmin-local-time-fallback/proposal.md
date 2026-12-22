# Proposal

## Why

Проверка реального коннектора `garmy-ai-tool` 0.2.0 на локальной истории показала, что Garmin Connect в выдаче `get_activities` возвращает `startTimeGmt = null` у всех проверенных записей (20 из 20), передавая только местное время `startTimeLocal` без часового пояса. Текущий нормализатор пропускает такие записи с `MISSING_UTC_TIME`, поэтому реальный импорт сохраняет 0 занятий. Владелец проекта выбрал резервную интерпретацию местного времени в зоне профиля `RUNPILOT_TIMEZONE` с видимой диагностикой допущения.

## What Changes

- При отсутствии `startTimeGmt` нормализатор интерпретирует `startTimeLocal` (формат `YYYY-MM-DD HH:MM:SS` или ISO 8601) в зоне профиля `RUNPILOT_TIMEZONE` (по умолчанию `Europe/Moscow`), сохраняет занятие с диагностикой `LOCAL_TIME_ASSUMED` и помечает обход неполным (`partial`).
- Если зона профиля не передана вызывающей стороной, сохраняется прежнее строгое поведение (пропуск с `MISSING_UTC_TIME`).
- В контракт импорта добавляется диагностика `local_time_assumed` (код, страница, число записей); она не отменяет подтверждение покрытия, но переводит импорт в `partial`. При последующем импорте с заполненным `startTimeGmt` время старта уточняется по UTC через upsert.
- Обновляются `packages/integrations`, `packages/sync`, JSON Schema контракта, `docs/contracts/sources.md`, `packages/integrations/README.md` и `docs/architecture.md`.

**Границы изменения:** операции записи в Garmin по-прежнему запрещены; личные тренировки и координаты в Git не попадают; глубокая пагинация за пределы 20 страниц не входит в это изменение.

Связанные идентификаторы: PRD P2, P5; [GitHub #28](https://github.com/radik-dav/runpilot/issues/28).

## Capabilities

### New Capabilities

- Нет.

### Modified Capabilities

- `garmin-history`: резервное преобразование `startTimeLocal` в UTC по зоне профиля при пустом `startTimeGmt`.
- `source-sync`: учёт диагностики `local_time_assumed` в прогрессе и итоге импорта.

## Impact

- `packages/integrations/normalize.py`, `traverse.py`, `models.py`, `synthetic.py`, `README.md` и тесты.
- `packages/sync/service.py`, `diagnostics.py`, `README.md` и тесты.
- `docs/contracts/sources.md`, `docs/contracts/schemas/sync-response.schema.json`, `source-response.schema.json`, `docs/contracts/verify.py` и фикстуры.
- `docs/architecture.md`.
