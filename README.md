# RunPilot

[Открыть публичное демо](https://radik-dav.github.io/runpilot/) · [English](README.en.md) · [CI](https://github.com/radik-dav/runpilot/actions/workflows/ci.yml)

![RunPilot — AI-ассистент для анализа тренировок](docs/images/runpilot-cover.png)

Персональный спортивный ассистент для бегунов и велосипедистов.

RunPilot объединяет локальную аналитику тренировок и помощника по регламентам стартов. Демо содержит синтетические данные и открывается без учётных записей и ключей.

- Сравнение двух недель бега или велосипеда с разбивкой по дням и проверяемым объяснением.
- Импорт Garmin через MCP только для чтения, с индикацией неполного покрытия.
- Поиск по демонстрационным регламентам с выбором редакции и ссылками на пункты. Локальные Ollama-модели включаются по выбору.

**Стек:** Python, FastAPI, PostgreSQL, SvelteKit, Garmin MCP, Ollama, BM25 и векторный поиск. Проект запускается локально.

~~~mermaid
flowchart LR
    UI[SvelteKit] --> API[FastAPI]
    API --> A[Аналитика и проверка фактов]
    API --> R[Поиск по регламентам]
    A --> DB[(PostgreSQL)]
    DB --> G[Garmin MCP · чтение]
    R --> C[Синтетический корпус]
    R --> O[Ollama · локальные модели]
~~~

Проверены 20 синтетических сценариев анализа и 40 вопросов по регламентам. В предыдущем прогоне моделей на этом небольшом корпусе Recall@3 составил 100%, одинаково для гибридного поиска и текстового поиска с отбором по темам. [Результаты и ограничения](specs/002-race-rag/review.md) · [Приёмка Garmin](docs/mvp-acceptance.md).

Вопросы по регламенту ограничены пятью темами и синтетическими документами. Ответы составляются из цитат, импорт Garmin за один обход ограничен 400 записями. Реальные тренировки и учётные данные не входят в репозиторий.

## Демонстрация

Публичное демо открывается без регистрации. Доступны синтетические тренировки, шаблонные объяснения и ответы с цитатами из демонстрационных регламентов.

[Видео публичного демо с паузами — 54 секунды](docs/images/demo-public.mp4) · [Демо локальной Gemma](docs/images/demo-local-model.mp4) · [Ответ по регламенту](docs/images/demo-rules.png)

![Сравнение недель в деморежиме](docs/images/demo-weeks.png)

1. Запустите демо по инструкции ниже. При первом входе откроется бег за **7–13 декабря 2026 года**. Откройте объяснение изменения объёма.
2. Перейдите к регламентам, выберите «Номер и документы» и откройте ссылку на пункт.
3. Измените дату правил на 30 сентября 2026 года и сравните срок выдачи. Задайте вопрос о парковке и проверьте ответ при отсутствии сведений.

## Сборка и запуск из корня проекта

Клиент — статическая сборка SvelteKit (`apps/web/build/`), которую отдаёт FastAPI на `/`. Соберите клиент один раз, затем запустите сервер:

    (cd apps/web && npm ci)
    (cd apps/web && npm run build)
    uv run uvicorn apps.api.main:app --port 8765

[Сравнение недель](http://127.0.0.1:8765) · [Прежний обзор недели](http://127.0.0.1:8765/legacy/) · [API](http://127.0.0.1:8765/docs)

Клиент сравнивает выбранную и предыдущую неделю по `GET /api/v1/weeks`, управляет источником Garmin и объясняет динамику недельного объёма (M4): бег — 36 км против 31 км, велосипед — 45 против 50; несколько занятий за день суммируются, пропуски отмечены отдельно от дней отдыха. Объяснение по кнопке «За счёт чего изменился объём?» выполняется на сервере (`POST /api/v1/runs`, шаги по SSE, итог с пометкой «Шаблонная сводка» или «Ответ модели», ссылки на занятия и оценка ответа); без внешней модели возвращается проверенная шаблонная сводка. Данные синтетические: учётные записи, внешние модели и ключи не нужны. Сервер слушает `127.0.0.1`.

Режим разработки — Vite dev-сервер с прокси `/api` на FastAPI (без CORS):

    cd apps/web && npm run dev

Запуск с чистого окружения, не меняя `pyproject.toml` и `uv.lock`:

    UV_PROJECT_ENVIRONMENT=/tmp/runpilot-env uv sync --frozen
    (cd apps/web && npm ci)
    (cd apps/web && npm run build)
    UV_PROJECT_ENVIRONMENT=/tmp/runpilot-env uv run uvicorn apps.api.main:app --port 8765

### RAG по регламентам соревнований (M6)

Откройте [«Вопросы по регламенту»](http://127.0.0.1:8765/#rules). Выберите «Речной круг», нажмите «Номер и документы», задайте вопрос и откройте ссылку на пункт. Замените дату на 30 сентября 2026 года, чтобы увидеть срок из первой редакции. Пример «Парковка» показывает отказ при отсутствии данных.

По умолчанию доступен офлайн-поиск с выдержками. Для полноценной демонстрации установите Ollama, скачайте модели один раз и запустите локальный сервер модели. Сборка клиента использует те же команды, что выше.

    ollama pull nomic-embed-text
    ollama pull gemma4:12b
    RUNPILOT_RAG_LOCAL=1 uv run uvicorn apps.api.main:app --port 8765

Указанные модели занимают около 8 ГБ на диске вместе. На проверенном компьютере macOS arm64 первый ответ модели после загрузки занял около 23 секунд, медиана прогретых ответов — около 3 секунд. Фактические требования к оперативной памяти зависят от Ollama и конфигурации компьютера и отдельно не измерялись. После установки инференс работает через loopback без ключей. Корпус синтетический, после редактирования corpus.json перезапустите сервер. Gemma отбирает и упорядочивает выдержки без свободной генерации дат и правил.

    uv run python -m evals.rules
    uv run python -m evals.rules --local
    uv run python -m evals.rules_holdout
    uv run python -m evals.rules_retrieval --local

[Архитектура и ограничения приёмки M6](specs/002-race-rag/review.md).

[Загрузка Markdown и PDF, pgvector и сравнительная оценка](docs/document-rag.md).

### Режим с хранилищем и импортом (M2)

Демо работает и без базы. Чтобы включить хранение истории и управление источником `garmin`, поднимите PostgreSQL и примените миграции:

    docker compose up -d
    export RUNPILOT_DB_URL="postgresql://runpilot:runpilot@127.0.0.1:5433/runpilot"
    uv run python -m packages.storage.migrate

По умолчанию команда реального коннектора Garmin не задана: запуск чтения отвечает `503 source_unavailable` (`connector_not_configured`). Для проверки без учётных данных укажите синтетический MCP-сервер:

    export RUNPILOT_GARMIN_MCP_COMMAND="uv run python -m packages.integrations.synthetic serve --scenario multipage"
    uv run uvicorn apps.api.main:app --port 8765

После этого `POST /api/v1/sources/garmin/sync` запускает чтение, а `GET /api/v1/weeks?source=garmin&sport=run&week=2026-12-07` отвечает по сохранённому снимку. Подробнее — в [packages/storage/README.md](packages/storage/README.md) и [packages/sync/README.md](packages/sync/README.md). Зона профиля задаётся `RUNPILOT_TIMEZONE` (по умолчанию `Europe/Moscow`).

Проверки из корня репозитория:

    PYTHONDONTWRITEBYTECODE=1 uv run python -m unittest discover -s apps/api/tests -v
    PYTHONDONTWRITEBYTECODE=1 uv run python -m unittest discover -s packages/storage/tests
    PYTHONDONTWRITEBYTECODE=1 uv run python -m unittest discover -s packages/sync/tests
    PYTHONDONTWRITEBYTECODE=1 uv run python docs/contracts/verify.py
    (cd apps/web && npm run check)
    node --test "apps/web/tests/domain/*.test.ts" "apps/web/tests/weeks/*.test.ts" "apps/web/tests/sources/*.test.ts" "apps/web/tests/explanations/*.test.ts"

Сценарии браузерной проверки и устройство клиента — в [apps/web/README.md](apps/web/README.md). Прежняя страница одной недели (`GET /api/week`) сохраняется до отдельного решения об её удалении.

## Документация проекта

1. [PRD и критерии приёмки](docs/PRD.md)
2. [Архитектура и HTTP API](docs/architecture.md)
3. [Модель данных и правила расчётов](docs/data-model.md)
4. [Спецификации агентов и оценка качества](docs/agents.md)
5. [Дорожная карта и задачи для BB](docs/roadmap.md)
6. [Конституция Spec Kit](.specify/memory/constitution.md) и артефакты крупных фич `specs/<NNN>-<slug>/`; [OpenSpec-архив](openspec/) до миграции
