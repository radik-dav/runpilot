# packages/integrations — нормализация Garmin MCP (RP-03)

Пакет преобразует страницы `get_activities` из Garmin MCP в канонические занятия RunPilot (`docs/data-model.md`, таблица `activities`). Модуль не хранит секреты, не вызывает операций записи и не передаёт названия занятий, координаты или сырые ответы провайдера в нормализованную модель и диагностику.

Связано с GitHub issue [#2](https://github.com/radik-dav/runpilot/issues/2), PRD P2 и OpenSpec change `garmin-mcp-normalization`.

## 1. Подтверждённый stdio-контракт `garmy-ai-tool`

Источник: приватный репозиторий [`radik-dav/garmy-ai-tool`](https://github.com/radik-dav/garmy-ai-tool), версия **0.2.0**, ветка `master`, commit `bf7b4b6ada294cf81b133c6c5e22b9bafcc80a58` (`Merge pull request #23 ... chore: выпуск v0.2.0 с бинарником Garmin MCP`). Изучен только исходный код через GitHub API; обращений к аккаунту Garmin и чтения токенов не выполнялось.

Изученные файлы и наблюдаемые факты:

| Файл в `garmy-ai-tool` | Что подтверждено |
|---|---|
| `Cargo.toml` | `version = "0.2.0"`, MCP SDK `rmcp = "=3.5.1"` (`transport-io`), `chrono 0.4` |
| `src/main.rs` | Точка входа запускает `mcp::serve(config)`; логи `tracing` пишутся только в `stderr` |
| `scripts/run-mcp.sh` | Запускает `$GARMIN_MCP_BIN` либо `target/release/garmy-ai-tool` из корня репозитория |
| `src/config.rs` | Учётные данные (`GARMIN_EMAIL`/`GARMIN_PASSWORD` или `GARMIN_SERVICE_TICKET`) читает сам коннектор из локального `.env` / окружения |
| `src/mcp/server.rs` | `rmcp::transport::stdio()` — JSON-RPC 2.0 поверх stdin/stdout, сообщения разделены `\n`. В `ActivityArgs`: `start` (по умолчанию `0`), `limit` (по умолчанию `20`, схема `1..=50`). При `limit == 0` или `limit > 50` возвращается ошибка инструмента `limit должен быть от 1 до 50` |
| `src/mcp/mod.rs` | `handle_get_activities` сериализует `Vec<Activity>` через `serde_json::to_value` без дополнительного переименования |
| `src/api/activities.rs` | Чтение идёт через GET `/activitylist-service/activities/search/activities?start={start}&limit={limit}` |
| `src/models/activity.rs` | На `Activity` и `ActivityType` стоит `#[serde(rename_all = "camelCase")]` |
| `tests/mcp_protocol.rs` | Успешный ответ: `structuredContent.activities` (плюс текстовая копия в `content`). Ошибка: `isError = true`, `structuredContent.error` |

### Вызов `get_activities(start, limit)`

1. Запустить процесс коннектора и выполнить MCP-handshake: `initialize` (`protocolVersion: "2025-11-25"`, сервер согласовывает версию) → уведомление `notifications/initialized`.
2. Вызывать **только** `tools/call` с `name = "get_activities"` и аргументами `{"start": 0, "limit": 20}`.
3. Начальные параметры обхода — `start=0`, `limit=20`. Допустимый размер страницы — от **1 до 50**.
4. После каждой непустой страницы увеличивать `start` на **число полученных элементов** (`start += len(activities)`), а не на `limit` и не на число нормализованных записей.
5. Ограничить обход **20 страницами** (`max_pages=20`). При достижении лимита или сбое MCP покрытие помечается неполным (`partial=True`).
6. Обнаруживать повтор страницы по идентификаторам `activityId`:
   - если все идентификаторы очередной непустой страницы уже встречались в текущем обходе — обход останавливается с диагностикой `REPEATED_PAGE`, дубликаты не создаются, `partial=True`;
   - при частичном пересечении уже виденные `activityId` пропускаются (`duplicates_skipped`), новые записи обрабатываются, смещение растёт на полный размер полученной страницы, но покрытие помечается неполным (`partial=True`) с диагностикой `OVERLAPPING_PAGE`: смещение окна выдачи могло пропустить записи между страницами (например, при переходе `0 → 20 → 27` записи 25 и 26 оказываются непрочитанными).
7. Пустая страница (`activities: []`) завершает обход без дополнительных вызовов.
8. До подтверждения порядка выдачи обход **не** завершается по первой старой записи.

### Сериализация полей Garmin

Из-за `rename_all = "camelCase"` MCP v0.2.0 отдаёт поля в camelCase (в документации RunPilot они упоминаются в snake_case). Нормализатор принимает оба варианта имён:

| Garmin MCP (`structuredContent.activities[]`) | Тип в Rust | Поле RunPilot | Правило преобразования |
|---|---|---|---|
| `activityId` / `activity_id` | `u64` | `external_id` (`text`) | Строковое представление неотрицательного целого (`900000000001` → `"900000000001"`). Некорректный ID → пропуск записи, `INVALID_ACTIVITY_ID`, `partial=True` |
| `startTimeGmt` / `start_time_gmt` | `Option<String>` | `started_at` (`timestamptz`) | Приводится к UTC: naive-строка GMT (`"2026-12-14T04:30:00.0"` или с пробелом) считается UTC, `Z` и явное смещение (`-05:00`) конвертируются в UTC |
| `startTimeLocal` / `start_time_local` | `Option<String>` | — (не сохраняется) | Если `startTimeGmt` отсутствует, местное время **не** используется для угадывания зоны: запись пропускается с `MISSING_UTC_TIME` и `partial=True` |
| `activityType.typeKey` / `activity_type.type_key` | `Option<String>` | `sport` (`text`) | Известные беговые ключи (`running`, `trail_running`, `treadmill_running`, …) → `run`; велосипедные (`cycling`, `road_biking`, `mountain_biking`, `indoor_cycling`, …) → `bike`; отсутствующий или неизвестный тип → `other` |
| `distance` | `Option<f64>` | `distance_m` (`numeric(12,2)`) | Метры, `Decimal` с точностью `0.01`. `null` → `NULL`; отрицательное/нечисловое → `NULL` + `INVALID_METRIC` + `partial=True` |
| `duration` | `Option<f64>` | `duration_s` (`numeric(12,2)`) | Секунды, **строго из `duration`**. `movingDuration` и `elapsedDuration` игнорируются |
| `activityName`, пульс, каденс, координаты, сырой JSON | — | — | Не копируются в `NormalizedActivity` и `Diagnostic` |

## 2. Запуск реального stdio-коннектора (справочно, только чтение)

Реальное подключение в рамках RP-03 не выполняется и не требуется для проверки. Для локального запуска вне RP-03:

1. В репозитории `garmy-ai-tool` собрать бинарник `cargo build --release --locked --bin garmy-ai-tool` (либо распаковать релизный бинарник в `target/release/`).
2. Убедиться, что локальный `.env` с учётными данными находится в корне `garmy-ai-tool` (в Git и в конфигурацию RunPilot его не копировать).
3. Передать клиенту команду `/bin/sh /ABSOLUTE/PATH/garmy-ai-tool/scripts/run-mcp.sh`:

```python
from packages.integrations import GarminMcpStdioClient, traverse_activities

with GarminMcpStdioClient(["/bin/sh", "/ABSOLUTE/PATH/garmy-ai-tool/scripts/run-mcp.sh"]) as client:
    result = traverse_activities(client, start=0, limit=20, max_pages=20)
```

`GarminMcpStdioClient` экспонирует только чтение (`list_tools`, `get_activities`); методов изменения календаря или активностей в клиенте нет. При любой ошибке `start()` / `initialize()` (таймаут, EOF, ошибка протокола, сбой запуска) клиент гарантированно вызывает `close()`: завершает дочерний процесс (`terminate`/`kill` при необходимости) и закрывает каналы, даже если исключение возникло до входа в `with`.

## 3. Проверка на синтетической странице (без аккаунтов, токенов и тренировок)

Все команды запускаются из корня RunPilot и не требуют сети, ключей или установки дополнительных зависимостей:

```sh
# Сквозная проверка основной синтетической страницы через реальный stdio-подпроцесс
uv run python -m packages.integrations verify --scenario main

# Все сценарии: main, empty, repeat, overlap, failure, limit, validation
uv run python -m packages.integrations verify --scenario all

# Модульные и контрактные тесты
uv run python -m unittest discover -s packages/integrations/tests -v
```

Синтетический сервер `packages/integrations/synthetic.py` поднимается отдельным процессом и говорит по MCP stdio (JSON-RPC 2.0 с `\n`-разделителями), отдавая только `get_activities` из `fixtures/activities_page.json` (8 обезличенных записей с основными и граничными полями) и синтетических генераторов для повторов, сбоев и лимитов.

### Наблюдаемый результат проверки (2026-12-18)

- `uv run python -m unittest discover -s packages/integrations/tests -v` → **28 тестов, OK** (~6.8 с), включая регрессионные проверки пропуска записей при пересечении страниц и завершения процесса при ошибке `start`/`initialize`.
- `uv run python -m packages.integrations verify --scenario all` → код возврата `0`, все 7 сценариев `"ok": true`:
  - `main`: вызовы `[(0, 20), (8, 20)]`; получено 8 записей, нормализовано **7**, 1 запись (`900000000005`, только местное время) пропущена с `MISSING_UTC_TIME` → `partial=True`. Пример нормализованной записи: `{"external_id": "900000000001", "started_at": "2026-12-14T04:30:00Z", "sport": "run", "distance_m": 10050.25, "duration_s": 3010.5}` (при `movingDuration=2985.25`, `elapsedDuration=3065.0`).
  - `empty`: один вызов `[(0, 20)]`, 0 записей, `partial=False`.
  - `repeat`: вызовы `[(0, 20), (20, 20)]`, повтор страницы обнаружен, 20 уникальных записей, 20 дублей пропущено, `REPEATED_PAGE`, `partial=True`.
  - `overlap`: вызовы `[(0, 20), (20, 20), (27, 20), (47, 20), (60, 20)]`; на странице `start=20` получены ID 18–24 (2 дубля пропущено), следующий вызов `start=27` пропускает ID 25 и 26; получено 58 уникальных записей из 60, диагностика `OVERLAPPING_PAGE`, `partial=True` (покрытие недоказано).
  - `failure`: сбой на второй странице, сохранены 20 записей первой страницы, `SOURCE_ERROR`, `partial=True`.
  - `limit`: при `max_pages=2` вызовы `[(0, 20), (20, 20)]`, 40 записей, `PAGE_LIMIT_REACHED`, `partial=True`.
  - `validation`: `limit=0` и `limit=51` отклонены и клиентом, и сервером; вызов несуществующего пишущего инструмента отклонён.

## 4. Открытые вопросы перед реальным импортом (M2)

1. **Числовые `typeId`/`parentTypeId`:** в `garmy-ai-tool` нет таблицы числовых идентификаторов типов. Сейчас спорт определяется по `typeKey`; если у части реальных активностей Garmin `typeKey` пуст, нужен обезличенный пример таких записей для подтверждения числового отображения (до этого они безопасно попадают в `other`).
2. **Полнота `startTimeGmt` на реальной истории:** подтверждено по коду, что поле опционально. Перед включением реального импорта нужно проверить на одной обезличенной странице, нет ли исторических записей с пустым `startTimeGmt` или нестандартным форматом даты.
3. **Порядок выдачи и пересечение страниц:** при изменении списка во время обхода частичное пересечение страниц уже помечается `partial=True` (`OVERLAPPING_PAGE`), поскольку смещение `start += len(page)` может пропустить записи. В M2 вместе с транзакционным сохранением и `UNIQUE(source_id, external_id)` нужно предусмотреть повторный полный обход с `start=0` после стабилизации выдачи (или фиксацию верхней границы истории) и проверить порядок на истории >20 страниц.
4. **Дубли `activityId` внутри одной страницы:** обход пропускает повторы только относительно уже обработанных страниц, поэтому две записи с одним `activityId` в одном ответе попадают в результат обеими (покрытие остаётся `complete`). В M2 опираться на `UNIQUE(source_id, external_id)` и обновление по конфликту ключа, а если такая страница встретится в реальной истории, решить, помечать ли обход `partial`.
5. **Категория сбоя источника:** диагностика `SOURCE_ERROR` намеренно не содержит текста ошибки провайдера, но вместе с ним теряется и категория (`auth_error`, `rate_limited`, `invalid_limit`, таймаут). Для `syncs.error_code` и понятного пользователю сбоя (P2) в M2 добавить в диагностику обезличенную категорию, не включая исходный текст.
