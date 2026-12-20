// Адаптер фикстур weeks/fixtures.js: ответы читаются из docs/contracts/fixtures через заглушку fetch.
import { existsSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { SourceError } from '../weeks/adapter.js';
import { createFixtureAdapter } from '../weeks/fixtures.js';
import { installGlobals, jsonResponse } from './page.js';
import { errorFixtures, weekFixture } from './contract.js';

// Заглушка fetch как статический сервер из корня репозитория: файл отдаётся с диска, иначе 404.
const fileFetch = url => {
  const path = fileURLToPath(url);
  if (!existsSync(path)) return Promise.resolve(jsonResponse(404, { detail: 'Not Found' }));
  return Promise.resolve({ ok: true, status: 200, json: async () => JSON.parse(readFileSync(path, 'utf8')) });
};

async function withFileFetch(t) {
  const { calls, fetch } = track(fileFetch);
  t.after(installGlobals({ fetch }));
  return { adapter: createFixtureAdapter(), calls };
}

function track(fetch) {
  const calls = [];
  return { calls, fetch: (url, options) => (calls.push(String(url)), fetch(url, options)) };
}

test('listWeeks: недели спорта из фикстур с потребителем RP-04, новый первым', async t => {
  const { adapter } = await withFileFetch(t);
  assert.deepEqual(await adapter.listWeeks('run'), ['2026-12-07', '2026-11-30', '2026-11-16', '2026-11-02', '2026-10-19', '2026-09-07']);
  // У велосипеда две фикстуры с потребителем RP-04: bike-decline и uncovered-day-with-activity.
  assert.deepEqual(await adapter.listWeeks('bike'), ['2026-12-07', '2026-10-05']);
  assert.equal((await adapter.listWeeks('bike'))[0], '2026-12-07');
  assert.equal((await adapter.listWeeks()).length, 7);
  assert.equal((await adapter.listWeeks()).includes('2026-03-02'), false);
  assert.equal((await adapter.listWeeks('run')).includes('2026-03-02'), false);
});

test('load отдаёт expected.body фикстуры известного запроса', async t => {
  const { adapter } = await withFileFetch(t);
  for (const name of ['run-growth', 'bike-decline', 'zero-base', 'two-sessions-one-day', 'uncovered-day-with-activity']) {
    const { request, expected } = weekFixture(name);
    assert.deepEqual(await adapter.load(request), expected.body, name);
  }
});

test('фикстуры 422, 404 и 503 дают SourceError со статусом и конвертом фикстуры', async t => {
  const { adapter } = await withFileFetch(t);
  const failures = errorFixtures().filter(fixture => fixture.request.path === '/api/v1/weeks' && fixture.meta.consumers.includes('RP-04'));
  assert.equal(failures.length, 4);
  for (const { request, expected } of failures) {
    await assert.rejects(adapter.load(request.query), error => {
      assert.ok(error instanceof SourceError);
      assert.equal(error.status, expected.status);
      assert.deepEqual(error.envelope, expected.body);
      assert.equal(error.code, expected.body.error.code);
      return true;
    });
  }
});

test('запрос без фикстуры даёт SourceError со статусом 0', async t => {
  const { adapter } = await withFileFetch(t);
  for (const query of [
    { source: 'demo', sport: 'run', week: '1999-01-04' },
    { source: 'demo', sport: 'bike', week: '2026-11-30' },
    { source: 'another', sport: 'run', week: '2026-12-07' },
    // Фикстура другого профиля (America/New_York) адаптеру не принадлежит.
    { source: 'demo', sport: 'run', week: '2026-03-02' },
  ]) {
    await assert.rejects(adapter.load(query), error => {
      assert.ok(error instanceof SourceError);
      assert.equal(error.status, 0);
      assert.equal(error.envelope, null);
      assert.ok(error.message.includes('нет фикстуры'), error.message);
      return true;
    });
  }
});

test('loadActivity отдаёт карточку занятия из фикстур', async t => {
  const { adapter } = await withFileFetch(t);
  const body = weekFixture('run-growth').expected.body;
  const card = body.weeks.current.activities[3];
  assert.deepEqual(await adapter.loadActivity(card.url), card);
  // Один и тот же id встречается в двух фикстурах: 2026-11-30 — текущая неделя нулевой базы.
  const shared = weekFixture('zero-base').expected.body.weeks.current.activities[0];
  assert.equal(shared.id, 'demo:previous:1');
  assert.deepEqual(await adapter.loadActivity(shared.url), shared);

  const missing = errorFixtures().find(fixture => fixture.meta.id === 'error-404-activity-not-found');
  await assert.rejects(adapter.loadActivity(missing.request.path), error => {
    assert.equal(error.status, 404);
    assert.deepEqual(error.envelope, missing.expected.body);
    return true;
  });
  await assert.rejects(adapter.loadActivity('/api/v1/activities/demo:tz:prev:1'), error => {
    assert.equal(error.status, 0);
    return true;
  });
});

test('каталог читается с диска один раз', async t => {
  const { adapter, calls } = await withFileFetch(t);
  await adapter.listWeeks('run');
  await adapter.load({ source: 'demo', sport: 'run', week: '2026-12-07' });
  await adapter.loadActivity('/api/v1/activities/demo:current:2');
  const manifest = JSON.parse(readFileSync(new URL('../../../docs/contracts/fixtures/manifest.json', import.meta.url), 'utf8'));
  assert.equal(calls.length, 1 + manifest.success_fixtures.length + manifest.error_fixtures.length);
  assert.ok(calls.every(url => url.endsWith('.json')));
});

test('недоступный манифест — сбой с подсказкой', async t => {
  const broken = track(() => Promise.resolve(jsonResponse(404, { detail: 'Not Found' })));
  t.after(installGlobals({ fetch: broken.fetch }));
  await assert.rejects(createFixtureAdapter().listWeeks('run'), error => {
    assert.ok(error instanceof SourceError);
    assert.equal(error.status, 0);
    assert.ok(error.message.includes('Не удалось открыть docs/contracts/fixtures/manifest.json'), error.message);
    return true;
  });
});
