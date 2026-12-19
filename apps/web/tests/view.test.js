// Представление weeks/view.js на подставном DOM.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { SourceError } from '../weeks/adapter.js';
import { buildActivity, buildActivityFailure, describeState, mountResult, renderControls } from '../weeks/view.js';
import { createPage, installGlobals } from './page.js';
import { emptyWeekBody, errorFixtures, weekFixture } from './contract.js';

const body = name => weekFixture(name).expected.body;
const failure = name => {
  const { expected } = errorFixtures().find(fixture => fixture.meta.id === name);
  return SourceError.fromResponse(expected.status, expected.body);
};
const QUERY = { source: 'demo', sport: 'run', week: '2026-12-07' };

function state(overrides = {}) {
  return { query: { ...QUERY }, defaultSource: 'demo', status: 'ready', body: null, error: null, selectedDay: null, ...overrides };
}

function setup(t) {
  const page = createPage();
  t.after(installGlobals({ ...page.globals, fetch: async () => { throw new Error('Представление не ходит в сеть'); } }));
  const root = page.document.querySelector('#result');
  const calls = { toggle: [], retry: 0, reset: 0 };
  const result = mountResult(root, {
    onToggleDay: weekday => calls.toggle.push(weekday),
    onRetry: () => { calls.retry += 1; },
    onResetSource: () => { calls.reset += 1; },
  });
  return { document: page.document, root, result, calls };
}

const text = (scope, selector) => [...scope.querySelectorAll(selector)].map(node => node.textContent);
const tileFacts = root => [...root.querySelectorAll('.tile')].map(tile => ({
  value: tile.querySelector('.tile__value').textContent,
  whole: tile.textContent,
}));
const currentSide = root => root.querySelectorAll('#day-details .day-side')[0];
const sessionItems = side => [...side.querySelectorAll('.sessions li')].map(item => item.children[0]);

test('run-growth: 36 км, 31 км, +5 км, +16 % и 4 занятия', t => {
  const { root, result } = setup(t);
  result.render(state({ body: body('run-growth') }));
  const [current, previous, change] = tileFacts(root);
  assert.equal(current.value, '36 км');
  assert.ok(current.whole.includes('4 занятия'));
  assert.equal(previous.value, '31 км');
  assert.equal(change.value, '+5 км');
  assert.ok(change.whole.includes('+16 %'));
  assert.equal(root.getAttribute('aria-busy'), 'false');
  assert.equal(root.querySelectorAll('.day').length, 7);
  assert.equal(text(root, '.notice').length, 0);
  assert.ok(root.textContent.includes('Бег · 7–13 декабря 2026'));
});

test('bike-decline: 45 км, 50 км, −5 км, −10 %', t => {
  const { root, result } = setup(t);
  result.render(state({ body: body('bike-decline'), query: { ...QUERY, sport: 'bike' } }));
  const [current, previous, change] = tileFacts(root);
  assert.equal(current.value, '45 км');
  assert.equal(previous.value, '50 км');
  assert.equal(change.value, '−5 км');
  assert.ok(change.whole.includes('−10 %'));
});

test('нулевая база: пояснение вместо процента', t => {
  const { root, result } = setup(t);
  result.render(state({ body: body('zero-base') }));
  const [current, previous, change] = tileFacts(root);
  assert.equal(current.value, '31 км');
  assert.equal(previous.value, '0 км');
  assert.equal(change.value, '+31 км');
  assert.equal(change.whole.includes('Процент не показан: на предыдущей неделе дистанция была 0 км'), true);
  assert.equal(change.whole.includes('%'), false);
});

