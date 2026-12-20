// Адаптер HTTP weeks/http.js: календарь завершённых недель, адреса, конверты ошибок и задержка.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { SourceError, parseDelaySpec } from '../weeks/adapter.js';
import { completedWeeks, createHttpAdapter } from '../weeks/http.js';
import { toUtcDate } from '../weeks/format.js';
import { createFetch, installGlobals, jsonResponse, textResponse } from './page.js';
import { errorFixtures, weekFixture } from './contract.js';

const QUERY = { source: 'demo', sport: 'run', week: '2026-12-07' };
const WEEKS_URL = '/api/v1/weeks?source=demo&sport=run&week=2026-12-07';
const BIKE_URL = '/api/v1/weeks?source=demo&sport=bike&week=2026-12-07';
const WEEK = 7 * 24 * 60 * 60 * 1000;

// Локальная дата — как new Date() в браузере: результат не зависит от зоны процесса.
const day = (year, month, date, hours = 0, minutes = 0) => new Date(year, month - 1, date, hours, minutes);

function checkWeeks(today, first) {
  const weeks = completedWeeks(today);
  assert.equal(weeks.length, 52, today);
  assert.equal(weeks[0], first, today);
  assert.equal(new Set(weeks).size, 52, today);
  weeks.forEach((week, index) => {
    assert.equal(toUtcDate(week).getUTCDay(), 1, `${week} — не понедельник`);
    if (index) assert.equal(toUtcDate(weeks[index - 1]) - toUtcDate(week), WEEK, `${weeks[index]} идёт не через 7 дней после ${weeks[index - 1]}`);
  });
}

test('completedWeeks: 52 понедельника, первый — неделя перед неделей today', () => {
  checkWeeks(day(2026, 12, 20), '2026-12-07'); // воскресенье
  checkWeeks(day(2026, 12, 21), '2026-12-14'); // понедельник
  checkWeeks(day(2026, 12, 19), '2026-12-07'); // суббота
  checkWeeks(day(2026, 12, 21, 0, 5), '2026-12-14'); // только что наступил понедельник
  checkWeeks(day(2026, 12, 20, 23, 59), '2026-12-07'); // последняя минута воскресенья
});

test('completedWeeks на границе месяца и года', () => {
  checkWeeks(day(2026, 11, 1), '2026-10-19'); // воскресенье 1 ноября: текущая неделя началась в октябре
  checkWeeks(day(2026, 6, 1), '2026-05-25'); // понедельник 1 июня
  checkWeeks(day(2027, 1, 1), '2026-12-21'); // 1 января 2027: последняя завершённая неделя — в прошлом году
  checkWeeks(day(2026, 12, 31), '2026-12-21');
  checkWeeks(day(2028, 2, 29), '2028-02-21'); // високосный день внутри текущей недели
  assert.equal(completedWeeks(day(2027, 1, 1)).at(-1), '2025-12-29');
});

test('listWeeks отдаёт тот же календарь по местной дате', async t => {
  t.after(installGlobals({ fetch: async () => { throw new Error('Календарь не ходит в сеть'); } }));
  const weeks = await createHttpAdapter().listWeeks('run');
  assert.equal(weeks.length, 52);
  assert.ok(weeks.every(week => toUtcDate(week).getUTCDay() === 1));
  assert.deepEqual(weeks, await createHttpAdapter().listWeeks('bike'));
});

async function withFetch(t, respond) {
  const { fetch, calls } = createFetch(respond);
  t.after(installGlobals({ fetch }));
  return calls;
}

test('load запрашивает /api/v1/weeks с параметрами и отдаёт тело ответа 200', async t => {
  const body = weekFixture('run-growth').expected.body;
  const calls = await withFetch(t, () => jsonResponse(200, body));
  const loaded = await createHttpAdapter().load(QUERY);
  assert.deepEqual(loaded, body);
  assert.notEqual(loaded, body);
  assert.deepEqual(calls, [{ url: WEEKS_URL, options: { cache: 'no-store' } }]);
  await createHttpAdapter().load({ ...QUERY, source: 'a b', sport: 'bike', week: '2026-11-30' });
  assert.equal(calls[1].url, '/api/v1/weeks?source=a+b&sport=bike&week=2026-11-30');
});

