# Tasks: Неделя по часовому поясу профиля

**Input**: [spec](spec.md), [plan](plan.md), [contract](contracts/calendar.md); PRD сценарий 3 и P1/P3/P5, roadmap M5.

## Phase 1: Контракт и календарь

- [X] T001 [US1] Добавить серверный календарь и граничные тесты в `apps/api/main.py` и `apps/api/tests/`.
- [X] T002 [US1] Подключить контракт календаря в `apps/web/src/lib/domain/http.ts` и `types.ts`.

## Phase 2: Выбор недели

- [X] T003 [US1] Загрузить календарь до выбора недели в `apps/web/src/lib/components/weeks/controller.ts`.
- [X] T004 [US2] Проверить явную неделю, смену источника и спорта, ошибки, повтор и гонки в `apps/web/tests/weeks/`.

## Phase 3: Приёмка и ревью

- [X] T005 Обновить `docs/contracts/`, `apps/web/README.md` и `docs/mvp-acceptance.md`.
- [X] T006 Прогнать проверки API, storage, sync, web, контракты, evals и браузерные сценарии.
- [X] T007 Провести ревью изменений и устранить находки, сверить спеку, план и задачи.
- [X] T008 Зафиксировать итог M5 в `docs/roadmap.md`.

## Dependencies & Execution Order

T001 → T002 → T003 → T004 → T005 → T006 → T007 → T008. Тесты границ и гонок обязательны по SC-001/002.