test('неполное покрытие: уведомление, пропуски отдельно от дней отдыха и без разницы', t => {
  const { root, result } = setup(t);
  result.render(state({ body: body('incomplete-coverage'), query: { ...QUERY, week: '2026-10-19' } }));
  const [current, , change] = tileFacts(root);
  assert.equal(current.value, 'Итог неизвестен');
  assert.equal(change.value, 'Недоступна');
  assert.equal(/[+−]\d+ км к предыдущей/.test(root.textContent), false);
  const notice = text(root, '.notice')[0];
  assert.ok(notice.includes('Данные неполные: вывод о динамике недоступен'));
  assert.ok(notice.includes('среда 21 октября — нет данных за весь день'));
  assert.ok(notice.includes('суббота 24 октября — нет данных до 12:00'));
  assert.equal(notice.includes('среда 14 октября'), false); // день отдыха предыдущей недели — не пропуск
  assert.deepEqual(
    [...root.querySelectorAll('.day .cell__value')].map(node => node.textContent),
    ['0', '5', '8', '0', '?', '0', '6', '0', '0', '10', '?', '0', '0', '0'],
  );
});

test('обе недели без данных: «Данных за эту неделю нет»', t => {
  const { root, result } = setup(t);
  result.render(state({ body: emptyWeekBody() }));
  assert.equal(root.querySelector('.state__title').textContent, 'Данных за эту неделю нет');
  assert.equal(text(root, '.tile').length, 0);
  assert.equal(root.querySelectorAll('.day').length, 0);
  assert.equal(root.querySelector('.state').classList.contains('state--error'), false);
});

test('загрузка: «Загрузка…» и aria-busy="true"', t => {
  const { root, result } = setup(t);
  result.render(state({ status: 'loading' }));
  assert.equal(root.querySelector('.state__title').textContent, 'Загрузка…');
  assert.equal(root.getAttribute('aria-busy'), 'true');
  assert.equal(root.querySelector('[data-action="retry"]'), null);
});

test('422 invalid_week: заголовок, параметр, причина, подсказка и без кнопки повтора', t => {
  const { root, result } = setup(t);
  result.render(state({ status: 'error', error: failure('error-422-invalid-week'), query: { ...QUERY, week: '2026-12-08' } }));
  assert.equal(root.querySelector('.state__title').textContent, 'Неверный параметр запроса');
  assert.equal(root.querySelector('.state__text').textContent, 'Параметр week должен быть понедельником в формате YYYY-MM-DD');
  assert.deepEqual(text(root, '.state__facts dt'), ['Параметр', 'Причина']);
  assert.deepEqual(text(root, '.state__facts dd'), ['week = 2026-12-08', 'дата не является понедельником']);
  assert.ok(root.textContent.includes('Выберите понедельник в списке недель.'));
  assert.equal(root.querySelector('[data-action="retry"]'), null);
  assert.equal(root.querySelector('.state__code').textContent, '422 · invalid_week');
  assert.equal(root.getAttribute('aria-busy'), 'false');
});

test('422 invalid_sport: список допустимых значений', t => {
  const { root, result } = setup(t);
  result.render(state({ status: 'error', error: failure('error-422-invalid-sport'), query: { ...QUERY, sport: 'swim' } }));
  assert.equal(root.querySelector('.state__facts dd').textContent, 'sport = swim (поддерживается: run, bike)');
  assert.ok(root.textContent.includes('Выберите бег или велосипед.'));
  assert.equal(root.querySelector('[data-action="retry"]'), null);
});

test('404: кнопка возврата к источнику', t => {
  const { root, result } = setup(t);
  result.render(state({ status: 'error', error: failure('error-404-source-not-found'), query: { ...QUERY, source: 'unknown-source' } }));
  assert.equal(root.querySelector('.state__title').textContent, 'Источник не найден');
  assert.equal(root.querySelector('[data-action="reset-source"]').textContent, 'Вернуться к источнику demo');
  assert.equal(root.querySelector('[data-action="retry"]'), null);
});

