// Оркестрация загрузки обзора (weeks/controller.ts): порядок запросов,
// защита от устаревших ответов и ошибок, повтор и выбор недели при смене спорта.
// Перенесены ключевые сценарии weeks/app.test.js без DOM и Svelte.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { addDays } from '../../src/lib/domain/format.ts';
import { SourceError } from '../../src/lib/domain/errors.ts';
import type { WeeksResponse } from '../../src/lib/domain/types.ts';
import { createController, type Loader, type ViewSnapshot } from '../../src/lib/components/weeks/controller.ts';
import { weekFixture } from '../domain/contract.ts';

const body = (name: string): WeeksResponse => weekFixture(name).expected.body;
const calendar = async (source: string) => ({ source, timezone: 'Europe/Moscow', as_of: '2026-12-27T00:00:00Z', weeks: Array.from({ length: 52 }, (_, i) => addDays('2026-12-14', -7 * i)!) });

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
		calendar,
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
		calendar,
		load: async query => (query.sport === 'run' ? run.promise : bike.promise),
	};
	let snapshot: ViewSnapshot | null = null;
	const controller = createController('demo', { sport: 'run', week: '2026-12-07' }, loader, snap => {
		snapshot = snap;
	});

	const first = controller.select({}, true);
	await Promise.resolve();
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
		calendar,
		load: async query => (query.sport === 'run' ? run.promise : bike.promise),
	};
	let snapshot: ViewSnapshot | null = null;
	const controller = createController('demo', { sport: 'run', week: '2026-12-07' }, loader, snap => {
		snapshot = snap;
	});

	const first = controller.select({}, true);
	await Promise.resolve();
	const second = controller.select({ sport: 'bike' }, false);
	bike.resolve(body('bike-decline'));
	await second;
	run.reject(new SourceError({ status: 503, hint: 'поздняя ошибка' }));
	await first;

	assert.equal(snapshot!.status, 'ready');
	assert.equal(snapshot!.error, null);
	assert.equal(snapshot!.body?.sport, 'bike');
});

test('календарь профиля определяет первый запрос, а не зона браузера', async () => {
	const calls: string[] = [];
	const loader: Loader = {
		calendar: async source => ({ ...(await calendar(source)), timezone: 'America/New_York', weeks: Array.from({ length: 52 }, (_, i) => addDays('2026-12-07', -7 * i)!) }),
		load: async query => { calls.push(query.week); return body('run-growth'); },
	};
	const controller = createController('garmin', { sport: 'run', week: null }, loader, () => {});
	await controller.select({}, true);
	assert.deepEqual(calls, ['2026-12-07']);
});

test('сбой календаря не подставляет локальную неделю, повтор восстанавливает работу', async () => {
	let attempts = 0;
	let loads = 0;
	const loader: Loader = {
		calendar: async source => { if (++attempts === 1) throw new SourceError({ status: 503, hint: 'Нет календаря' }); return calendar(source); },
		load: async () => { loads++; return body('run-growth'); },
	};
	const controller = createController('demo', { sport: 'run', week: null }, loader, () => {});
	await controller.select({}, true);
	assert.equal(controller.snapshot().status, 'error');
	assert.equal(controller.snapshot().week, null);
	assert.equal(loads, 0);
	await controller.retry();
	assert.equal(controller.snapshot().week, '2026-12-14');
	assert.equal(loads, 1);
});

test('некорректный календарь не запускает обзор', async () => {
	let loads = 0;
	const loader: Loader = {
		calendar: async source => ({ ...(await calendar(source)), weeks: Array(52).fill('2026-12-14') }),
		load: async () => { loads++; return body('run-growth'); },
	};
	const controller = createController('demo', { sport: 'run', week: null }, loader, () => {});
	await controller.select({}, true);
	assert.equal(controller.snapshot().status, 'error');
	assert.equal(loads, 0);
});

test('поздний календарь не заменяет новый выбор спорта', async () => {
	const oldCalendar = deferred<Awaited<ReturnType<typeof calendar>>>();
	let count = 0;
	const calls: string[] = [];
	const loader: Loader = {
		calendar: async source => ++count === 1 ? oldCalendar.promise : calendar(source),
		load: async query => { calls.push(query.sport); return body('bike-decline'); },
	};
	const controller = createController('demo', { sport: 'run', week: null }, loader, () => {});
	const first = controller.select({}, true);
	const second = controller.select({ sport: 'bike' }, false);
	await second;
	oldCalendar.resolve(await calendar('demo'));
	await first;
	assert.deepEqual(calls, ['bike']);
	assert.equal(controller.snapshot().sport, 'bike');
});

test('повтор выполняет новый запрос с теми же параметрами', async () => {
	const calls: { source: string; sport: string; week: string }[] = [];
	let attempts = 0;
	const loader: Loader = {
		calendar,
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
		calendar,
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

test('демо открывает пример за пределами календаря и сохраняет явную неделю', async () => {
	const loader: Loader = {
		calendar: async source => ({
			...(await calendar(source)),
			weeks: Array.from({ length: 52 }, (_, i) => addDays('2028-01-03', -7 * i)!),
			demo_week: '2026-12-07',
		}),
		load: async () => body('run-growth'),
	};
	const controller = createController('demo', { sport: 'run', week: null }, loader, () => {});
	await controller.select({}, true);
	assert.equal(controller.snapshot().week, '2026-12-07');
	assert.ok(controller.snapshot().weeks.includes('2026-12-07'));
	await controller.select({ week: '2028-01-03' }, true);
	assert.equal(controller.snapshot().week, '2028-01-03');
});