test('ответ с ошибкой и конвертом контракта даёт SourceError со статусом и конвертом', async t => {
  const failures = errorFixtures().filter(fixture => fixture.request.path === '/api/v1/weeks' && fixture.meta.consumers.includes('RP-04'));
  assert.equal(failures.length, 4);
  // Ответ заглушки меняется между случаями: глобал ставится один раз, чтобы не накапливать восстановления.
  let current = failures[0].expected;
  const calls = await withFetch(t, () => jsonResponse(current.status, current.body));
  for (const { expected } of failures) {
    current = expected;
    await assert.rejects(createHttpAdapter().load(QUERY), error => {
      assert.ok(error instanceof SourceError);
      assert.equal(error.status, expected.status);
      assert.deepEqual(error.envelope, expected.body);
      assert.equal(error.code, expected.body.error.code);
      assert.equal(error.message, expected.body.error.message);
      return true;
    });
    assert.equal(calls[0].url, WEEKS_URL);
  }
});

test('не-JSON и сбой сети дают SourceError со статусом 0', async t => {
  const cases = [
    [() => textResponse(200, '<html>oops</html>'), 'разобрать'],
    [() => textResponse(502, '<html/>'), 'разобрать'],
    [() => jsonResponse(503, { detail: 'no envelope' }), 'HTTP 503'],
    [() => { throw new TypeError('Failed to fetch'); }, 'Нет соединения'],
  ];
  let respond = cases[0][0];
  const calls = await withFetch(t, url => respond(url));
  for (const [next, hint] of cases) {
    respond = next;
    await assert.rejects(createHttpAdapter().load(QUERY), error => {
      assert.ok(error instanceof SourceError);
      assert.equal(error.status, 0);
      assert.equal(error.envelope, null);
      assert.ok(error.message.includes(hint), error.message);
      return true;
    });
  }
});

test('loadActivity запрашивает карточку по ссылке занятия', async t => {
  const activity = weekFixture('run-growth').expected.body.weeks.current.activities[0];
  const calls = await withFetch(t, () => jsonResponse(200, activity));
  assert.deepEqual(await createHttpAdapter().loadActivity(activity.url), activity);
  assert.deepEqual(calls, [{ url: activity.url, options: { cache: 'no-store' } }]);

  const missing = errorFixtures().find(fixture => fixture.meta.id === 'error-404-activity-not-found');
  await withFetch(t, () => jsonResponse(404, missing.expected.body));
  await assert.rejects(createHttpAdapter().loadActivity(missing.request.path), error => {
    assert.equal(error.status, 404);
    assert.deepEqual(error.envelope, missing.expected.body);
    return true;
  });
});

test('задержка применяется до запроса: медленный первый запрос разрешается позже быстрого второго', async t => {
  const calls = await withFetch(t, () => jsonResponse(200, {}));
  const adapter = createHttpAdapter({ delay: parseDelaySpec('run:60,bike:5') });
  const order = [];
  const first = adapter.load(QUERY).then(() => order.push('run'));
  const second = adapter.load({ ...QUERY, sport: 'bike' }).then(() => order.push('bike'));

  // Через 20 мс быстрый запрос уже отправлен, а медленный ещё ждёт своей задержки.
  await new Promise(resolve => setTimeout(resolve, 20));
  assert.deepEqual(calls.map(call => call.url), [BIKE_URL]);

  await Promise.all([first, second]);
  assert.deepEqual(order, ['bike', 'run']);
  assert.deepEqual(calls.map(call => call.url), [BIKE_URL, WEEKS_URL]);
});