test('503: кнопка «Повторить» и последний успешный обмен', t => {
  const { root, result } = setup(t);
  result.render(state({ status: 'error', error: failure('error-503-source-unavailable'), query: { ...QUERY, source: 'garmin' } }));
  assert.equal(root.querySelector('.state__title').textContent, 'Источник временно недоступен');
  assert.deepEqual(text(root, 'button[data-action]'), ['Повторить', 'Вернуться к источнику demo']);
  assert.deepEqual(text(root, '.state__facts dd'), ['garmin', 'нет']);
});

test('общий сбой: заголовок, «Повторить» и без строки с кодом', t => {
  const { root, result } = setup(t);
  result.render(state({ status: 'error', error: new SourceError({ hint: 'Нет соединения с сервером.' }) }));
  assert.equal(root.querySelector('.state__title').textContent, 'Не удалось загрузить данные');
  assert.equal(root.querySelector('.state__text').textContent, 'Нет соединения с сервером.');
  assert.deepEqual(text(root, 'button[data-action]'), ['Повторить']);
  assert.equal(root.querySelector('.state__code'), null);
  // Некорректный конверт тоже приходит общим сбоем: код строки быть не должно.
  result.render(state({ status: 'error', error: SourceError.fromResponse(422, { error: 'oops' }) }));
  assert.equal(root.querySelector('.state__title').textContent, 'Не удалось загрузить данные');
  assert.equal(root.querySelector('.state__code'), null);
  assert.deepEqual(text(root, 'button[data-action]'), ['Повторить']);
});

const UNSAFE_URLS = [
  'javascript:alert(1)',
  'JAVASCRIPT:alert(1)',
  ' javascript:alert(1)',
  'data:text/html,<script>alert(1)</script>',
  'https://evil.example/api/v1/activities/demo:current:7',
  '//evil.example/api/v1/activities/demo:current:7',
  'http://127.0.0.1:8765/api/v1/activities/demo:current:7',
  '/api/v1/activities/demo:previous:7',
  '/api/v1/activities/',
  null,
  123,
];

test('безопасность ссылок: недопустимый url занятия отрисовывается текстом без href', t => {
  const { root, result } = setup(t);
  const render = change => {
    const unsafe = body('run-growth');
    change(unsafe.weeks.current.activities.find(item => item.id === 'demo:current:7'), unsafe);
    result.render(state({ body: unsafe, selectedDay: 7 }));
    const [currentWeek, previousWeek] = root.querySelectorAll('#day-details .day-side');
    return { current: sessionItems(currentWeek)[0], previous: sessionItems(previousWeek)[0] };
  };
  for (const url of UNSAFE_URLS) {
    const { current, previous } = render(activity => { activity.url = url; });
    assert.equal(current.tagName, 'SPAN', String(url));
    assert.equal(current.hasAttribute('href'), false, String(url));
    assert.equal(current.classList.contains('session'), true, String(url));
    assert.ok(current.textContent.includes('14 км'), String(url));
    // Занятие предыдущей недели с допустимым url остаётся ссылкой.
    assert.equal(previous.getAttribute('href'), '/api/v1/activities/demo:previous:7', String(url));
  }
  // Отсутствующий url и не-строковый id занятия — тоже текст.
  for (const change of [activity => delete activity.url, (activity, unsafe) => {
    activity.id = 7;
    unsafe.weeks.current.days[6].activity_ids = [7];
  }]) {
    const { current } = render(change);
    assert.equal(current.tagName, 'SPAN');
    assert.equal(current.hasAttribute('href'), false);
  }

  const valid = body('run-growth');
  result.render(state({ body: valid, selectedDay: 7 }));
  const [link] = sessionItems(currentSide(root));
  assert.equal(link.tagName, 'A');
  assert.equal(link.getAttribute('href'), '/api/v1/activities/demo:current:7');
  assert.ok(link.textContent.includes('14 км'));
});

