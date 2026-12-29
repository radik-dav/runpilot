// Отображение состояний и ошибок источника в source-model.ts проверяется на фикстурах
// docs/contracts/fixtures/sources/ и source-errors/.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { SourceError } from '../../src/lib/domain/errors.ts';
import type { SyncState } from '../../src/lib/domain/types.ts';
import {
	diagnosticText,
	diagnosticReasons,
	isTerminalSyncState,
	mapOperationError,
	syncFailureText,
	syncStateTitle,
} from '../../src/lib/stores/source-model.ts';
import { errorFixtures, sourceFixture } from '../domain/contract.ts';

test('конечные состояния импорта: всё, кроме running', () => {
	assert.equal(isTerminalSyncState('running'), false);
	for (const state of ['complete', 'partial', 'failed', 'interrupted'] as SyncState[]) {
		assert.equal(isTerminalSyncState(state), true, state);
	}
});

test('заголовки итога импорта', () => {
	assert.equal(syncStateTitle('running'), 'Идёт чтение…');
	assert.equal(syncStateTitle('complete'), 'Импорт завершён');
	assert.equal(syncStateTitle('partial'), 'Импорт завершён с замечаниями');
	assert.equal(syncStateTitle('failed'), 'Чтение не удалось');
	assert.equal(syncStateTitle('interrupted'), 'Чтение прервано');
});

test('категории сбоя и прерывания показываются без текста провайдера', () => {
	assert.equal(syncFailureText('auth_error'), 'Не удалось авторизоваться в Garmin');
	assert.equal(syncFailureText('rate_limited'), 'Garmin ограничил частоту запросов — повторите позже');
	assert.equal(syncFailureText('invalid_limit'), 'Достигнут лимит запросов Garmin');
	assert.equal(syncFailureText('tool_error'), 'Сбой инструмента Garmin');
	assert.equal(syncFailureText('timeout'), 'Garmin не ответил вовремя');
	assert.equal(syncFailureText('protocol_error'), 'Ошибка протокола Garmin');
	assert.equal(syncFailureText('source_error'), 'Сбой источника Garmin');
	assert.equal(syncFailureText('source_disconnected'), 'Источник отключён во время чтения');
	assert.equal(syncFailureText('process_restarted'), 'Приложение было перезапущено во время чтения');
	assert.equal(syncFailureText(null), '');
});

test('диагностики неполного импорта', () => {
	assert.equal(diagnosticText('page_limit_reached'), 'достигнут лимит страниц; часть истории может быть не загружена');
	assert.equal(diagnosticText('page_repeated'), 'страница повторилась');
	assert.equal(diagnosticText('page_overlap'), 'страницы пересеклись');
	assert.equal(diagnosticText('duplicate_record'), 'повтор записи');
	assert.equal(diagnosticText('invalid_record'), 'запись пропущена из-за времени или идентификатора');
	assert.equal(diagnosticText('local_time_assumed'), 'время занятий определено по часовому поясу профиля');
	assert.equal(diagnosticText('invalid_metric'), 'недопустимая дистанция или длительность');
});

test('одинаковые причины с разных страниц показываются один раз', () => {
	assert.equal(
		diagnosticReasons(['local_time_assumed', 'local_time_assumed', 'page_limit_reached']),
		'время занятий определено по часовому поясу профиля; достигнут лимит страниц; часть истории может быть не загружена',
	);
});

test('итог импорта из фикстур источников: complete и failed', () => {
	const active = sourceFixture<{ source: { last_sync: { state: SyncState; error_code: string | null } } }>('source-active');
	const complete = active.expected.body.source.last_sync;
	assert.equal(complete.state, 'complete');
	assert.equal(syncStateTitle(complete.state), 'Импорт завершён');
	assert.equal(syncFailureText(complete.error_code as never), '');

	const noHistory = sourceFixture<{ source: { last_sync: { state: SyncState; error_code: string | null } } }>('source-active-no-history');
	const failed = noHistory.expected.body.source.last_sync;
	assert.equal(failed.state, 'failed');
	assert.equal(syncFailureText(failed.error_code as never), 'Не удалось авторизоваться в Garmin');
});

function fromFixture(id: string): SourceError {
	const fixture = errorFixtures().find(item => item.meta.id === id);
	assert.ok(fixture, id);
	return SourceError.fromResponse(fixture.expected.status, fixture.expected.body);
}

test('ошибка ненастроенного коннектора: без кнопки повтора', () => {
	const mapped = mapOperationError(fromFixture('source-error-503-source-unavailable'));
	assert.equal(mapped.code, 'source_unavailable');
	assert.equal(mapped.reason, 'connector_not_configured');
	assert.equal(mapped.connectorNotConfigured, true);
	assert.equal(mapped.retryable, false);
	assert.ok(mapped.message.includes('коннектора'), mapped.message);
});

test('ошибка хранилища: повтор разрешён, демо не затронуто', () => {
	const mapped = mapOperationError(fromFixture('source-error-503-storage-unavailable-sources'));
	assert.equal(mapped.code, 'storage_unavailable');
	assert.equal(mapped.storageUnavailable, true);
	assert.equal(mapped.retryable, true);
});

test('запуск чтения по отключённому источнику: 409 source_disconnected', () => {
	const mapped = mapOperationError(fromFixture('source-error-409-source-disconnected'));
	assert.equal(mapped.code, 'source_disconnected');
	assert.equal(mapped.sourceDisconnected, true);
	assert.equal(mapped.retryable, false);
});

test('удаление без подтверждения: 422 confirmation_required', () => {
	for (const id of ['source-error-422-confirmation-required-missing', 'source-error-422-confirmation-required-mismatch']) {
		const mapped = mapOperationError(fromFixture(id));
		assert.equal(mapped.code, 'confirmation_required', id);
		assert.equal(mapped.confirmationRequired, true, id);
		assert.equal(mapped.retryable, false, id);
	}
	const mismatch = mapOperationError(fromFixture('source-error-422-confirmation-required-mismatch'));
	assert.equal(mismatch.reason, 'mismatch');
});

test('сетевой сбой без конверта: повтор разрешён', () => {
	const mapped = mapOperationError(new SourceError({ hint: 'Нет соединения с сервером. Проверьте, что он запущен, и повторите попытку.' }));
	assert.equal(mapped.status, 0);
	assert.equal(mapped.code, null);
	assert.equal(mapped.retryable, true);
	assert.ok(mapped.message.includes('Нет соединения'), mapped.message);
});
