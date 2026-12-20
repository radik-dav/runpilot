// Поведение SourceController: запуск чтения с опросом, повтор во время работы,
// конечные состояния, ошибки запуска, отключение и удаление. Подставной HttpClient
// и малый pollIntervalMs — без сети и таймеров по секунде.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { SourceError } from '../../src/lib/domain/errors.ts';
import type { SyncErrorCode } from '../../src/lib/domain/types.ts';
import { SourceController } from '../../src/lib/stores/source-controller.ts';
import { errorFixtures } from '../domain/contract.ts';
import {
	FakeHttp,
	sourceResource,
	sourceResponse,
	sourcesResponse,
	syncResource,
	syncResponse,
} from './helpers.ts';

const POLL = 2;
const INTERVAL = { from: '2026-01-05T06:00:00Z', until: '2026-12-19T10:00:00Z' };
const OLD_SUCCESS = '2026-12-19T10:00:07Z';

function sourceError(id: string): SourceError {
	const fixture = errorFixtures().find(item => item.meta.id === id);
	assert.ok(fixture, id);
	return SourceError.fromResponse(fixture.expected.status, fixture.expected.body);
}

async function until(condition: () => boolean, timeoutMs = 200): Promise<void> {
	const start = Date.now();
	while (!condition()) {
		if (Date.now() - start > timeoutMs) throw new Error('Условие не выполнено вовремя');
		await new Promise(resolve => setTimeout(resolve, 1));
	}
}

test('успешное чтение: опрос до complete, перечитывание источника и onSettled', async () => {
	const http = new FakeHttp();
	http.list.push(sourcesResponse([]));
	http.start.push(syncResponse(syncResource({ state: 'running' })));
	http.sync.push(syncResponse(syncResource({ state: 'running', received: 20, saved: 20, offset: 20 })));
	http.sync.push(syncResponse(syncResource({
		state: 'complete',
		finished_at: '2026-12-20T09:00:07Z',
		received: 45,
		saved: 45,
		offset: 45,
		coverage: INTERVAL,
	})));
	http.list.push(sourcesResponse([sourceResource({
		state: 'active',
		last_success_at: '2026-12-20T09:00:07Z',
		coverage: [INTERVAL],
		last_sync: syncResource({ state: 'complete', finished_at: '2026-12-20T09:00:07Z' }),
	})]));

	let settled = 0;
	const controller = new SourceController({ http, pollIntervalMs: POLL, onSettled: () => { settled += 1; } });
	await controller.refresh();
	assert.equal(controller.garmin, null);

	await controller.startSync();
	assert.equal(controller.running, false);
	assert.equal(controller.sync?.state, 'complete');
	assert.equal(controller.garmin?.state, 'active');
	assert.equal(controller.garmin?.last_sync?.state, 'complete');
	assert.equal(settled, 1);
});

test('повторный запуск во время работы не создаёт второй импорт и таймер', async () => {
	const http = new FakeHttp();
	http.list.push(sourcesResponse([]));
	http.start.push(syncResponse(syncResource({ state: 'running' })));
	http.sync.push(syncResponse(syncResource({ state: 'running', received: 20, saved: 20, offset: 20 })));
	http.sync.push(syncResponse(syncResource({ state: 'complete', finished_at: '2026-12-20T09:00:07Z', received: 45, saved: 45, offset: 45 })));
	http.list.push(sourcesResponse([sourceResource({ state: 'active', last_sync: syncResource({ state: 'complete' }) })]));

	const controller = new SourceController({ http, pollIntervalMs: POLL });
	await controller.refresh();

	const first = controller.startSync();
	const second = controller.startSync();
	await Promise.all([first, second]);

	assert.equal(http.calls.filter(call => call.startsWith('start:')).length, 1);
	assert.equal(http.calls.filter(call => call.startsWith('sync:')).length, 2);
});

test('неполное чтение: опрос останавливается в partial', async () => {
	const http = new FakeHttp();
	http.list.push(sourcesResponse([]));
	http.start.push(syncResponse(syncResource({ state: 'running' })));
	http.sync.push(syncResponse(syncResource({ state: 'running' })));
	http.sync.push(syncResponse(syncResource({
		state: 'partial',
		finished_at: '2026-12-20T09:00:09Z',
		received: 45,
		saved: 43,
		offset: 45,
		skipped_duplicate: 1,
		skipped_invalid: 1,
		diagnostics: [{ code: 'duplicate_record', page: 2, count: 1 }, { code: 'invalid_record', page: 2, count: 1 }],
	})));
	http.list.push(sourcesResponse([sourceResource({ state: 'active', last_sync: syncResource({ state: 'partial' }) })]));

	let settled = 0;
	const controller = new SourceController({ http, pollIntervalMs: POLL, onSettled: () => { settled += 1; } });
	await controller.refresh();
	await controller.startSync();

	assert.equal(controller.sync?.state, 'partial');
	assert.equal(settled, 1);
});