test('замечание 1: день с отсутствующим занятием в activity_ids отрисовывается без исключения', t => {
  const { root, result, calls } = setup(t);
  const broken = body('run-growth');
  broken.weeks.current.days[6].activity_ids.push('demo:missing:1');
  assert.doesNotThrow(() => result.render(state({ body: broken, selectedDay: 7 })));
  assert.equal(sessionItems(currentSide(root)).length, 1);
  assert.equal(root.querySelector('.day-side__summary').textContent, '14 км · 1 занятие · 1 ч 24 мин');
  // Тот же путь — через клик по дню.
  result.render(state({ body: broken }));
  root.querySelector('.day[data-weekday="7"]').click();
  assert.deepEqual(calls.toggle, [7]);
  assert.doesNotThrow(() => result.selectDay(7));
  assert.equal(sessionItems(currentSide(root)).length, 1);
});

test('замечание 2: конверт 422 без details.field не даёт пустой строки «Параметр»', t => {
  const { root, result } = setup(t);
  const render = details => result.render(state({
    status: 'error',
    error: SourceError.fromResponse(422, { error: { code: 'invalid_sport', message: 'Поддерживаются только виды спорта run и bike', details } }),
  }));
  render({});
  assert.deepEqual(text(root, '.state__facts dt'), []);
  render({ allowed: ['run', 'bike'] });
  assert.equal(text(root, '.state__facts dt').includes('Параметр'), false);
  // С полем строка на месте.
  render({ field: 'sport', value: 'swim', allowed: ['run', 'bike'] });
  assert.deepEqual(text(root, '.state__facts dd'), ['sport = swim (поддерживается: run, bike)']);
});

// Тело, в котором пуста только одна неделя: вторая берётся из run-growth без изменений.
function oneEmptyWeek(emptyRole) {
  const partial = emptyWeekBody();
  const full = body('run-growth').weeks[emptyRole === 'current' ? 'previous' : 'current'];
  partial.weeks[emptyRole === 'current' ? 'previous' : 'current'] = full;
  return partial;
}

test('пуста только одна из недель: вторая показывается как обычно, а не состоянием «нет данных»', t => {
  const { root, result } = setup(t);
  for (const [emptyRole, expected] of [
    ['current', ['Итог неизвестен', '31 км', 'Недоступна']],
    ['previous', ['36 км', 'Итог неизвестен', 'Недоступна']],
  ]) {
    const partial = oneEmptyWeek(emptyRole);
    result.render(state({ body: partial }));
    assert.deepEqual(tileFacts(root).map(tile => tile.value), expected, `пустая неделя: ${emptyRole}`);
    assert.equal(root.textContent.includes('Данных за эту неделю нет'), false, emptyRole);
    assert.equal(root.querySelectorAll('.day').length, 7, emptyRole);
    // Дни пустой недели перечислены как пропуски — все семь; полная неделя в уведомление не попадает.
    const notice = text(root, '.notice')[0];
    const emptyLabel = emptyRole === 'current' ? 'Выбранная неделя (7–13 декабря 2026)' : 'Предыдущая неделя (30 ноября 2026 – 6 декабря 2026)';
    const fullLabel = emptyRole === 'current' ? 'Предыдущая неделя (' : 'Выбранная неделя (';
    assert.ok(notice.includes(emptyLabel), emptyRole);
    assert.equal(notice.split('нет данных за весь день').length - 1, 7, emptyRole);
    assert.equal(notice.includes(fullLabel), false, emptyRole);
    assert.ok(tileFacts(root)[emptyRole === 'current' ? 0 : 1].whole.includes('Неполное покрытие — 0 из 7 дней.'), emptyRole);
    assert.equal(
      describeState(state({ body: partial })),
      emptyRole === 'current'
        ? 'Бег, неделя 7–13 декабря 2026. Выбранная неделя: итог неизвестен, предыдущая неделя: 31 км. Вывод о динамике недоступен.'
        : 'Бег, неделя 7–13 декабря 2026. Выбранная неделя: 36 км, предыдущая неделя: итог неизвестен. Вывод о динамике недоступен.',
      emptyRole,
    );
  }
});

