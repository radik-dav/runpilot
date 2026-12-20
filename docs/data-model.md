# Модель данных RunPilot

Проект PostgreSQL для MVP. В M2 созданы миграции `migrations/0001_users.sql` … `0005_sync_in_page_duplicates.sql` и раннер `python -m packages.storage.migrate` (таблица `schema_migrations`, каждый файл в одной транзакции). Демо хранится отдельно в коде и в базу не попадает. Все идентификаторы сущностей — UUID, все моменты времени — timestamptz, календарные дни — date. Каждая зависимая таблица содержит user_id. Для родительских записей задано UNIQUE(user_id, id), для ссылок используются составные внешние ключи с user_id.

~~~mermaid
erDiagram
  users ||--o{ sources : owns
  sources ||--o{ syncs : imports
  sources ||--o{ activities : supplies
  sources ||--o{ runs : scopes
  runs ||--o{ run_events : emits
  runs ||--o{ evidence : cites
  activities ||--o{ evidence : supports
  runs ||--o| feedback : receives
  users ||--o{ product_events : generates
~~~

## Сущности

| Таблица | Поля помимо владельца и ключа | Ограничения |
|---|---|---|
| users | timezone text, locale text, created_at | Валидная зона IANA. id — ключ владельца |
| sources | provider text, account_ref text, state text, last_success_at nullable, created_at | UNIQUE(user_id, provider, account_ref). account_ref — непрозрачный локальный идентификатор (`local` до проверки реального коннектора) |
| syncs | source_id, started_at, finished_at, state, offset_count int, records_received int, records_saved int, duplicates_skipped int, in_page_duplicates int, records_skipped int, covered_from, covered_until, coverage_confirmed boolean, error_code, diagnostics jsonb | Один running на источник через частичный уникальный индекс `syncs_one_running_idx`. Неизвестные границы допускают NULL. `duplicates_skipped` — повторы и пересечения страниц, `in_page_duplicates` — дубли внутри страницы (не отменяют покрытие). `diagnostics` — обезличенный массив `{code, page, count}` |
| activities | source_id, external_id text, started_at, sport text, distance_m numeric(12,2), duration_s numeric(12,2), created_at, updated_at | UNIQUE(source_id, external_id). Метрики допускают NULL, значения неотрицательны. При повторной записи сохраняются `id` и `created_at` |
| runs | source_id, week_start, timezone, sport, state, snapshot jsonb, result jsonb, model, prompt_version, created_at, finished_at | snapshot содержит версию схемы и вычисленные факты. result допускает NULL |
| run_events | run_id, seq int, kind, payload jsonb, created_at | PK(run_id, seq). Только разрешённые поля статуса |
| evidence | run_id, activity_id, fact_key text | PK(run_id, activity_id, fact_key). Источник занятия совпадает с источником запуска |
| feedback | run_id, helpful boolean, reason text, updated_at | PK(run_id). Повторная оценка заменяет предыдущую |
| product_events | kind, occurred_at, week_start, outcome | Только события из PRD. Нет исходного текста запросов |

Индексы для чтения — activities(user_id, source_id, sport, started_at), runs(user_id, created_at DESC), syncs(source_id, started_at DESC), product_events(kind, occurred_at). Использовать составные ключи с source_id в evidence для контроля единого источника. У связующих таблиц с явно указанным PK отдельный id отсутствует.

## Нормализация и вычисления

- Garmin activity_id преобразовать в строку. start_time_gmt привести к UTC. Если есть только местное время без надёжной зоны, пропустить запись с диагностикой и пометить импорт partial.
- Привести тип активности к run, bike или other. Для неизвестных типов сохранить other. duration_s брать из duration, отличать от moving_duration и elapsed_duration.
- Границы каждой недели вычислять отдельно в зоне профиля. Использовать полуинтервал от понедельника 00:00 до следующего понедельника. Занятие относится к дню старта.
- Считать sessions по числу занятий, включая занятия с неизвестной дистанцией. Если есть пропуск дистанции, итог помечать неполным. Нулевой день допустим только при подтверждённом покрытии. Подтверждённым считается только время до момента формирования ответа (`as_of`); известное занятие на сутках без подтверждённого покрытия даёт неполный день, а не отсутствие данных.
- change_m = current_m − previous_m. Процент равен 100 × change_m / previous_m при положительной базе и полном покрытии. Округление только при отображении.
- Для демо использовать явно синтетические ссылки на дни. В реальном режиме сохранять ссылки на занятия и версию расчёта. Изменение данных не переписывает старый ответ. Помечать его устаревшим при изменении исходных фактов.

## Жизненный цикл

Источник active → disconnected. Импорт running → complete, partial, failed или interrupted. На конфликте ключа обновлять изменённые поля занятия с сохранением локального id. При удалении источника сначала отменить задания, затем транзакционно удалить запуски с событиями, оценками и доказательствами, занятия и импорты. Удаление профиля также удаляет продуктовые события. Предлагаемый срок хранения событий и ответов — 30 дней. Секреты остаются у локального коннектора.

[Архитектура](architecture.md) · [Пример ответа](agents.md)
