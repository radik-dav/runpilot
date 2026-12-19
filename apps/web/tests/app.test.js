// Управление weeks/app.js на подставном DOM и заглушке fetch.
// Каждый тест импортирует модуль заново — с уникальным запросом в адресе — и получает свой экземпляр.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { FakeEvent } from './dom.js';
import { createFetch, createPage, installGlobals, jsonResponse, waitFor } from './page.js';
import { errorFixtures, weekFixture } from './contract.js';

const RUN_URL = '/api/v1/weeks?source=demo&sport=run&week=2026-12-07';
const BIKE_URL = '/api/v1/weeks?source=demo&sport=bike&week=2026-12-07';
const ZERO_URL = '/api/v1/weeks?source=demo&sport=run&week=2026-11-30';
const UNKNOWN_URL = '/api/v1/weeks?source=unknown-source&sport=run&week=2026-12-07';
const ACTIVITY_URL = '/api/v1/activities/demo:current:7';

const bodies = Object.fromEntries(['run-growth', 'bike-decline', 'zero-base'].map(name => [name, weekFixture(name).expected.body]));
const envelopes = Object.fromEntries(errorFixtures().map(fixture => [fixture.meta.id, fixture.expected.body]));

let counter = 0;

async function startApp(t, { search, respond }) {
  const page = createPage(search);
  const { fetch, calls } = createFetch(respond);
  t.after(installGlobals({ ...page.globals, fetch }));
  const root = page.document.querySelector('#result');
  let renders = 0;
  const replaceChildren = root.replaceChildren.bind(root);
  root.replaceChildren = (...nodes) => {
    renders += 1;
    replaceChildren(...nodes);
  };
  await import(new URL(`../weeks/app.js?test=${++counter}`, import.meta.url));
  return {
    ...page,
    root,
    calls,
    renders: () => renders,
    settled: () => waitFor(() => root.getAttribute('aria-busy') === 'false'),
    radio: sport => page.document.querySelector(`input[name="sport"][value="${sport}"]`),
  };
}

const tiles = root => [...root.querySelectorAll('.tile__value')].map(node => node.textContent);
const change = element => element.dispatchEvent(new FakeEvent('change', { target: element }));
const notFound = () => jsonResponse(404, { detail: 'Not Found' });
const serve = table => url => table[url]?.() ?? notFound();

async function switchToBike(app) {
  app.radio('bike').checked = true;
  app.radio('run').checked = false;
  change(app.radio('bike'));
}

test('первый запрос отрисовывает данные бега и записывает адрес с параметрами', async t => {
  const app = await startApp(t, { search: '?source=demo&sport=run&week=2026-12-07', respond: serve({ [RUN_URL]: () => jsonResponse(200, bodies['run-growth']) }) });
  await app.settled();
  assert.deepEqual(app.calls.map(call => call.url), [RUN_URL]);
  assert.deepEqual(tiles(app.root), ['36 км', '31 км', '+5 км']);
  assert.equal(app.root.querySelectorAll('.day').length, 7);
  assert.equal(app.document.querySelector('#source-name').textContent, 'demo');
  assert.equal(app.document.querySelector('#source-badge').hidden, false);
  assert.deepEqual(app.document.querySelectorAll('input[name="sport"]').map(radio => radio.checked), [true, false]);
  const week = app.document.querySelector('#week');
  assert.equal(week.value, '2026-12-07');
  assert.equal(week.querySelectorAll('option').length, 52);
  assert.equal(app.renders(), 2); // загрузка и готовое состояние
  assert.deepEqual(app.urls, ['/?source=demo&sport=run&week=2026-12-07']);
});