test('aria-expanded у кнопок дней: до раскрытия все «false», после — только выбранный день', t => {
  const { root, result } = setup(t);
  const expanded = () => [...root.querySelectorAll('.day')].map(day => day.getAttribute('aria-expanded'));
  result.render(state({ body: body('run-growth') }));
  assert.deepEqual(expanded(), Array(7).fill('false'));
  assert.deepEqual([...root.querySelectorAll('.day')].map(day => day.getAttribute('aria-controls')), Array(7).fill('day-details'));

  result.render(state({ body: body('run-growth'), selectedDay: 3 }));
  assert.deepEqual(expanded(), ['false', 'false', 'true', 'false', 'false', 'false', 'false']);
  assert.equal(root.querySelector('#day-details').hidden, false);

  result.render(state({ body: body('run-growth'), selectedDay: 7 }));
  assert.deepEqual(expanded(), ['false', 'false', 'false', 'false', 'false', 'false', 'true']);
});

test('таблица дней: отдых, занятие, отсутствие данных и неполные данные различаются текстом', t => {
  const { root, result } = setup(t);
  const table = () => [...root.querySelectorAll('.table-view tbody tr')].map(row => [...row.children].map(cell => cell.textContent));
  result.render(state({ body: body('incomplete-coverage'), query: { ...QUERY, week: '2026-10-19' } }));
  assert.deepEqual(text(root, '.table-view thead th'), ['День', 'Выбранная неделя, 19–25 октября 2026', 'Предыдущая неделя, 12–18 октября 2026']);
  assert.deepEqual(table(), [
    ['Пн, 19 октября', '0 км, отдых', '5 км'],
    ['Вт, 20 октября', '8 км', '0 км, отдых'],
    ['Ср, 21 октября', 'нет данных', '0 км, отдых'],
    ['Чт, 22 октября', '6 км', '0 км, отдых'],
    ['Пт, 23 октября', '0 км, отдых', '10 км'],
    ['Сб, 24 октября', 'неполные данные', '0 км, отдых'],
    ['Вс, 25 октября', '0 км, отдых', '0 км, отдых'],
  ]);

  // Неполный день без пробела покрытия — занятие с неизвестной дистанцией.
  result.render(state({ body: body('null-distance'), query: { ...QUERY, week: '2026-11-02' } }));
  assert.deepEqual(table()[3], ['Чт, 5 ноября', 'дистанция неизвестна', '0 км, отдых']);
  assert.deepEqual(table()[1], ['Вт, 3 ноября', '12 км', '10 км']);
});

test('занятие без дистанции или длительности показывается с пояснением', t => {
  const { root, result } = setup(t);
  const unknown = body('null-distance');
  const activity = unknown.weeks.current.activities.find(item => item.id === 'demo:null:curr:4');
  const render = () => {
    result.render(state({ body: unknown, query: { ...QUERY, week: '2026-11-02' }, selectedDay: 4 }));
    return sessionItems(currentSide(root))[0].textContent;
  };
  assert.equal(activity.distance_m, null);
  assert.equal(render(), 'Четверг, 5 ноября: 21:00 · дистанция неизвестна · 40 мин');

  Object.assign(activity, { distance_m: 5000, duration_s: null });
  assert.equal(render(), 'Четверг, 5 ноября: 21:00 · 5 км · длительность неизвестна');

  Object.assign(activity, { distance_m: null, duration_s: null });
  assert.equal(render(), 'Четверг, 5 ноября: 21:00 · дистанция неизвестна · длительность неизвестна');
});

