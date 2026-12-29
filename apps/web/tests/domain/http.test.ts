// HTTP-клиент: адреса, конверты ошибок, задержка, управление источниками и запуски объяснений.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { SourceError, parseDelaySpec } from '../../src/lib/domain/errors.ts';
import { createHttpClient } from '../../src/lib/domain/http.ts';
import { toUtcDate } from '../../src/lib/domain/format.ts';
import type { FeedbackResponse, RunResponse, SourceResponse, SourcesResponse, SyncResponse } from '../../src/lib/domain/types.ts';
import { createFetch, installGlobals, jsonResponse, textResponse } from './page.ts';
import { errorFixtures, sourceFixture, weekFixture } from './contract.ts';

const QUERY = { source: 'demo', sport: 'run', week: '2026-12-07' };
const WEEKS_URL = '/api/v1/weeks?source=demo&sport=run&week=2026-12-07';
const BIKE_URL = '/api/v1/weeks?source=demo&sport=bike&week=2026-12-07';

async function withFetch(t: { after: (fn: () => void) => void }, respond: (url: string, options?: RequestInit) => unknown) {
	const { fetch, calls } = createFetch(respond);
	t.after(installGlobals({ fetch }));
	return calls;
}

test('календарь запрашивается для выбранного источника', async t => {
	const body = { source: 'garmin', timezone: 'Europe/Moscow', as_of: '2026-12-27T00:00:00Z', weeks: ['2026-12-14'] };
	const calls = await withFetch(t, () => jsonResponse(200, body));
	assert.deepEqual(await createHttpClient().loadCalendar('garmin'), body);
	assert.deepEqual(calls, [{ url: '/api/v1/calendar?source=garmin', options: { cache: 'no-store' } }]);
});

test('loadWeeks запрашивает /api/v1/weeks с параметрами и отдаёт тело ответа 200', async t => {
	const body = weekFixture('run-growth').expected.body;
	const calls = await withFetch(t, () => jsonResponse(200, body));
	const loaded = await createHttpClient().loadWeeks(QUERY);
	assert.deepEqual(loaded, body);
	assert.notEqual(loaded, body);
	assert.deepEqual(calls, [{ url: WEEKS_URL, options: { cache: 'no-store' } }]);
	await createHttpClient().loadWeeks({ ...QUERY, source: 'a b', sport: 'bike', week: '2026-11-30' });
	assert.equal(calls[1].url, '/api/v1/weeks?source=a+b&sport=bike&week=2026-11-30');
});

