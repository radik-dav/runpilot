// Оркестрация загрузки обзора (weeks/controller.ts): порядок запросов,
// защита от устаревших ответов и ошибок, повтор и выбор недели при смене спорта.
// Перенесены ключевые сценарии weeks/app.test.js без DOM и Svelte.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { SourceError } from '../../src/lib/domain/errors.ts';
import type { WeeksResponse } from '../../src/lib/domain/types.ts';
import { createController, type Loader, type ViewSnapshot } from '../../src/lib/components/weeks/controller.ts';
import { weekFixture } from '../domain/contract.ts';

const body = (name: string): WeeksResponse => weekFixture(name).expected.body;

function deferred<T>() {
	let resolve!: (value: T) => void;
	let reject!: (error: unknown) => void;
	const promise = new Promise<T>((res, rej) => {
		resolve = res;
		reject = rej;
	});
	return { promise, resolve, reject };
}

test('первый select разрешает неделю из календаря и отдаёт тело ответа', async () => {
	const calls: { source: string; sport: string; week: string }[] = [];
	const loader: Loader = {
		load: async query => {
			calls.push({ ...query });
			return body('run-growth');
		},
	};
	let snapshot: ViewSnapshot | null = null;
	const controller = createController('demo', { sport: 'run', week: null }, loader, snap => {
		snapshot = snap;
	});

	await controller.select({}, true);
	assert.equal(snapshot!.status, 'ready');
	assert.deepEqual(snapshot!.body, body('run-growth'));
	assert.equal(snapshot!.weeks.length, 52);
	// Неделя из календаря — самая новая завершённая.
	assert.equal(snapshot!.week, snapshot!.weeks[0]);
	assert.deepEqual(calls[0], { source: 'demo', sport: 'run', week: snapshot!.weeks[0] });
});

test('защита от устаревших ответов: поздний ответ бега не заменяет велосипед', async () => {
	const run = deferred<WeeksResponse>();
	const bike = deferred<WeeksResponse>();
	const loader: Loader = {
		load: async query => (query.sport === 'run' ? run.promise : bike.promise),
	};
	let snapshot: ViewSnapshot | null = null;
	const controller = createController('demo', { sport: 'run', week: '2026-12-07' }, loader, snap => {
		snapshot = snap;
	});

	const first = controller.select({}, true);
	const second = controller.select({ sport: 'bike' }, false);
	bike.resolve(body('bike-decline'));
	await second;
	assert.equal(snapshot!.body?.sport, 'bike');

	run.resolve(body('run-growth'));
	await first;
	assert.equal(snapshot!.body?.sport, 'bike');
	assert.equal(snapshot!.status, 'ready');
});

test('устаревшая ошибка не появляется поверх свежих данных', async () => {
	const run = deferred<WeeksResponse>();
	const bike = deferred<WeeksResponse>();
	const loader: Loader = {
		load: async query => (query.sport === 'run' ? run.promise : bike.promise),
	};
	let snapshot: ViewSnapshot | null = null;
	const controller = createController('demo', { sport: 'run', week: '2026-12-07' }, loader, snap => {
		snapshot = snap;
	});

	const first = controller.select({}, true);
	const second = controller.select({ sport: 'bike' }, false);
	bike.resolve(body('bike-decline'));
	await second;
	run.reject(new SourceError({ status: 503, hint: 'поздняя ошибка' }));
	await first;

	assert.equal(snapshot!.status, 'ready');
	assert.equal(snapshot!.error, null);
	assert.equal(snapshot!.body?.sport, 'bike');
});

test('повтор выполняет новый запрос с теми же параметрами', async () => {
	const calls: { source: string; sport: string; week: string }[] = [];
	let attempts = 0;
	const loader: Loader = {
		load: async query => {
			calls.push({ ...query });
			attempts += 1;
			if (attempts === 1) throw new SourceError({ status: 503, hint: 'Источник временно недоступен' });
			return body('run-growth');
		},
	};
	const controller = createController('garmin', { sport: 'run', week: '2020-01-06' }, loader, () => {});

	await controller.select({}, true);
	assert.equal(controller.snapshot().status, 'error');
	assert.equal(controller.snapshot().error?.status, 503);

	await controller.retry();
	assert.equal(controller.snapshot().status, 'ready');
	assert.deepEqual(controller.snapshot().body, body('run-growth'));
	assert.deepEqual(calls[0], calls[1]);
});

test('при смене спорта неделя вне календаря заменяется самой новой', async () => {
	const calls: { sport: string; week: string }[] = [];
	const loader: Loader = {
		load: async query => {
			calls.push({ sport: query.sport, week: query.week });
			return query.sport === 'bike' ? body('bike-decline') : body('run-growth');
		},
	};
	const controller = createController('demo', { sport: 'run', week: '2020-01-06' }, loader, () => {});

	await controller.select({}, true);
	// Неделя из адреса запрашивается как есть — источник сам отвечает на неё.
	assert.equal(calls[0].week, '2020-01-06');

	await controller.select({ sport: 'bike' }, false);
	assert.equal(calls[1].sport, 'bike');
	assert.equal(calls[1].week, controller.snapshot().weeks[0]);
	assert.notEqual(calls[1].week, '2020-01-06');
});