test('причина недоступной разницы названа по-русски, в порядке контракта', t => {
  const { root, result } = setup(t);
  const reason = name => {
    const source = body(name);
    result.render(state({ body: source, query: { ...QUERY, week: source.weeks.current.week_start } }));
    return tileFacts(root)[2].whole;
  };
  assert.equal(reason('incomplete-coverage'), 'Разница с предыдущей неделейНедоступнаВывод о динамике недоступен: неполное покрытие истории.');
  assert.equal(reason('null-distance'), 'Разница с предыдущей неделейНедоступнаВывод о динамике недоступен: занятие без дистанции.');

  const both = body('null-distance');
  both.comparison.unavailable_reasons = ['incomplete_coverage', 'unknown_distance'];
  result.render(state({ body: both, query: { ...QUERY, week: '2026-11-02' } }));
  assert.equal(tileFacts(root)[2].whole, 'Разница с предыдущей неделейНедоступнаВывод о динамике недоступен: неполное покрытие истории, занятие без дистанции.');

  // Незнакомая причина показывается своим кодом, а не исчезает.
  const strange = body('run-growth');
  Object.assign(strange.comparison, { status: 'incomplete', dynamics_available: false, change_m: null, change_percent: null, unavailable_reasons: ['new_reason'] });
  result.render(state({ body: strange }));
  assert.equal(tileFacts(root)[2].whole, 'Разница с предыдущей неделейНедоступнаВывод о динамике недоступен: new_reason.');
});

test('клик по дню вызывает onToggleDay и раскрывает занятия обеих недель', t => {
  const { root, result, calls } = setup(t);
  result.render(state({ body: body('run-growth') }));
  assert.equal(root.querySelector('#day-details').hidden, true);
  root.querySelector('.day[data-weekday="7"]').click();
  assert.deepEqual(calls.toggle, [7]);
  result.selectDay(7);
  const details = root.querySelector('#day-details');
  assert.equal(details.hidden, false);
  assert.equal(root.querySelector('.day[data-weekday="7"]').getAttribute('aria-expanded'), 'true');
  assert.equal(root.querySelector('.day[data-weekday="6"]').getAttribute('aria-expanded'), 'false');
  const [current, previous] = details.querySelectorAll('.day-side');
  assert.ok(current.textContent.includes('13 декабря'));
  assert.deepEqual(current.querySelectorAll('a').map(node => node.getAttribute('href')), ['/api/v1/activities/demo:current:7']);
  assert.ok(current.textContent.includes('14 км'));
  assert.ok(previous.textContent.includes('6 декабря') && previous.textContent.includes('12 км'));
  assert.ok(details.scrollIntoViewCalls >= 1);
  result.selectDay(null);
  assert.equal(details.hidden, true);
});

test('кнопки повтора и возврата вызывают свои действия', t => {
  const { root, result, calls } = setup(t);
  result.render(state({ status: 'error', error: failure('error-503-source-unavailable'), query: { ...QUERY, source: 'garmin' } }));
  root.querySelector('[data-action="retry"]').click();
  assert.equal(calls.retry, 1);
  root.querySelector('[data-action="reset-source"]').click();
  assert.equal(calls.reset, 1);
  root.querySelector('.state__text').click();
  assert.deepEqual(calls, { toggle: [], retry: 1, reset: 1 });
});

test('после перерисовки фокус возвращается на кнопку повтора, иначе — на область результата', t => {
  const { document, root, result } = setup(t);
  const error = state({ status: 'error', error: failure('error-503-source-unavailable'), query: { ...QUERY, source: 'garmin' } });
  result.render(error);
  root.querySelector('[data-action="retry"]').focus();
  result.render(state({ status: 'loading' }));
  assert.equal(document.activeElement, root);
  result.render(error);
  assert.equal(document.activeElement.dataset.action, 'retry');
  result.render(state({ body: body('run-growth') }));
  assert.equal(document.activeElement, root);
});