test('ответ с ошибкой и конвертом контракта даёт SourceError со статусом и конвертом', async t => {
	const failures = errorFixtures().filter(fixture =>
		fixture.request.path === '/api/v1/weeks' && fixture.meta.consumers.includes('RP-04'));
	assert.equal(failures.length, 4);
	let current = failures[0].expected;
	const calls = await withFetch(t, () => jsonResponse(current.status, current.body));
	for (const { expected } of failures) {
		current = expected;
		await assert.rejects(createHttpClient().loadWeeks(QUERY), error => {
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
	const cases: [() => unknown, string][] = [
		[() => textResponse(200, '<html>oops</html>'), 'разобрать'],
		[() => textResponse(502, '<html/>'), 'разобрать'],
		[() => jsonResponse(503, { detail: 'no envelope' }), 'HTTP 503'],
		[() => { throw new TypeError('Failed to fetch'); }, 'Нет соединения'],
	];
	let respond = cases[0][0];
	await withFetch(t, url => respond(url));
	for (const [next, hint] of cases) {
		respond = next;
		await assert.rejects(createHttpClient().loadWeeks(QUERY), error => {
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
	assert.deepEqual(await createHttpClient().loadActivity(activity.url), activity);
	assert.deepEqual(calls, [{ url: activity.url, options: { cache: 'no-store' } }]);

	const missing = errorFixtures().find(fixture => fixture.meta.id === 'error-404-activity-not-found');
	assert.ok(missing);
	await withFetch(t, () => jsonResponse(404, missing.expected.body));
	await assert.rejects(createHttpClient().loadActivity(missing.request.path ?? ''), error => {
		assert.equal(error.status, 404);
		assert.deepEqual(error.envelope, missing.expected.body);
		return true;
	});
});

test('задержка применяется до запроса: медленный первый запрос разрешается позже быстрого второго', async t => {
	const calls = await withFetch(t, () => jsonResponse(200, {}));
	const client = createHttpClient({ delay: parseDelaySpec('run:60,bike:5') });
	const order: string[] = [];
	const first = client.loadWeeks(QUERY).then(() => order.push('run'));
	const second = client.loadWeeks({ ...QUERY, sport: 'bike' }).then(() => order.push('bike'));

	// Через 20 мс быстрый запрос уже отправлен, а медленный ещё ждёт своей задержки.
	await new Promise(resolve => setTimeout(resolve, 20));
	assert.deepEqual(calls.map(call => call.url), [BIKE_URL]);

	await Promise.all([first, second]);
	assert.deepEqual(order, ['bike', 'run']);
	assert.deepEqual(calls.map(call => call.url), [BIKE_URL, WEEKS_URL]);
});

// --- Управление источником ---

test('listSources запрашивает /api/v1/sources и отдаёт тело 200', async t => {
	const body = sourceFixture<SourcesResponse>('sources-active').expected.body;
	const calls = await withFetch(t, () => jsonResponse(200, body));
	assert.deepEqual(await createHttpClient().listSources(), body);
	assert.deepEqual(calls, [{ url: '/api/v1/sources', options: { cache: 'no-store' } }]);
});

test('getSource запрашивает /api/v1/sources/{id}', async t => {
	const body = sourceFixture<SourceResponse>('source-active').expected.body;
	const calls = await withFetch(t, () => jsonResponse(200, body));
	assert.deepEqual(await createHttpClient().getSource('garmin'), body);
	assert.deepEqual(calls, [{ url: '/api/v1/sources/garmin', options: { cache: 'no-store' } }]);
});

test('startSync отправляет POST /api/v1/sources/{id}/sync', async t => {
	const fixture = sourceFixture<SyncResponse>('sync-start');
	const calls = await withFetch(t, () => jsonResponse(fixture.expected.status, fixture.expected.body));
	assert.deepEqual(await createHttpClient().startSync('garmin'), fixture.expected.body);
	assert.deepEqual(calls, [{ url: '/api/v1/sources/garmin/sync', options: { cache: 'no-store', method: 'POST' } }]);
});

test('getSync запрашивает /api/v1/syncs/{id}', async t => {
	const fixture = sourceFixture<SyncResponse>('sync-complete');
	const calls = await withFetch(t, () => jsonResponse(200, fixture.expected.body));
	const id = fixture.expected.body.sync.id;
	assert.deepEqual(await createHttpClient().getSync(id), fixture.expected.body);
	assert.deepEqual(calls, [{ url: `/api/v1/syncs/${id}`, options: { cache: 'no-store' } }]);
});

test('disconnectSource отправляет POST /api/v1/sources/{id}/disconnect', async t => {
	const body = sourceFixture<SourceResponse>('source-disconnect').expected.body;
	const calls = await withFetch(t, () => jsonResponse(200, body));
	assert.deepEqual(await createHttpClient().disconnectSource('garmin'), body);
	assert.deepEqual(calls, [{ url: '/api/v1/sources/garmin/disconnect', options: { cache: 'no-store', method: 'POST' } }]);
});

test('deleteSource отправляет DELETE с подтверждением и принимает 204 без тела', async t => {
	const calls = await withFetch(t, () => jsonResponse(204, null));
	assert.equal(await createHttpClient().deleteSource('garmin'), undefined);
	assert.deepEqual(calls, [{
		url: '/api/v1/sources/garmin',
		options: {
			cache: 'no-store',
			method: 'DELETE',
			headers: { 'Content-Type': 'application/json' },
			body: '{"source":"garmin"}',
		},
	}]);
});

test('ошибка запуска чтения в форме контракта даёт SourceError', async t => {
	const fixture = errorFixtures().find(item => item.meta.id === 'source-error-503-source-unavailable');
	assert.ok(fixture);
	await withFetch(t, () => jsonResponse(503, fixture.expected.body));
	await assert.rejects(createHttpClient().startSync('garmin'), error => {
		assert.ok(error instanceof SourceError);
		assert.equal(error.status, 503);
		assert.equal(error.code, 'source_unavailable');
		assert.deepEqual(error.envelope, fixture.expected.body);
		return true;
	});
});

// --- Запуски объяснений ---

function runFixture(): RunResponse {
	return {
		schema_version: '1.0',
		run: {
			id: '00000000-0000-4000-8000-000000000010',
			source: 'demo',
			sport: 'run',
			week: '2026-12-07',
			state: 'completed',
			outcome: 'answer',
			question: null,
			answer_source: 'template',
			template: 'increase',
			template_version: 'weekly-overview@1',
			model_version: null,
			text: 'За неделю вы пробежали 36 км против 31 км неделей ранее.',
			facts: { current_m: 36000, previous_m: 31000, change_m: 5000 },
			evidence: { sunday_delta_m: ['demo:previous:7', 'demo:current:7'] },
			error: null,
			clarification: null,
			access: {},
			checks: {},
			metrics: { model_requests: 0 },
			feedback: null,
			created_at: '2026-12-20T09:00:00Z',
			started_at: '2026-12-20T09:00:00Z',
			finished_at: '2026-12-20T09:00:01Z',
		},
	};
}

test('createRun отправляет POST /api/v1/runs и возвращает ресурс запуска', async t => {
	const body = runFixture();
	const calls = await withFetch(t, () => jsonResponse(202, body));
	const created = await createHttpClient().createRun({ source: 'demo', sport: 'run', week: '2026-12-07' });
	assert.deepEqual(created, body);
	assert.deepEqual(calls, [{
		url: '/api/v1/runs',
		options: {
			cache: 'no-store',
			method: 'POST',
			headers: { 'Content-Type': 'application/json' },
			body: '{"source":"demo","sport":"run","week":"2026-12-07"}',
		},
	}]);
});

test('getRun запрашивает /api/v1/runs/{id}', async t => {
	const body = runFixture();
	const id = body.run.id;
	const calls = await withFetch(t, () => jsonResponse(200, body));
	assert.deepEqual(await createHttpClient().getRun(id), body);
	assert.deepEqual(calls, [{ url: `/api/v1/runs/${id}`, options: { cache: 'no-store' } }]);
});

test('sendFeedback отправляет POST /api/v1/runs/{id}/feedback', async t => {
	const body: FeedbackResponse = {
		schema_version: '1.0',
		feedback: {
			run_id: 'run-1',
			helpful: false,
			reason: 'wrong_number',
			updated_at: '2026-12-20T09:00:00Z',
		},
	};
	const calls = await withFetch(t, () => jsonResponse(200, body));
	assert.deepEqual(await createHttpClient().sendFeedback('run-1', { helpful: false, reason: 'wrong_number' }), body);
	assert.deepEqual(calls, [{
		url: '/api/v1/runs/run-1/feedback',
		options: {
			cache: 'no-store',
			method: 'POST',
			headers: { 'Content-Type': 'application/json' },
			body: '{"helpful":false,"reason":"wrong_number"}',
		},
	}]);
});
