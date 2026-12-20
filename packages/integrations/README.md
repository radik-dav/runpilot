# packages/integrations — нормализация Garmin MCP (RP-03)

Пакет преобразует страницы `get_activities` из Garmin MCP в канонические занятия RunPilot (`docs/data-model.md`, таблица `activities`). Модуль не хранит секреты, не вызывает операций записи и не передаёт названия занятий, координаты или сырые ответы провайдера в нормализованную модель и диагностику.

Связано с GitHub issue [#2](https://github.com/radik-dav/runpilot/issues/2), PRD P2 и OpenSpec change `garmin-mcp-normalization`. Потоковая передача страниц обработчику, категории сбоев источника, признак подтверждённого покрытия и дубли в пределах страницы добавлены в RP-09: issue [#10](https://github.com/radik-dav/runpilot/issues/10), изменение `garmin-history-m2`.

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

### Потоковый обход страниц (RP-09)

`traverse_activities(source, *, start=0, limit=20, max_pages=20, on_page=None)` принимает необязательный обработчик страницы. Без обработчика результат обхода прежний.

**Обработчик.** `on_page(batch: PageBatch) -> None` вызывается после нормализации каждой непустой страницы и до запроса следующей — импорт сохраняет страницу, счётчики и смещение одной транзакцией, не дожидаясь конца обхода.

| Поле `PageBatch` | Смысл |
|---|---|
| `page`, `start`, `limit` | Номер страницы и параметры запроса, которым она получена |
| `received` | Число записей в ответе источника (включая дубли и пропущенные) |
| `activities` | Кортеж нормализованных занятий страницы без дублей |
| `duplicates_skipped` | Дубли в этой странице: повторы относительно обработанных страниц и внутри самой страницы |
| `records_skipped` | Записи, пропущенные с диагностикой: не объект занятия, нет `activityId`, нет или некорректно `startTimeGmt` |
| `diagnostics` | Диагностика этой страницы (пропуски записей, `INVALID_METRIC`, `OVERLAPPING_PAGE`) |
| `records_received` | Накопленное число полученных записей с начала обхода |
| `next_offset` | Смещение следующего запроса: `start + received` |

Для каждой страницы верно `received == len(activities) + duplicates_skipped + records_skipped`. Запись с `INVALID_METRIC` сохраняется с `NULL` и входит в `activities`, а не в `records_skipped`.

Границы обработчика:

- Исключение обработчика — не сбой источника: обход останавливается, новые страницы не запрашиваются, исключение доходит до вызывающей стороны, а итог обхода не возвращается. Отмена импорта оформляется так же: обработчик проверяет флаг и поднимает исключение.
- Обработчик не вызывается для пустой страницы, для повторённой страницы (`REPEATED_PAGE`: все записи уже переданы ранее) и для страницы, прочитанной со сбоем. Диагностики завершения — `REPEATED_PAGE`, `SOURCE_ERROR`, `PAGE_LIMIT_REACHED` — приходят только с итогом обхода.

**Категория сбоя источника.** Диагностика `SOURCE_ERROR` несёт машиночитаемое поле `category`; исходный текст исключения и ответа провайдера по-прежнему не попадает ни в сообщение, ни в выдачу. У остальных диагностик поля `category` нет, поэтому в `to_dict()` оно появляется только когда задано.

| Исключение клиента | `category` |
|---|---|
| `McpToolError` (ошибка инструмента) | Как у ошибки: `auth_error`, `rate_limited`, `invalid_limit`, `tool_error` |
| `McpTimeoutError` (коннектор не ответил за отведённое время) | `timeout` |
| Иная `McpProtocolError` (EOF, ошибка JSON-RPC, ответ без списка `activities`, закрыт канал записи) | `protocol_error` |
| Любое другое исключение источника | `source_error` |

`McpTimeoutError` — подкласс `McpProtocolError`: код, который ловил таймаут как `McpProtocolError`, продолжает работать.

**Признак подтверждённого покрытия.** `TraversalResult.coverage_confirmed` отвечает, можно ли доверять прочитанному подряд. Он не совпадает с `partial`: `partial` говорит, что история прочитана не до конца, `coverage_confirmed` — что в прочитанном нет пропусков.

| Ситуация | `partial` | `coverage_confirmed` |
|---|---|---|
| Страницы подряд до пустой страницы | `False` | `True` |
| Достигнут лимит страниц | `True` | `True` |
| Сбой источника после чистых страниц | `True` | `True` |
| Повтор страницы (`REPEATED_PAGE`) | `True` | `False` |
| Пересечение страниц (`OVERLAPPING_PAGE`) | `True` | `False` |
| Запись пропущена: не объект занятия, нет `activityId`, нет или некорректно `startTimeGmt` | `True` | `False` |
| Недопустимая метрика — запись сохранена с `NULL` | `True` | `True` |
| Дубль идентификатора внутри страницы | `False` | `True` |

Признак истинен с начала обхода и снимается первым нарушением подряд идущих страниц. Если не получено ни одного занятия (пустая история или сбой на первой странице), нарушений нет и признак остаётся истинным, но подтверждать нечего: интервала покрытия нет.

**Дубли в пределах страницы.** Повтор внешнего идентификатора внутри одной страницы передаётся обработчику и попадает в итог один раз, а повтор учитывается в `duplicates_skipped` (в пакете страницы и в итоге). Побеждает первое вхождение, даже если оно пропущено из-за времени или идентификатора. Сам по себе такой повтор не делает импорт неполным; дубли относительно уже обработанных страниц работают как раньше — страница помечается `OVERLAPPING_PAGE` и `partial=True`. Отдельной диагностики у повтора внутри страницы нет, его видно по счётчику.

### Сериализация полей Garmin

Из-за `rename_all = "camelCase"` MCP v0.2.0 отдаёт поля в camelCase (в документации RunPilot они упоминаются в snake_case). Нормализатор принимает оба варианта имён:

| Garmin MCP (`structuredContent.activities[]`) | Тип в Rust | Поле RunPilot | Правило преобразования |
|---|---|---|---|
| `activityId` / `activity_id` | `u64` | `external_id` (`text`) | Строковое представление неотрицательного целого (`900000000001` → `"900000000001"`). Некорректный ID → пропуск записи, `INVALID_ACTIVITY_ID`, `partial=True` |
| `startTimeGmt` / `start_time_gmt` | `Option<String>` | `started_at` (`timestamptz`) | Приводится к UTC: naive-строка GMT (`"2026-12-14T04:30:00.0"` или с пробелом) считается UTC, `Z` и явное смещение (`-05:00`) конвертируются в UTC |
| `startTimeLocal` / `start_time_local` | `Option<String>` | резерв для `started_at` | Если `startTimeGmt` отсутствует и вызывающая сторона передала `fallback_timezone` (в импорте — зона профиля `RUNPILOT_TIMEZONE`), местное время интерпретируется в этой зоне и переводится в UTC с диагностикой `LOCAL_TIME_ASSUMED` и `partial=True`; без `fallback_timezone` запись пропускается с `MISSING_UTC_TIME` |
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
from packages.integrations import GarminMcpStdioClient, PageBatch, traverse_activities

def store_page(batch: PageBatch) -> None:
    ...  # одна транзакция: batch.activities, счётчики и batch.next_offset

with GarminMcpStdioClient(["/bin/sh", "/ABSOLUTE/PATH/garmy-ai-tool/scripts/run-mcp.sh"]) as client:
    result = traverse_activities(client, start=0, limit=20, max_pages=20, on_page=store_page)
```

После возврата обхода импорт читает итог: `result.coverage_confirmed` подтверждает покрытие, `result.partial` отличает полную историю от `partial`, диагностика `SOURCE_ERROR` даёт категорию сбоя в `category`.

`GarminMcpStdioClient` экспонирует только чтение (`list_tools`, `get_activities`); методов изменения календаря или активностей в клиенте нет. При любой ошибке `start()` / `initialize()` (таймаут, EOF, ошибка протокола, сбой запуска) клиент гарантированно вызывает `close()`: завершает дочерний процесс (`terminate`/`kill` при необходимости) и закрывает каналы, даже если исключение возникло до входа в `with`.

## 3. Проверка на синтетической странице (без аккаунтов, токенов и тренировок)

Все команды запускаются из корня RunPilot и не требуют сети, ключей или установки дополнительных зависимостей:

```sh
# Сквозная проверка основной синтетической страницы через реальный stdio-подпроцесс
uv run python -m packages.integrations verify --scenario main

# Все сценарии: main, empty, repeat, overlap, failure, limit, validation,
# multipage, duplicate, local_time, auth_error, invalid_limit, tool_error, timeout, protocol_error
uv run python -m packages.integrations verify --scenario all

# Модульные и контрактные тесты
uv run python -m unittest discover -s packages/integrations/tests -v
```

Синтетический сервер `packages/integrations/synthetic.py` поднимается отдельным процессом и говорит по MCP stdio (JSON-RPC 2.0 с `\n`-разделителями), отдавая только `get_activities` из `fixtures/activities_page.json` (8 обезличенных записей с основными и граничными полями) и синтетических генераторов для повторов, сбоев и лимитов. Сценарий `local_time` отдаёт те же 8 записей без `startTimeGmt`, а `verify` передаёт зону профиля `Europe/Moscow` и проверяет резервное преобразование. Сценарии RP-09 дополнительно проходят с обработчиком страниц: `verify` сверяет журнал вызовов (запрос источника → обработчик → следующий запрос) и счётчики каждого пакета с итогом обхода.

### Наблюдаемый результат проверки (2026-12-20)

- `uv run python -m unittest discover -s packages/integrations/tests -v` → **61 тест, OK** (~12 с): порядок вызовов обработчика, исключение обработчика, равенство итога с обработчиком и без него для всех сценариев, поля пакета страницы, дубли внутри страницы, признак покрытия для всех сценариев, категории сбоев, резерв времени по зоне профиля и отсутствие исходного текста в диагностике.
- `uv run python -m packages.integrations verify --scenario all` → код возврата `0`, все 15 сценариев `"ok": true`.
- Результаты прежних семи сценариев не изменились (добавлен только признак `coverage_confirmed`):
  - `main`: вызовы `[(0, 20), (8, 20)]`; получено 8 записей, нормализовано **7**, 1 запись (`900000000005`, только местное время) пропущена с `MISSING_UTC_TIME` → `partial=True`, `coverage_confirmed=False`. Пример нормализованной записи: `{"external_id": "900000000001", "started_at": "2026-12-14T04:30:00Z", "sport": "run", "distance_m": 10050.25, "duration_s": 3010.5}` (при `movingDuration=2985.25`, `elapsedDuration=3065.0`).
  - `empty`: один вызов `[(0, 20)]`, 0 записей, `partial=False`, `coverage_confirmed=True`.
  - `repeat`: вызовы `[(0, 20), (20, 20)]`, повтор страницы обнаружен, 20 уникальных записей, 20 дублей пропущено, `REPEATED_PAGE`, `partial=True`, `coverage_confirmed=False`.
  - `overlap`: вызовы `[(0, 20), (20, 20), (27, 20), (47, 20), (60, 20)]`; на странице `start=20` получены ID 18–24 (2 дубля пропущено), следующий вызов `start=27` пропускает ID 25 и 26; получено 58 уникальных записей из 60, диагностика `OVERLAPPING_PAGE`, `partial=True`, `coverage_confirmed=False` (покрытие недоказано).
  - `failure`: сбой на второй странице, сохранены 20 записей первой страницы, `SOURCE_ERROR` с категорией `rate_limited`, `partial=True`, `coverage_confirmed=True`.
  - `limit`: при `max_pages=2` вызовы `[(0, 20), (20, 20)]`, 40 записей, `PAGE_LIMIT_REACHED`, `partial=True`, `coverage_confirmed=True`.
  - `validation`: `limit=0` и `limit=51` отклонены и клиентом, и сервером; вызов несуществующего пишущего инструмента отклонён.
- Новые сценарии RP-09 (порядок `fetch` → `page` взят из журнала вызовов `verify`):
  - `multipage`: 45 записей прочитаны страницами по 20, 20, 5, пустая четвёртая страница завершила обход — вызовы `[(0, 20), (20, 20), (40, 20), (45, 20)]`; обработчик получил три пакета с `received` 20, 20, 5 и накопленным `records_received` 20, 40, 45; `partial=False`, `coverage_confirmed=True`.
  - `duplicate`: первая страница содержит 20 записей с одним `activityId` дважды; обработчик и итог получили 59 записей из 60 полученных, `duplicates_skipped=1`, `partial=False`, `coverage_confirmed=True`.
  - `local_time`: все 8 записей синтетической страницы приходят без `startTimeGmt`; при переданной зоне профиля `Europe/Moscow` они сохраняются с `LOCAL_TIME_ASSUMED`, `partial=True`, `coverage_confirmed=True` (первая запись `2026-12-14T07:30:00` → `2026-12-14T04:30:00+00:00`).
  - `auth_error`: две чистые страницы (40 записей), затем ошибка авторизации — `SOURCE_ERROR` с категорией `auth_error`, `partial=True`, `coverage_confirmed=True`; обработчик получил обе страницы до сбоя.
  - `invalid_limit`, `tool_error`, `timeout`, `protocol_error`: чистая страница (20 записей), затем источник отклоняет `limit`, возвращает нераспознанную ошибку инструмента, молчит до таймаута клиента (0,5 с) или отвечает без списка `activities`; диагностике присвоена одноимённая категория, `partial=True`, `coverage_confirmed=True`.

На синтетическом stdio-сервере получены шесть категорий: `auth_error`, `rate_limited`, `invalid_limit`, `tool_error`, `timeout`, `protocol_error`. Седьмая, `source_error`, через stdio-клиент недостижима: клиент заворачивает любую ошибку канала и протокола в свои классы, поэтому она получена в модульных тестах на синтетическом источнике, поднявшем постороннее исключение.

`SyntheticGarminBackend` работает и напрямую в процессе, без stdio. Сценарии RP-09 поднимают в процессе те же исключения, что получил бы клиент по stdio. Прежний сценарий `failure` сохранён как был: по stdio он даёт `rate_limited`, а в процессе поднимает `PermissionError`, то есть `source_error`.

## 4. Открытые вопросы перед реальным импортом (M2)

1. **Числовые `typeId`/`parentTypeId`:** в `garmy-ai-tool` нет таблицы числовых идентификаторов типов. Сейчас спорт определяется по `typeKey`; если у части реальных активностей Garmin `typeKey` пуст, нужен обезличенный пример таких записей для подтверждения числового отображения (до этого они безопасно попадают в `other`).
2. **Полнота `startTimeGmt` на реальной истории** — решено в `garmin-local-time-fallback`. Проверка на реальной странице `garmy-ai-tool` 0.2.0 показала, что поле пусто у всех 20 последних записей. Импорт передаёт зону профиля (`RUNPILOT_TIMEZONE`), сохраняет занятия с диагностикой `local_time_assumed` и помечает импорт `partial`; при появлении точного `startTimeGmt` повторный импорт уточнит время по UTC.
3. **Порядок выдачи и пересечение страниц:** при изменении списка во время обхода частичное пересечение страниц уже помечается `partial=True` (`OVERLAPPING_PAGE`), поскольку смещение `start += len(page)` может пропустить записи. В M2 вместе с транзакционным сохранением и `UNIQUE(source_id, external_id)` нужно предусмотреть повторный полный обход с `start=0` после стабилизации выдачи (или фиксацию верхней границы истории) и проверить порядок на истории >20 страниц.
4. **Дубли `activityId` внутри одной страницы** — решено в RP-09. Раньше обход пропускал повторы только относительно уже обработанных страниц, и две записи с одним `activityId` в одном ответе попадали в итог обеими. Теперь повтор внутри страницы передаётся обработчику и попадает в итог один раз, а повтор учитывается в `duplicates_skipped`; сам по себе он обход не помечает `partial`. Открытым остаётся то, как показать такой повтор пользователю: отдельной диагностики нет, его видно только по счётчику.
5. **Категория сбоя источника** — решено в RP-09. Диагностика `SOURCE_ERROR` по-прежнему не содержит текста ошибки провайдера, но получила обезличенное поле `category` (`auth_error`, `rate_limited`, `invalid_limit`, `tool_error`, `timeout`, `protocol_error`, `source_error`); его можно использовать для `syncs.error_code` и понятного пользователю сбоя (P2).
