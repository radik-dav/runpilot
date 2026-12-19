// Карточка занятия weeks/activity.js: диалог, ошибки источника и устаревшие ответы.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createHttpAdapter } from '../weeks/http.js';
import { mountActivity } from '../weeks/activity.js';
import { FakeEvent } from './dom.js';
import { createFetch, createPage, installGlobals, jsonResponse, textResponse, waitFor } from './page.js';
import { errorFixtures, weekFixture } from './contract.js';

const body = weekFixture('run-growth').expected.body;
const card = id => body.weeks.current.activities.find(activity => activity.id === id);
const SLOW = card('demo:current:7'); // 14 км
const FAST = card('demo:current:2'); // 7 км
const envelope = name => errorFixtures().find(fixture => fixture.meta.id === name).expected.body;

function setup(t, respond) {
  const page = createPage();
  const { fetch, calls } = createFetch(respond);
  t.after(installGlobals({ ...page.globals, fetch }));
  const dialog = page.document.querySelector('#activity');
  mountActivity(dialog, { load: url => createHttpAdapter().loadActivity(url), timeZone: () => 'Europe/Moscow' });
  const link = activity => {
    const node = page.document.createElement('a');
    node.setAttribute('href', activity.url);
    node.append('занятие');
    page.document.body.append(node);
    return node;
  };
  return {
    document: page.document,
    dialog,
    link,
    calls,
    title: () => dialog.querySelector('#activity-title')?.textContent ?? null,
    content: () => dialog.querySelector('.activity__content').textContent,
  };
}

test('клик по ссылке занятия открывает диалог и заполняет его карточкой', async t => {
  const app = setup(t, () => jsonResponse(200, SLOW));
  const link = app.link(SLOW);
  assert.equal(app.dialog.open, false);

  link.click();
  assert.equal(app.dialog.open, true);
  assert.equal(app.title(), 'Занятие');
  assert.ok(app.content().includes('Загрузка…'));
  assert.deepEqual(app.calls.map(call => call.url), [SLOW.url]);

  await waitFor(() => app.title()?.startsWith('Бег'));
  assert.equal(app.title(), 'Бег · 14 км');
  assert.deepEqual([...app.dialog.querySelectorAll('dd')].map(node => node.textContent), ['Воскресенье, 13 декабря 2026, 07:00', '1 ч 24 мин', 'demo']);
  assert.equal(app.content().includes('Загрузка…'), false);
});

test('карточка с ошибкой: диалог показывает «Занятие недоступно» и причину', async t => {
  const cases = [
    ['404 с конвертом контракта', () => jsonResponse(404, envelope('error-404-activity-not-found')), 'Занятие не найдено или недоступно в текущем профиле'],
    ['503 с конвертом контракта', () => jsonResponse(503, envelope('error-503-source-unavailable')), 'Источник временно недоступен и сохранённого снимка нет'],
    ['ошибка не в форме контракта', () => jsonResponse(404, { error: 'oops' }), 'Сервер вернул HTTP 404 с ошибкой не в форме контракта.'],
    ['не-JSON', () => textResponse(200, '<html/>'), 'Сервер вернул ответ, который не удалось разобрать.'],
    ['сбой сети', () => { throw new TypeError('Failed to fetch'); }, 'Нет соединения с сервером. Проверьте, что он запущен, и повторите попытку.'],
    ['тело 200 не карточка', () => jsonResponse(200, {}), 'Ответ источника не получен.'],
  ];
  // Ответ заглушки меняется между случаями: глобал ставится один раз, чтобы не накапливать восстановления.
  let respond = cases[0][1];
  const app = setup(t, url => respond(url));
  const link = app.link(SLOW);
  for (const [index, [name, next, message]] of cases.entries()) {
    respond = next;
    link.click();
    await waitFor(() => app.title() === 'Занятие недоступно' && app.content().includes(message));
    assert.equal(app.dialog.open, true, name);
    assert.equal(app.content(), `Занятие недоступно${message}`, name);
    assert.equal(app.content().includes('Загрузка…'), false, name);
    assert.deepEqual(app.calls.map(call => call.url), Array(index + 1).fill(SLOW.url), name);
  }
});

test('более ранний ответ карточки не заменяет свежий', async t => {
  let release;
  const pending = new Promise(resolve => {
    release = () => resolve(jsonResponse(200, SLOW));
  });
  const app = setup(t, url => (url === SLOW.url ? pending : jsonResponse(200, FAST)));
  app.link(SLOW).click();
  assert.equal(app.title(), 'Занятие');

  app.link(FAST).click();
  await waitFor(() => app.title() === 'Бег · 7 км');
  release();
  await new Promise(resolve => setTimeout(resolve, 10));
  assert.equal(app.title(), 'Бег · 7 км');
  assert.equal(app.content().includes('14 км'), false);
  assert.deepEqual(app.calls.map(call => call.url), [SLOW.url, FAST.url]);
});

test('более ранняя ошибка карточки не заменяет свежую карточку', async t => {
  let fail;
  const pending = new Promise((resolve, reject) => {
    fail = () => reject(new TypeError('Failed to fetch'));
  });
  const app = setup(t, url => (url === SLOW.url ? pending : jsonResponse(200, FAST)));
  app.link(SLOW).click();
  app.link(FAST).click();
  await waitFor(() => app.title() === 'Бег · 7 км');
  fail();
  await new Promise(resolve => setTimeout(resolve, 10));
  assert.equal(app.title(), 'Бег · 7 км');
  assert.equal(app.content().includes('Занятие недоступно'), false);
});

test('клик с модификатором и клик не по ссылке занятия диалог не открывают', async t => {
  const app = setup(t, () => jsonResponse(200, SLOW));
  const link = app.link(SLOW);

  for (const modifier of ['ctrlKey', 'metaKey', 'shiftKey', 'altKey']) {
    const event = new FakeEvent('click', { target: link });
    event[modifier] = true;
    link.dispatchEvent(event);
    assert.equal(event.defaultPrevented, false, modifier);
  }
  const middle = new FakeEvent('click', { target: link });
  middle.button = 1;
  link.dispatchEvent(middle);
  assert.equal(middle.defaultPrevented, false);

  // Ссылка на другой адрес и текст без ссылки.
  const other = app.document.createElement('a');
  other.setAttribute('href', '/api/v1/weeks?source=demo');
  other.click();
  const plain = app.document.createElement('span');
  plain.append('занятие');
  app.document.body.append(plain);
  plain.click();
  app.document.body.click();

  await new Promise(resolve => setTimeout(resolve, 10));
  assert.equal(app.dialog.open, false);
  assert.deepEqual(app.calls, []);
});
