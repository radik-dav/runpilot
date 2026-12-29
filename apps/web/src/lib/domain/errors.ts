// Контракт источника данных: ошибка источника и задержка для проверки гонки запросов.
import type { ErrorEnvelope } from './types.ts';

export interface SourceErrorOptions {
	status?: number;
	envelope?: ErrorEnvelope | null;
	hint?: string;
}

/**
 * Ошибка источника. status — HTTP-статус ответа (0, если ответ не получен или
 * не разобран), envelope — конверт контракта для 422, 404 и 503, hint — пояснение
 * адаптера, когда конверта нет.
 */
export class SourceError extends Error {
	status: number;
	envelope: ErrorEnvelope | null;
	code: string | null;
	details: Record<string, unknown> | null;
	hint: string;

	constructor({ status = 0, envelope = null, hint = '' }: SourceErrorOptions = {}) {
		const error = envelope?.error;
		super(error?.message ?? (hint || 'Источник данных недоступен'));
		this.name = 'SourceError';
		this.status = status;
		this.envelope = envelope;
		this.code = error?.code ?? null;
		this.details = error?.details ?? null;
		this.hint = hint;
	}

	/**
	 * Ошибка из ответа сервера. Конверт принимается только в форме контракта
	 * (docs/contracts/weeks.md, раздел 4); остальное — сбой доставки.
	 */
	static fromResponse(status: number, body: unknown): SourceError {
		const error = isRecord(body) ? body.error : undefined;
		const valid = isRecord(error)
			&& isText(error.code) && isText(error.message)
			&& isRecord(error.details)
			&& Object.entries(error.details).every(([name, value]) =>
				name === 'allowed' ? isList(value) : isScalar(value));
		if (valid) return new SourceError({ status, envelope: body as ErrorEnvelope });
		return new SourceError({ hint: `Сервер вернул HTTP ${status} с ошибкой не в форме контракта.` });
	}
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
	typeof value === 'object' && value !== null && !Array.isArray(value);
const isText = (value: unknown): value is string => typeof value === 'string' && value !== '';
const isScalar = (value: unknown): boolean => value === null || typeof value !== 'object';
const isList = (value: unknown): value is string[] =>
	Array.isArray(value) && value.every(item => typeof item === 'string');

/** Задержка перед отправкой запроса недельного обзора для проверки гонки запросов. */
export interface DelaySpec {
	default: number;
	rules: Map<string, number>;
}

/** "800" задерживает все запросы обзора, "run:4000,bike:200" задаёт задержки по видам спорта. */
export function parseDelaySpec(spec?: string | null): DelaySpec {
	const delay: DelaySpec = { default: 0, rules: new Map() };
	for (const token of (spec ?? '').split(',')) {
		const [key = '', value] = token.split(':');
		const ms = Number(value ?? key);
		if (!Number.isInteger(ms) || ms < 0) continue;
		if (value === undefined) delay.default = ms;
		else delay.rules.set(key, ms);
	}
	return delay;
}

/** Задержка запроса: правило недели, затем спорта, источника и общее. */
export function delayFor(delay: DelaySpec, query: { source: string; sport: string; week: string }): number {
	return delay.rules.get(query.week) ?? delay.rules.get(query.sport) ?? delay.rules.get(query.source) ?? delay.default;
}
