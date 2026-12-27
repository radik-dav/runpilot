// Чистая логика отображения состояний и ошибок источника M2 (docs/contracts/sources.md).
// Без рун и без обращений к сети: файл читается напрямую тестами node --test.

import type { DiagnosticCode, SyncErrorCode, SyncState } from '../domain/types.ts';
import { SourceError } from '../domain/errors.ts';

/** Выбираемый источник: демо встроено в приложение, garmin — единственный ключ M2. */
export type SourceChoice = 'demo' | 'garmin';

/** Ключ реального источника M2 (в пути маршрутов и в теле удаления). */
export const GARMIN_KEY = 'garmin';

/** Конечные состояния импорта: после них опрос прекращается. */
export function isTerminalSyncState(state: SyncState): boolean {
	return state !== 'running';
}

const SYNC_STATE_TITLE: Record<SyncState, string> = {
	running: 'Идёт чтение…',
	complete: 'Импорт завершён',
	partial: 'Импорт завершён с замечаниями',
	failed: 'Чтение не удалось',
	interrupted: 'Чтение прервано',
};

/** Заголовок итога импорта для панели состояния. */
export function syncStateTitle(state: SyncState): string {
	return SYNC_STATE_TITLE[state];
}

const SYNC_FAILURE_TEXT: Record<SyncErrorCode, string> = {
	auth_error: 'Не удалось авторизоваться в Garmin',
	rate_limited: 'Garmin ограничил частоту запросов — повторите позже',
	invalid_limit: 'Достигнут лимит запросов Garmin',
	tool_error: 'Сбой инструмента Garmin',
	timeout: 'Garmin не ответил вовремя',
	protocol_error: 'Ошибка протокола Garmin',
	source_error: 'Сбой источника Garmin',
	source_disconnected: 'Источник отключён во время чтения',
	process_restarted: 'Приложение было перезапущено во время чтения',
};

/** Понятная причина сбоя или прерывания по коду, без исходного текста провайдера. */
export function syncFailureText(errorCode: SyncErrorCode | null): string {
	return errorCode === null ? '' : SYNC_FAILURE_TEXT[errorCode];
}

const DIAGNOSTIC_TEXT: Record<DiagnosticCode, string> = {
	page_limit_reached: 'достигнут лимит страниц; часть истории может быть не загружена',
	page_repeated: 'страница повторилась',
	page_overlap: 'страницы пересеклись',
	duplicate_record: 'повтор записи',
	invalid_record: 'запись пропущена из-за времени или идентификатора',
	local_time_assumed: 'время занятий определено по часовому поясу профиля',
	invalid_metric: 'недопустимая дистанция или длительность',
};

/** Текст диагностики неполного импорта. */
export function diagnosticText(code: DiagnosticCode): string {
	return DIAGNOSTIC_TEXT[code];
}

/** Одна причина может повторяться на нескольких страницах импорта. */
export function diagnosticReasons(codes: DiagnosticCode[]): string {
	return [...new Set(codes.map(diagnosticText))].join('; ');
}

/** Ошибка действия пользователя, разложенная для интерфейса. */
export interface OperationError {
	status: number;
	code: string | null;
	message: string;
	reason: string | null;
	/** Показывать кнопку повтора. */
	retryable: boolean;
	connectorNotConfigured: boolean;
	confirmationRequired: boolean;
	sourceDisconnected: boolean;
	storageUnavailable: boolean;
}

/**
 * Классификация ошибки операции (запуск, отключение, удаление, список источников).
 * Повтор бессмысленен при ненастроенном коннекторе, отключённом источнике и
 * неподтверждённом удалении; хранилище и сетевые сбои можно повторить.
 */
export function mapOperationError(error: SourceError): OperationError {
	const code = error.code;
	const reason = typeof error.details?.reason === 'string' ? error.details.reason : null;
	const connectorNotConfigured = code === 'source_unavailable' && reason === 'connector_not_configured';
	const storageUnavailable = code === 'storage_unavailable';
	const sourceDisconnected = code === 'source_disconnected';
	const confirmationRequired = code === 'confirmation_required';
	return {
		status: error.status,
		code,
		message: error.message || 'Не удалось выполнить действие. Повторите попытку.',
		reason,
		retryable: !connectorNotConfigured && !sourceDisconnected && !confirmationRequired,
		connectorNotConfigured,
		confirmationRequired,
		sourceDisconnected,
		storageUnavailable,
	};
}
