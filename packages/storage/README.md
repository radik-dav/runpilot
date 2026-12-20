# packages/storage — хранилище PostgreSQL (RP-08)

Слой хранения локального профиля RunPilot: PostgreSQL 16 через Docker Compose, доступ через `psycopg` (только стандартная библиотека и `psycopg`), SQL-миграции и репозиторий с транзакционной записью страницы истории.

Связано с GitHub issue [#9](https://github.com/radik-dav/runpilot/issues/9), PRD P2/P6 и OpenSpec change `garmin-history-m2`. Схема таблиц — в [`docs/data-model.md`](../../docs/data-model.md), формат ответов API — в [`docs/contracts/sources.md`](../../docs/contracts/sources.md). Оркестрация импорта (`packages/sync`) и HTTP-маршруты (`apps/api`) используют этот пакет в RP-10 и RP-11.

## 1. Запуск базы и миграций

```bash
docker compose up -d
docker compose ps

export RUNPILOT_DB_URL="postgresql://runpilot:runpilot@127.0.0.1:5433/runpilot"
uv run python -m packages.storage.migrate
```

- Контейнер `runpilot-db-1` (`postgres:16`) слушает только `127.0.0.1:5433`, чтобы не пересекаться с другими базами на порту 5432. Данные хранятся в именованном томе `runpilot_pgdata`.
- Раннер применяет файлы `migrations/0001_users.sql` … `0005_sync_in_page_duplicates.sql` в алфавитном порядке, каждый файл — в отдельной транзакции, и записывает имя файла в `schema_migrations`. Повторный запуск ничего не меняет (`Новых миграций нет: схема базы актуальна`).
- Адрес базы можно передать позиционным аргументом `uv run python -m packages.storage.migrate <адрес>`. Без `RUNPILOT_DB_URL` и без аргумента команда завершается с кодом 2 и сообщением, что хранилище не настроено.

## 2. Переменные окружения

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `RUNPILOT_DB_URL` | не задана | Адрес PostgreSQL для приложения; если пусто, `Repository.from_env()` возвращает `None` (хранилище не настроено) |
| `RUNPILOT_TIMEZONE` | `Europe/Moscow` | Зона локального профиля; записывается в `users` при первом обращении и обновляется при смене настройки |
| `RUNPILOT_DB_PASSWORD` | `runpilot` | Пароль локальной разработки для `compose.yaml`; только для локальной машины |
| `RUNPILOT_TEST_DB_URL` | `postgresql://runpilot:<RUNPILOT_DB_PASSWORD>@127.0.0.1:5433/postgres` | Административное подключение для тестов (право `CREATE DATABASE`) |

## 3. Схема и гарантии

- `users` — локальный пользователь с фиксированным UUID `00000000-0000-4000-8000-000000000001` (`LOCAL_USER_ID`), зоной и локалью `ru`.
- `sources` — провайдер (`garmin`), состояние `active | disconnected`, `last_success_at`, `created_at`; уникальность `(user_id, provider, account_ref)`. Повторное получение не активирует отключённый источник заново.
- `syncs` — состояние `running | complete | partial | failed | interrupted`, счётчики (`offset_count`, `records_received`, `records_saved`, `duplicates_skipped`, `records_skipped`), границы `covered_from` / `covered_until`, признак `coverage_confirmed`, `error_code`, `diagnostics` (`jsonb`-массив). Частичный уникальный индекс `syncs_one_running_idx` гарантирует не более одного выполняемого импорта на источник даже при гонке двух процессов.
- `activities` — `UNIQUE(source_id, external_id)`, спорт `run | bike | other`, метрики `numeric` (`Decimal` в Python) с точностью до 0,01, допускают `NULL` и неотрицательны; индекс чтения `(user_id, source_id, sport, started_at)`.
- Все дочерние таблицы связаны составными внешними ключами с `user_id`; удаление источника каскадно удаляет его импорты и занятия.
- Подтверждение покрытия: чистая страница задаёт нижнюю границу по минимальному `started_at` и верхнюю — по моменту запуска импорта. Дубли или пропуски записей снимают подтверждение до конца импорта; лимит страниц, сбой источника или остановка после чистых страниц подтверждение сохраняют. Время `last_success_at` обновляется только при завершении в состоянии `complete` или `partial`.

## 4. API репозитория

`Repository(db_url, *, timezone=DEFAULT_TIMEZONE)` и `Repository.from_env()`. Неизвестная зона или пустой адрес отклоняются до подключения к базе (`StorageValidationError`, `StorageNotConfigured`).

| Метод | Поведение |
|---|---|
| `ensure_local_user() -> User` | Идемпотентно создаёт локального пользователя и синхронизирует зону |
| `get_or_create_source(provider) -> Source` | Возвращает источник в любом состоянии или создаёт `active` |
| `get_source(source_id) -> Source \| None` | Источник локального профиля по внутреннему UUID |
| `get_source_by_provider(provider) -> Source \| None` | Источник локального профиля по ключу провайдера (`garmin`) |
| `list_sources() -> list[Source]` | Источники профиля в порядке создания |
| `get_sync(sync_id) -> Sync \| None` | Импорт по идентификатору |
| `latest_sync(source_id) -> Sync \| None` | Последний импорт источника |
| `start_sync(source_id) -> tuple[Sync, bool]` | Начинает импорт активного источника; при уже идущем возвращает его и `False`; неактивный источник — `SourceNotActive` |
| `write_page(sync_id, *, activities, received, duplicates_skipped=0, records_skipped=0, in_page_duplicates=0) -> Sync` | Одна транзакция: upsert занятий по `(source_id, external_id)` с сохранением локального UUID и `created_at`, рост счётчиков и смещения, нижняя граница покрытия. Неидущий импорт — `SyncNotRunning`; ошибка валидации или базы откатывает страницу целиком |
| `finish_sync(sync_id, *, state, error_code=None, diagnostics=()) -> bool` | Завершает идущий импорт; для `complete`/`partial` обновляет `last_success_at` источника в той же транзакции; `False`, если импорт уже не идёт |
| `interrupt_after_restart() -> int` | Переводит все `running` в `interrupted` с кодом `process_restarted`; возвращает число обновлённых строк |
| `disconnect_source(source_id) -> bool` | Переводит источник в `disconnected` и прерывает его идущий импорт с кодом `source_disconnected`; история сохраняется |
| `delete_source(source_id) -> bool` | Каскадно удаляет источник, импорты и занятия; `False`, если источник не найден |
| `get_activity(activity_id) -> Activity \| None` | Занятие по локальному UUID |
| `has_activities(source_id) -> bool` | Есть ли у источника сохранённые занятия (наличие снимка) |
| `confirmed_coverage(source_id) -> list[CoverageInterval]` | Объединение подтверждённых интервалов без пересечений и соприкосновений |
| `activities_in_window(source_id, *, starts_at, ends_at) -> list[Activity]` | Занятия за полуинтервал `[starts_at, ends_at)` по UTC, упорядоченные по `started_at` |

## 5. Тесты и приватность

```bash
PYTHONDONTWRITEBYTECODE=1 uv run python -m unittest discover -s packages/storage/tests -v
```

Каждый тестовый класс создаёт изолированную базу `runpilot_test_<случайный суффикс>`, применяет миграции и удаляет базу после прогона. Если PostgreSQL недоступна, 74 теста хранилища пропускаются с итоговым сообщением, сколько тестов пропущено и как поднять базу (`docker compose up -d` или `RUNPILOT_TEST_DB_URL`).

В Git не хранятся реальные адреса баз, пароли, токены и пользовательские данные: в примерах используется только локальный адрес разработки и синтетические записи, а файлы `.env*` исключены через `.gitignore`.