for (const code of ['rate_limited', 'auth_error', 'timeout'] as SyncErrorCode[]) {
	test(`сбой ${code}: прежний last_success_at сохраняется`, async () => {
		const http = new FakeHttp();
		http.list.push(sourcesResponse([sourceResource({
			state: 'active',
			last_success_at: OLD_SUCCESS,
			coverage: [INTERVAL],
			last_sync: syncResource({ state: 'complete', finished_at: OLD_SUCCESS }),
		})]));
		http.start.push(syncResponse(syncResource({ state: 'running' })));
		http.sync.push(syncResponse(syncResource({ state: 'running', received: 40, saved: 40, offset: 40 })));
		http.sync.push(syncResponse(syncResource({ state: 'failed', finished_at: '2026-12-20T09:00:31Z', error_code: code })));
		http.list.push(sourcesResponse([sourceResource({
			state: 'active',
			last_success_at: OLD_SUCCESS,
			coverage: [INTERVAL],
			last_sync: syncResource({ state: 'failed', error_code: code }),
		})]));

		let settled = 0;
		const controller = new SourceController({ http, pollIntervalMs: POLL, onSettled: () => { settled += 1; } });
		await controller.refresh();
		await controller.startSync();

		assert.equal(controller.sync?.state, 'failed');
		assert.equal(controller.sync?.error_code, code);
		assert.equal(controller.garmin?.last_success_at, OLD_SUCCESS);
		assert.equal(settled, 1);
	});
}

test('прерывание импорта: опрос останавливается в interrupted', async () => {
	const http = new FakeHttp();
	http.list.push(sourcesResponse([]));
	http.start.push(syncResponse(syncResource({ state: 'running' })));
	http.sync.push(syncResponse(syncResource({ state: 'running' })));
	http.sync.push(syncResponse(syncResource({ state: 'interrupted', finished_at: '2026-12-20T09:00:05Z', error_code: 'source_disconnected' })));
	http.list.push(sourcesResponse([sourceResource({ state: 'disconnected', last_sync: syncResource({ state: 'interrupted', error_code: 'source_disconnected' }) })]));

	const controller = new SourceController({ http, pollIntervalMs: POLL });
	await controller.refresh();
	await controller.startSync();

	assert.equal(controller.sync?.state, 'interrupted');
	assert.equal(controller.sync?.error_code, 'source_disconnected');
});

test('ненастроенный коннектор: сообщение без кнопки повтора и без опроса', async () => {
	const http = new FakeHttp();
	http.list.push(sourcesResponse([]));
	http.start.push(sourceError('source-error-503-source-unavailable'));

	const controller = new SourceController({ http, pollIntervalMs: POLL });
	await controller.refresh();
	await controller.startSync();

	assert.equal(controller.sync, null);
	assert.equal(controller.garmin, null);
	assert.equal(controller.actionError?.connectorNotConfigured, true);
	assert.equal(controller.actionError?.retryable, false);
	assert.equal(http.calls.filter(call => call.startsWith('sync:')).length, 0);
});

test('недоступное хранилище: предупреждение с повтором, демо не затронуто', async () => {
	const http = new FakeHttp();
	http.list.push(sourceError('source-error-503-storage-unavailable-sources'));

	const controller = new SourceController({ http, pollIntervalMs: POLL });
	await controller.refresh();

	assert.equal(controller.storageError?.storageUnavailable, true);
	assert.equal(controller.storageError?.retryable, true);
	assert.equal(controller.selected, 'demo');

	http.list.push(sourcesResponse([]));
	await controller.refresh();
	assert.equal(controller.storageError, null);
});

test('отключение: состояние disconnected и 409 при повторном запуске', async () => {
	const http = new FakeHttp();
	http.list.push(sourcesResponse([sourceResource({ state: 'active', last_sync: syncResource({ state: 'complete' }) })]));
	http.disconnect.push(sourceResponse(sourceResource({
		state: 'disconnected',
		last_success_at: OLD_SUCCESS,
		coverage: [INTERVAL],
		last_sync: syncResource({ state: 'interrupted', error_code: 'source_disconnected' }),
	})));
	http.start.push(sourceError('source-error-409-source-disconnected'));

	const controller = new SourceController({ http, pollIntervalMs: POLL });
	await controller.refresh();
	await controller.disconnect();

	assert.equal(controller.garmin?.state, 'disconnected');
	assert.equal(controller.sync?.state, 'interrupted');

	await controller.startSync();
	assert.equal(controller.actionError?.sourceDisconnected, true);
	assert.equal(controller.actionError?.retryable, false);
});

