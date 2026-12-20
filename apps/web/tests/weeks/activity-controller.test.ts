// Гонки диалога карточки занятия: опоздавшие ответ и ошибка не заменяют свежие данные.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { SourceError } from '../../src/lib/domain/errors.ts';
import type { ActivityCard } from '../../src/lib/domain/types.ts';
import { createActivityController, type ActivityDialogSnapshot } from '../../src/lib/components/weeks/activity-controller.ts';

const CARD: ActivityCard = {
	id: '00000000-0000-4000-8000-000000000001',
	source: 'demo',
	sport: 'run',
	started_at: '2026-12-13T07:00:00+03:00',
	started_at_utc: '2026-12-13T04:00:00Z',
	distance_m: 14000,
	duration_s: 5040,
	url: '/api/v1/activities/00000000-0000-4000-8000-000000000001',
};

function deferred<T>() {
	let resolve!: (value: T) => void;
	let reject!: (reason: unknown) => void;
	const promise = new Promise<T>((res, rej) => {
		resolve = res;
		reject = rej;
	});
	return { promise, resolve, reject };
}

function collect() {
	const states: ActivityDialogSnapshot[] = [];
	return { states, push: (snap: ActivityDialogSnapshot) => states.push(snap) };
}

test('опоздавший ответ карточки не заменяет более свежий', async () => {
	const slow = deferred<ActivityCard>();
	const fast = deferred<ActivityCard>();
	const { states, push } = collect();
	const controller = createActivityController(url => (url === '/slow' ? slow.promise : fast.promise), push);

	const first = controller.open('/slow');
	const second = controller.open('/fast');
	fast.resolve({ ...CARD, id: 'fast' });
	await second;
	slow.resolve(CARD);
	await first;

	assert.equal(controller.snapshot().activity?.id, 'fast');
	assert.equal(states.at(-1)?.loading, false);
});

test('опоздавшая ошибка карточки не заменяет свежие данные', async () => {
	const slow = deferred<ActivityCard>();
	const fast = deferred<ActivityCard>();
	const { push } = collect();
	const controller = createActivityController(url => (url === '/slow' ? slow.promise : fast.promise), push);

	const first = controller.open('/slow');
	const second = controller.open('/fast');
	fast.resolve(CARD);
	await second;
	slow.reject(new SourceError({ status: 404, envelope: { error: { code: 'activity_not_found', message: 'Нет', details: {} } } }));
	await first;

	assert.equal(controller.snapshot().error, null);
	assert.equal(controller.snapshot().activity?.id, CARD.id);
});

test('закрытие диалога до ответа сбрасывает состояние и игнорирует ответ', async () => {
	const pending = deferred<ActivityCard>();
	const { push } = collect();
	const controller = createActivityController(() => pending.promise, push);

	const opening = controller.open('/slow');
	controller.close();
	pending.resolve(CARD);
	await opening;

	assert.deepEqual(controller.snapshot(), { open: false, loading: false, activity: null, error: null });
});
