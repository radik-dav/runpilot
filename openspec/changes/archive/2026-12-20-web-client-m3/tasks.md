# Tasks

## 1. Каркас SvelteKit и доменная логика — RP-13 / [GitHub #15](https://github.com/radik-dav/runpilot/issues/15)

- [x] 1.1 RP-13: создать в `apps/web/` проект SvelteKit 3 + Svelte 5 + TypeScript (`@sveltejs/kit` ^3.5.3, `svelte` ^5.62.0, `@sveltejs/adapter-static` ^4.0.1 с `fallback: 'index.html'`, `vite` ^8.4.4, `package.json`, `package-lock.json`, `svelte.config.js`, `vite.config.ts` с прокси `/api` на `127.0.0.1:8765`), добавить `apps/web/build/` в `.gitignore`; проверка — `npm ci` и `npm run build` завершаются успешно, `pyproject.toml` и `uv.lock` не изменены.
- [x] 1.2 RP-13: перенести чистую логику из `apps/web/weeks/` в `apps/web/src/lib/domain/` (`format.ts`, `errors.ts`, `links.ts`, `calendar.ts`) и типы контрактов M1/M2; перенести кейсы `format.test.js`, `adapter.test.js` и `http.test.js` на встроенный `node --test`; проверка — `node --test "apps/web/tests/domain/*.test.ts"` зелёный на фикстурах M1 и M2, включая безопасность ссылок и отклонение некорректных конвертов.

## 2. Компоненты сравнения недель — RP-14 / [GitHub #16](https://github.com/radik-dav/runpilot/issues/16)

- [x] 2.1 RP-14: реализовать на Svelte переключатель спорта, список 52 понедельников, сводку двух недель, дневные серии с таблицей, раскрытие дня и диалог карточки занятия с переносом тёмной темы и стилей из `weeks/app.css`; проверка — сценарии бега (36 000 м против 31 000 м), велосипеда (45 000 м против 50 000 м), нулевой базы, неполного покрытия, двух занятий в день и безопасных ссылок на фикстурах M1.
- [x] 2.2 RP-14: синхронизировать параметры `source`, `sport`, `week`, `day` с адресом через `replaceState`, добавить защиту от устаревших ответов и ошибок, клавиатурную навигацию и возврат фокуса; проверка — сценарии гонок через параметр `delay`, клавиатура (стрелки, Enter, Space, Esc) и отсутствие горизонтальной прокрутки при ширине 360.

## 3. Управление источником Garmin — RP-15 / [GitHub #17](https://github.com/radik-dav/runpilot/issues/17), после RP-13

- [x] 3.1 RP-15: реализовать `SourceStore` на рунах Svelte и переключатель источника (`Демо` + `GET /api/v1/sources`), панель состояния `garmin` (режим, `last_success_at`, покрытие, итог последнего импорта) и состояния `503 source_unavailable` (нет снимка и `connector_not_configured`) и `503 storage_unavailable` с работающим демо; проверка — модульные тесты отображения состояний на фикстурах `docs/contracts/fixtures/sources/` и `source-errors/`.
- [x] 3.2 RP-15: добавить запуск чтения (`POST /api/v1/sources/{id}/sync`), опрос `GET /api/v1/syncs/{id}` до конечного состояния без повторного таймера при повторном нажатии, отображение `complete`, `partial`, `failed` и `interrupted`, повтор после сбоя, отключение и диалог удаления с вводом ключа `garmin`; проверка — на живом API с синтетическим MCP пройдены запуск, повтор во время работы, сбой `rate_limited` с сохранением снимка, отключение (409 при повторном запуске) и удаление (422 без совпадения ключа, 204 при совпадении).

## 4. Раздача статики FastAPI и удаление старого клиента — RP-16 / [GitHub #18](https://github.com/radik-dav/runpilot/issues/18), после RP-14 и RP-15

- [x] 4.1 RP-16: переключить `apps/api/main.py` на раздачу `apps/web/build/` на `/` с fallback на `index.html` для клиентских маршрутов, сохранив приоритет `/api/*` и `/legacy/`; удалить устаревший `apps/web/weeks/`; проверка — `PYTHONDONTWRITEBYTECODE=1 uv run python -m unittest discover -s apps/api/tests` зелёный, включая новые проверки отдачи SPA и отсутствия перехвата API и `/legacy/`.
- [x] 4.2 RP-16: обновить `README.md`, `apps/web/README.md` и `docs/architecture.md` (установка `npm ci`, сборка `npm run build`, режим разработки Vite, запуск через FastAPI); проверка — команды из документации выполняются на чистом окружении без правок `pyproject.toml` и `uv.lock`.

## 5. Сквозная проверка M3 — RP-17 / [GitHub #19](https://github.com/radik-dav/runpilot/issues/19), после группы 4

- [x] 5.1 RP-17: прогнать все автотесты (`docs/contracts/verify.py`, все наборы `unittest`, `node --test`, `npm run check`) и браузерные сценарии M1 и M2 через Playwright на собранном клиенте при ширинах 1280 и 360: демо без базы, подключение и чтение на синтетическом MCP, сбой и повтор, неполное покрытие, отключение и удаление, клавиатура и фокус; зафиксировать наблюдаемые результаты в отчёте и обновить статус M3 в `docs/roadmap.md`.

## Workflow follow-up

- Провести ревью соответствия P1, P2, P3, P5 и P6 (в том числе независимым воркером), исправить замечания и сделать коммит с PR.
- После ревью и проверок заархивировать `web-client-m3` через `openspec-archive-change` и проверить результат через `openspec validate --archived --strict`.
