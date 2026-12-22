# packages/sync — оркестрация импорта истории (RP-10)

Фоновое чтение истории Garmin MCP в локальную PostgreSQL через `packages/storage`. Служба запускает только чтение `get_activities(start, limit)` с начала истории, сохраняет каждую страницу одной транзакцией до запроса следующей и восстанавливается после сбоев и перезапуска процесса.

Связано с GitHub issue [#11](https://github.com/radik-dav/runpilot/issues/11), PRD P2/P6 и OpenSpec change `garmin-history-m2`. Контракт ответов — в [`docs/contracts/sources.md`](../../docs/contracts/sources.md).

## 1. Настройка

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `RUNPILOT_GARMIN_MCP_COMMAND` | не задана | Команда запуска локального коннектора, например `/bin/sh /ABSOLUTE/PATH/garmy-ai-tool/scripts/run-mcp.sh`. Пока не задана, `SyncService.start()` поднимает `ConnectorNotConfigured`, и запись источника или импорта в базе не создаётся |
| `RUNPILOT_DB_URL` | не задана | Адрес PostgreSQL (см. `packages/storage`) |

Процесс коннектора получает **только белый список переменных** (`connector_env`): `PATH`, `HOME`, `TMPDIR`, `LANG`, `LC_ALL`, `LC_CTYPE`, `TZ` и `GARMIN_*` (`GARMIN_MCP_BIN`, `GARMIN_EMAIL`, `GARMIN_PASSWORD`, `GARMIN_SERVICE_TICKET`, `GARMIN_TOTP_SECRET`, `GARMIN_TOKEN_DIR`). Ни `RUNPILOT_DB_URL`, ни пароль базы, ни другие `RUNPILOT_*` дочернему процессу не передаются.

Реальный коннектор включается только после проверки на обезличенном примере вместе с владельцем проекта. Для локальной проверки без учётных данных используется синтетический stdio-сервер:

```bash
export RUNPILOT_GARMIN_MCP_COMMAND="uv run python -m packages.integrations.synthetic serve --scenario multipage"
```

## 2. Жизненный цикл импорта

`SyncService(repo, *, command=None, timeout=10.0, environ=None, client_factory=GarminMcpStdioClient)`:

- `start(provider="garmin") -> Sync` — создаёт источник при первом обращении, атомарно начинает импорт и запускает поток обхода (`start=0`, `limit=20`, до 20 страниц). Повторный вызов во время работы возвращает тот же импорт без второго потока. По отключённому источнику репозиторий поднимает `SourceNotActive` (HTTP 409).
- `recover() -> int` — при старте приложения переводит оставшиеся `running` в `interrupted` с кодом `process_restarted`.
- `disconnect(source_id)` — атомарно отключает источник и переводит его идущий импорт в `interrupted` с кодом `source_disconnected`; поток обхода останавливается перед записью следующей страницы, уже записанные страницы и покрытие сохраняются.
- `delete(source_id)` — сначала сигнализирует потоку остановиться, затем каскадно удаляет источник, импорты и занятия. Гонка со `write_page` безопасна: запись либо попадает в удаляемую транзакцию, либо завершается `SyncNotRunning`.
- `wait(sync_id, timeout)` и `shutdown(timeout)` — ожидание и остановка фоновых потоков при завершении процесса.

### Состояния и покрытие

| Условие завершения | `state` | `error_code` |
|---|---|---|
| Пустая последняя страница без диагностик | `complete` | `null` |
| Лимит 20 страниц, повтор или пересечение страниц, пропуск записи, резерв времени по зоне профиля (`local_time_assumed`), недопустимая метрика | `partial` | `null` |
| Сбой коннектора или источника (`SOURCE_ERROR`) | `failed` | Категория: `auth_error`, `rate_limited`, `invalid_limit`, `tool_error`, `timeout`, `protocol_error`, `source_error` |
| Отключение или перезапуск процесса | `interrupted` | `source_disconnected` или `process_restarted` |

Диагностики сохраняются в формате контракта `{code, page, count}` в порядке `page_repeated`, `page_overlap`, `duplicate_record`, `invalid_record`, `local_time_assumed`, `invalid_metric`, `page_limit_reached` — без текста ошибок провайдера. Повторённая страница не передаётся обработчику `on_page`, поэтому её записи дополнительно учитываются в `received` и `skipped_duplicate` перед завершением. При пустом `startTimeGmt` обход получает зону профиля `RUNPILOT_TIMEZONE` и сохраняет занятие с диагностикой `local_time_assumed`; покрытие при этом подтверждается.

Покрытие `[covered_from, started_at)` подтверждается, если страницы шли подряд без повторов и пересечений и ни одна запись не пропущена из-за времени или идентификатора. Лимит страниц, сбой после чистых страниц и дубль внутри одной страницы (`in_page_duplicates`, миграция `0005`) подтверждение сохраняют. Время `last_success_at` источника меняется только после `complete` и `partial`.

## 3. Тесты

```bash
PYTHONDONTWRITEBYTECODE=1 uv run python -m unittest discover -s packages/sync/tests -v
```

Модульные тесты проверяют разбор команды, белый список окружения и перевод диагностик. Интеграционные тесты (15 штук) поднимают синтетический MCP stdio-сервер и управляемый клиент на изолированных базах `runpilot_test_*`. Без доступной PostgreSQL они пропускаются с явным сообщением и подсказкой `docker compose up -d`.

В журнал пишутся только идентификатор импорта, конечное состояние, число сохранённых записей и имя класса ошибки — без адреса базы, команд коннектора и исходных текстов ответов провайдера.
