# RunPilot

Персональный спортивный ассистент для бегунов и велосипедистов.

## Запуск из корня проекта

    uv run uvicorn apps.api.main:app --port 8765

[Сравнение недель](http://127.0.0.1:8765) · [Прежний обзор недели](http://127.0.0.1:8765/legacy/) · [API](http://127.0.0.1:8765/docs)

Клиент сравнивает выбранную и предыдущую неделю по `GET /api/v1/weeks`: бег — 36 км против 31 км, велосипед — 45 против 50; несколько занятий за день суммируются, пропуски отмечены отдельно от дней отдыха. Данные синтетические: учётные записи, внешние модели и ключи не нужны. Сервер слушает `127.0.0.1`, запуск — одной командой, без сборщика и npm.

Запуск с чистого окружения, не меняя `pyproject.toml` и `uv.lock`:

    UV_PROJECT_ENVIRONMENT=/tmp/runpilot-env uv sync --frozen
    UV_PROJECT_ENVIRONMENT=/tmp/runpilot-env uv run uvicorn apps.api.main:app --port 8765

Проверки из корня репозитория:

    PYTHONDONTWRITEBYTECODE=1 uv run python -m unittest discover -s apps/api/tests -v
    PYTHONDONTWRITEBYTECODE=1 uv run python docs/contracts/verify.py
    node --test "apps/web/tests/*.test.js"

Сценарии браузерной проверки, режим фикстур и устройство клиента — в [apps/web/README.md](apps/web/README.md). Прежняя страница одной недели (`GET /api/week`) сохраняется до отдельного решения об её удалении.

## Документация проекта

1. [PRD и критерии приёмки](docs/PRD.md)
2. [Архитектура и HTTP API](docs/architecture.md)
3. [Модель данных и правила расчётов](docs/data-model.md)
4. [Спецификации агентов и оценка качества](docs/agents.md)
5. [Дорожная карта и задачи для BB](docs/roadmap.md)
6. [OpenSpec: актуальные спецификации](openspec/specs/) и [изменения](openspec/changes/)