test('тексты describeState', t => {
  assert.equal(describeState(state({ status: 'loading' })), 'Загрузка: Бег, неделя 7–13 декабря 2026.');
  assert.equal(
    describeState(state({ body: body('run-growth') })),
    'Бег, неделя 7–13 декабря 2026. Выбранная неделя: 36 км, предыдущая неделя: 31 км. Разница +5 км.',
  );
  assert.equal(
    describeState(state({ body: body('incomplete-coverage'), query: { ...QUERY, week: '2026-10-19' } })),
    'Бег, неделя 19–25 октября 2026. Выбранная неделя: итог неизвестен, предыдущая неделя: 15 км. Вывод о динамике недоступен.',
  );
  assert.equal(describeState(state({ body: emptyWeekBody() })), 'Бег, неделя 7–13 декабря 2026. Данных за эту неделю нет.');
  assert.equal(
    describeState(state({ status: 'error', error: failure('error-422-invalid-week'), query: { ...QUERY, week: '2026-12-08' } })),
    'Неверный параметр запроса. Параметр week должен быть понедельником в формате YYYY-MM-DD',
  );
  assert.equal(
    describeState(state({ status: 'error', error: new SourceError({ hint: 'Нет соединения с сервером.' }) })),
    'Не удалось загрузить данные. Нет соединения с сервером.',
  );
});

test('buildActivity и buildActivityFailure', t => {
  setup(t);
  const card = body('run-growth').weeks.current.activities[3];
  const nodes = buildActivity(card, 'Europe/Moscow');
  assert.equal(nodes[0].textContent, 'Бег · 14 км');
  assert.deepEqual([...nodes[1].querySelectorAll('dd')].map(node => node.textContent), ['Воскресенье, 13 декабря 2026, 07:00', '1 ч 24 мин', 'demo']);

  const unknown = buildActivity({ ...card, distance_m: null, duration_s: null }, 'Europe/Moscow');
  assert.equal(unknown[0].textContent, 'Бег · дистанция неизвестна');
  assert.deepEqual([...unknown[1].querySelectorAll('dd')].map(node => node.textContent), ['Воскресенье, 13 декабря 2026, 07:00', 'длительность неизвестна', 'demo']);

  const missing = buildActivityFailure(failure('error-404-activity-not-found'));
  assert.equal(missing[0].textContent, 'Занятие недоступно');
  assert.equal(missing[1].textContent, 'Занятие не найдено или недоступно в текущем профиле');
  assert.equal(buildActivityFailure(new SourceError({}))[1].textContent, 'Ответ источника не получен.');
  assert.equal(buildActivityFailure(new SourceError({ hint: 'Нет соединения.' }))[1].textContent, 'Нет соединения.');
});

test('renderControls: спорт, недели, источник и значок демо', t => {
  const { document } = setup(t);
  const controls = {
    radios: [...document.querySelectorAll('input[name="sport"]')],
    week: document.querySelector('#week'),
    sourceName: document.querySelector('#source-name'),
    sourceBadge: document.querySelector('#source-badge'),
  };
  renderControls(controls, state({ query: { source: 'garmin', sport: 'bike', week: '2026-11-30' }, weeks: ['2026-12-07', '2026-11-30'] }));
  assert.deepEqual(controls.radios.map(radio => radio.checked), [false, true]);
  assert.deepEqual(text(controls.week, 'option'), ['7–13 декабря 2026', '30 ноября 2026 – 6 декабря 2026']);
  assert.equal(controls.week.value, '2026-11-30');
  assert.equal(controls.week.disabled, false);
  assert.equal(controls.sourceName.textContent, 'garmin');
  assert.equal(controls.sourceBadge.hidden, true);

  // Неделя вне списка всё равно показывается, а без недель список закрыт.
  renderControls(controls, state({ query: { source: 'demo', sport: 'swim', week: '1999-01-04' }, weeks: ['2026-12-07'] }));
  assert.deepEqual(text(controls.week, 'option'), ['7–13 декабря 2026', '1999-01-04']);
  assert.deepEqual(controls.radios.map(radio => radio.checked), [false, false]);
  renderControls(controls, state({ query: { ...QUERY, week: null }, weeks: [] }));
  assert.equal(controls.week.disabled, true);
  assert.equal(controls.week.value, '');
  assert.equal(controls.sourceBadge.hidden, false);
});
