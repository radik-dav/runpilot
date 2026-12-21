# RunPilot

- Деморежим должен работать без учётных записей и ключей.
- Хранить дистанции в метрах, длительности в секундах. Считать агрегаты в Python.
- Не подменять отсутствие данных реального источника демонстрационными.
- Использовать синтетические примеры. Не включать в Git личные тренировки, токены, координаты и локальные профили.
- Первое подключение Garmin ограничить чтением. Изменения календаря требуют явного подтверждения пользователя.

## Spec Driven Development

- Изменения поведения планировать через GitHub Spec Kit: конституция `.specify/memory/constitution.md`, артефакты `specs/<NNN>-<slug>/` (`spec.md` → `plan.md` → `tasks.md`), скиллы `.agents/skills/speckit-*/SKILL.md` (не редактировать вручную; ставятся `specify` CLI, интеграция `codex` кладёт их в общий `.agents/skills`; установка CLI: `uv tool install specify-cli`).
- В чате Codex — `$speckit-specify` → `$speckit-plan` → `$speckit-tasks` → `$speckit-implement` → `$speckit-converge` (опционально `$speckit-clarify`, `$speckit-checklist`, `$speckit-analyze`); в других агентах — их синтаксис из `SKILL.md`. Активная фича — `.specify/feature.json` (machine-local, gitignored).
- Каталог `openspec/` — read-only архив спецификаций и изменений до миграции; новые изменения в него не добавлять. `docs/PRD.md`, `docs/architecture.md`, `docs/data-model.md`, `docs/agents.md` и `docs/roadmap.md` остаются продуктовыми и архитектурными источниками.
- Связывать задачи с PRD P-*, roadmap RP-*, GitHub issues и Orca tasks; закрывать работу после ревью и указанных проверок. Модель хранения Spec Kit — flow-forward: завершённые `specs/<NNN>-<slug>/` остаются историческим контрактом, новое требование — новый каталог.