test('удаление с подтверждением: источник исчезает из списка и вызывается onSettled', async () => {
	const http = new FakeHttp();
	http.list.push(sourcesResponse([sourceResource({ state: 'active', last_sync: syncResource({ state: 'complete' }) })]));
	http.del.push(undefined);
	let settled = 0;

	const controller = new SourceController({ http, pollIntervalMs: POLL, onSettled: () => { settled += 1; } });
	await controller.refresh();
	await controller.deleteSource();

	assert.equal(controller.garmin, null);
	assert.deepEqual(controller.sources, []);
	assert.equal(controller.sync, null);
	assert.equal(controller.actionError, null);
	assert.equal(settled, 1);
});

test('удаление без подтверждения: 422 сохраняет источник', async () => {
	const http = new FakeHttp();
	http.list.push(sourcesResponse([sourceResource({ state: 'active', last_sync: syncResource({ state: 'complete' }) })]));
	http.del.push(sourceError('source-error-422-confirmation-required-mismatch'));

	const controller = new SourceController({ http, pollIntervalMs: POLL });
	await controller.refresh();
	await controller.deleteSource();

	assert.equal(controller.actionError?.confirmationRequired, true);
	assert.equal(controller.garmin?.id, 'garmin');
});

test('dispose останавливает опрос', async () => {
	const http = new FakeHttp();
	http.list.push(sourcesResponse([]));
	http.start.push(syncResponse(syncResource({ state: 'running' })));
	http.sync.push(syncResponse(syncResource({ state: 'running' })));

	const controller = new SourceController({ http, pollIntervalMs: POLL });
	await controller.refresh();
	const pending = controller.startSync();
	await until(() => http.calls.filter(call => call.startsWith('sync:')).length === 1);
	controller.dispose();
	await pending;
	await new Promise(resolve => setTimeout(resolve, 10));
	assert.equal(http.calls.filter(call => call.startsWith('sync:')).length, 1);
});

test('смена источника останавливает опрос', async () => {
	const http = new FakeHttp();
	http.list.push(sourcesResponse([]));
	http.start.push(syncResponse(syncResource({ state: 'running' })));
	http.sync.push(syncResponse(syncResource({ state: 'running' })));

	const controller = new SourceController({ http, pollIntervalMs: POLL });
	await controller.refresh();
	controller.select('garmin');
	const pending = controller.startSync();
	await until(() => http.calls.filter(call => call.startsWith('sync:')).length === 1);
	controller.select('demo');
	await pending;
	await new Promise(resolve => setTimeout(resolve, 10));

	assert.equal(controller.selected, 'demo');
	assert.equal(controller.sync, null);
	assert.equal(http.calls.filter(call => call.startsWith('sync:')).length, 1);
});

test('смена источника на demo во время POST /sync не запускает опрос', async () => {
	let resolveStart!: (value: ReturnType<typeof syncResponse>) => void;
	const http = new FakeHttp();
	http.startSync = () => new Promise(resolve => { resolveStart = resolve; });
	const controller = new SourceController({ http, pollIntervalMs: POLL });

	const starting = controller.startSync();
	controller.select('garmin');
	controller.select('demo');
	resolveStart(syncResponse(syncResource({ state: 'running' })));
	await starting;
	await new Promise(resolve => setTimeout(resolve, 10));

	assert.equal(controller.selected, 'demo');
	assert.equal(controller.sync, null);
	assert.deepEqual(http.calls, []);
});

test('удаление во время запроса списка не даёт устаревшему refresh вернуть источник', async () => {
	let resolveList!: (value: ReturnType<typeof sourcesResponse>) => void;
	const http = new FakeHttp();
	http.listSources = () => new Promise(resolve => { resolveList = resolve; });
	http.del.push(undefined);
	const controller = new SourceController({ http, pollIntervalMs: POLL });
	controller.select('garmin');

	const refreshing = controller.refresh();
	await controller.deleteSource();
	resolveList(sourcesResponse([sourceResource({ state: 'active' })]));
	await refreshing;

	assert.equal(controller.garmin, null);
	assert.deepEqual(controller.sources, []);
});