test('защита от устаревших ответов: поздний первый ответ не заменяет свежий', async t => {
  const app = await startApp(t, {
    search: '?source=demo&sport=run&week=2026-12-07&delay=run:60,bike:5',
    respond: serve({ [RUN_URL]: () => jsonResponse(200, bodies['run-growth']), [BIKE_URL]: () => jsonResponse(200, bodies['bike-decline']) }),
  });
  // Первый запрос ждёт свою задержку; пользователь сразу переключает спорт.
  await switchToBike(app);
  await app.settled();
  assert.deepEqual(tiles(app.root), ['45 км', '50 км', '−5 км']);
  // Дождаться, когда медленный первый запрос отправлен и его ответ обработан.
  await waitFor(() => app.calls.length === 2);
  await new Promise(resolve => setTimeout(resolve, 20));

  assert.deepEqual(app.calls.map(call => call.url), [BIKE_URL, RUN_URL]);
  assert.deepEqual(tiles(app.root), ['45 км', '50 км', '−5 км']);
  assert.equal(app.root.textContent.includes('36 км'), false);
  // Загрузка, загрузка после переключения и готовый велосипед; устаревший ответ перерисовки не вызвал.
  assert.equal(app.renders(), 3);
  assert.equal(app.urls.at(-1), '/?source=demo&sport=bike&week=2026-12-07&delay=run%3A60%2Cbike%3A5');
});

test('устаревшая ошибка не появляется поверх свежих данных', async t => {
  const app = await startApp(t, {
    search: '?source=demo&sport=run&week=2026-12-07&delay=run:60,bike:5',
    respond: serve({ [RUN_URL]: () => jsonResponse(503, envelopes['error-503-source-unavailable']), [BIKE_URL]: () => jsonResponse(200, bodies['bike-decline']) }),
  });
  await switchToBike(app);
  await app.settled();
  await waitFor(() => app.calls.length === 2);
  await new Promise(resolve => setTimeout(resolve, 20));
  app.flushFrames();

  assert.deepEqual(tiles(app.root), ['45 км', '50 км', '−5 км']);
  assert.equal(app.root.querySelector('.state--error'), null);
  assert.equal(app.document.querySelector('#alert').textContent, '');
  assert.equal(app.renders(), 3);
});

test('после ошибки «Повторить» выполняет новый запрос и отрисовывает данные', async t => {
  let attempts = 0;
  const app = await startApp(t, {
    search: '?source=demo&sport=run&week=2026-12-07',
    respond: url => (url === RUN_URL && ++attempts === 1 ? jsonResponse(503, envelopes['error-503-source-unavailable']) : jsonResponse(200, bodies['run-growth'])),
  });
  await app.settled();
  assert.equal(app.root.querySelector('.state__title').textContent, 'Источник временно недоступен');
  app.flushFrames();
  assert.ok(app.document.querySelector('#alert').textContent.includes('Источник временно недоступен'));

  app.root.querySelector('[data-action="retry"]').click();
  await waitFor(() => app.root.querySelector('.tile') !== null);
  assert.equal(app.calls.length, 2);
  assert.deepEqual(tiles(app.root), ['36 км', '31 км', '+5 км']);
  assert.equal(app.renders(), 4); // загрузка, ошибка, загрузка, готовое состояние
  app.flushFrames();
  assert.equal(app.document.querySelector('#alert').textContent, '');
});

test('?source=unknown-source даёт состояние 404, а кнопка возврата загружает демо', async t => {
  const app = await startApp(t, {
    search: '?source=unknown-source&sport=run&week=2026-12-07',
    respond: serve({ [UNKNOWN_URL]: () => jsonResponse(404, envelopes['error-404-source-not-found']), [RUN_URL]: () => jsonResponse(200, bodies['run-growth']) }),
  });
  await app.settled();
  assert.equal(app.root.querySelector('.state__title').textContent, 'Источник не найден');
  assert.equal(app.document.querySelector('#source-name').textContent, 'unknown-source');
  assert.equal(app.document.querySelector('#source-badge').hidden, true);
  const reset = app.root.querySelector('[data-action="reset-source"]');
  assert.equal(reset.textContent, 'Вернуться к источнику demo');

  reset.click();
  await waitFor(() => app.root.querySelector('.tile') !== null);
  assert.deepEqual(app.calls.map(call => call.url), [UNKNOWN_URL, RUN_URL]);
  assert.deepEqual(tiles(app.root), ['36 км', '31 км', '+5 км']);
  assert.equal(app.document.querySelector('#source-name').textContent, 'demo');
  assert.equal(app.urls.at(-1), '/?source=demo&sport=run&week=2026-12-07');
});

test('смена недели и дня отражается в адресе', async t => {
  const app = await startApp(t, {
    search: '?source=demo&sport=run&week=2026-12-07',
    respond: serve({ [RUN_URL]: () => jsonResponse(200, bodies['run-growth']), [ZERO_URL]: () => jsonResponse(200, bodies['zero-base']) }),
  });
  await app.settled();
  const week = app.document.querySelector('#week');
  week.value = '2026-11-30';
  change(week);
  await waitFor(() => app.calls.length === 2 && app.root.querySelector('.tile') !== null);
  assert.deepEqual(app.calls.map(call => call.url), [RUN_URL, ZERO_URL]);
  assert.deepEqual(tiles(app.root), ['31 км', '0 км', '+31 км']);
  assert.equal(app.urls.at(-1), '/?source=demo&sport=run&week=2026-11-30');

  app.root.querySelector('.day[data-weekday="7"]').click();
  assert.equal(app.urls.at(-1), '/?source=demo&sport=run&week=2026-11-30&day=7');
  assert.equal(app.root.querySelector('#day-details').hidden, false);
});

test('клик по допустимой ссылке занятия вызывает loadActivity и заполняет диалог', async t => {
  const card = bodies['run-growth'].weeks.current.activities[3];
  const app = await startApp(t, {
    search: '?source=demo&sport=run&week=2026-12-07&day=7',
    respond: serve({ [RUN_URL]: () => jsonResponse(200, bodies['run-growth']), [ACTIVITY_URL]: () => jsonResponse(200, card) }),
  });
  await app.settled();
  const dialog = app.document.querySelector('#activity');
  assert.equal(dialog.open, false);
  const link = app.root.querySelector(`#day-details a[href="${ACTIVITY_URL}"]`);
  assert.notEqual(link, null);

  link.click();
  await waitFor(() => dialog.querySelector('#activity-title')?.textContent.startsWith('Бег'));
  assert.equal(dialog.open, true);
  assert.equal(dialog.querySelector('#activity-title').textContent, 'Бег · 14 км');
  assert.deepEqual([...dialog.querySelectorAll('dd')].map(node => node.textContent), ['Воскресенье, 13 декабря 2026, 07:00', '1 ч 24 мин', 'demo']);
  assert.equal(app.calls.at(-1).url, ACTIVITY_URL);
  // Ссылка не ведёт себя как переход: адрес страницы не изменился.
  assert.equal(app.urls.length, 1);
});

test('занятие с недопустимым url отрисовывается текстом и не открывает карточку', async t => {
  const unsafe = structuredClone(bodies['run-growth']);
  unsafe.weeks.current.activities.find(activity => activity.id === 'demo:current:7').url = 'javascript:alert(1)';
  const app = await startApp(t, { search: '?source=demo&sport=run&week=2026-12-07&day=7', respond: () => jsonResponse(200, unsafe) });
  await app.settled();
  const [currentWeek] = app.root.querySelectorAll('#day-details .day-side');
  const [plain] = currentWeek.querySelectorAll('.sessions li');
  assert.equal(plain.children[0].tagName, 'SPAN');

  plain.children[0].click();
  assert.equal(app.document.querySelector('#activity').open, false);
  assert.equal(app.calls.length, 1);
});

test('повтор повторяет тот же запрос: неделя вне списка и источник garmin', async t => {
  const FAR_URL = '/api/v1/weeks?source=garmin&sport=run&week=2020-01-06';
  const app = await startApp(t, { search: '?source=garmin&sport=run&week=2020-01-06', respond: serve({ [FAR_URL]: () => jsonResponse(503, envelopes['error-503-source-unavailable']) }) });
  await app.settled();
  assert.equal(app.root.querySelector('.state__title').textContent, 'Источник временно недоступен');

  app.root.querySelector('[data-action="retry"]').click();
  await waitFor(() => app.calls.length === 2 && app.root.querySelector('[data-action="retry"]') !== null);
  assert.deepEqual(app.calls.map(call => call.url), [FAR_URL, FAR_URL]);
  assert.equal(app.document.querySelector('#week').value, '2020-01-06');
  assert.equal(app.urls.at(-1), '/?source=garmin&sport=run&week=2020-01-06');
});

test('повторный клик по дню сворачивает его и убирает day из адреса', async t => {
  const app = await startApp(t, { search: '?source=demo&sport=run&week=2026-12-07', respond: serve({ [RUN_URL]: () => jsonResponse(200, bodies['run-growth']) }) });
  await app.settled();
  const day = () => app.root.querySelector('.day[data-weekday="3"]');
  const details = () => app.root.querySelector('#day-details');
  assert.equal(day().getAttribute('aria-expanded'), 'false');
  assert.equal(details().hidden, true);

  day().click();
  assert.equal(day().getAttribute('aria-expanded'), 'true');
  assert.equal(details().hidden, false);
  assert.equal(app.urls.at(-1), '/?source=demo&sport=run&week=2026-12-07&day=3');

  day().click();
  assert.equal(day().getAttribute('aria-expanded'), 'false');
  assert.equal(details().hidden, true);
  assert.equal(app.urls.at(-1), '/?source=demo&sport=run&week=2026-12-07');

  day().click();
  assert.equal(day().getAttribute('aria-expanded'), 'true');
  assert.equal(app.urls.at(-1), '/?source=demo&sport=run&week=2026-12-07&day=3');
  // Раскрытие дня — локальное: новых запросов нет.
  assert.equal(app.calls.length, 1);
});

test('при смене спорта неделя вне календаря заменяется самой новой, а внутри календаря сохраняется', async t => {
  const FAR_RUN_URL = '/api/v1/weeks?source=demo&sport=run&week=2020-01-06';
  const bySport = url => jsonResponse(200, url.includes('sport=bike') ? bodies['bike-decline'] : bodies['run-growth']);
  const app = await startApp(t, { search: '?source=demo&sport=run&week=2020-01-06', respond: bySport });
  await app.settled();
  // Неделя из адреса запрашивается как есть — источник сам отвечает на неё.
  assert.deepEqual(app.calls.map(call => call.url), [FAR_RUN_URL]);
  const newest = app.document.querySelector('#week').querySelector('option').getAttribute('value');
  assert.notEqual(newest, '2020-01-06');
  assert.deepEqual(tiles(app.root), ['36 км', '31 км', '+5 км']);

  // Вне календаря: после смены спорта берётся самая новая неделя.
  await switchToBike(app);
  await waitFor(() => app.calls.length === 2 && app.root.querySelector('.tile') !== null);
  assert.equal(app.calls[1].url, `/api/v1/weeks?source=demo&sport=bike&week=${newest}`);
  assert.deepEqual(tiles(app.root), ['45 км', '50 км', '−5 км']);
  assert.equal(app.document.querySelector('#week').value, newest);
  assert.equal(app.urls.at(-1), `/?source=demo&sport=bike&week=${newest}`);

  // Внутри календаря: неделя сохраняется при любой смене спорта.
  app.radio('run').checked = true;
  app.radio('bike').checked = false;
  change(app.radio('run'));
  await waitFor(() => app.calls.length === 3 && tiles(app.root)[0] === '36 км');
  assert.equal(app.calls[2].url, `/api/v1/weeks?source=demo&sport=run&week=${newest}`);
  assert.equal(app.urls.at(-1), `/?source=demo&sport=run&week=${newest}`);
});
