// Подставной HttpClient для тестов SourceController: каждая очередь — запрограммированные
// ответы в порядке вызова; ошибка выбрасывается из очереди как есть. Пустая очередь
// означает лишний вызов и приводит к ошибке теста.

import { SourceError } from '../../src/lib/domain/errors.ts';
import type { HttpClient, WeeksQuery } from '../../src/lib/domain/http.ts';
import type {
	ActivityCard,
	SourceResource,
	SourceResponse,
	SourcesResponse,
	SyncResource,
	SyncResponse,
	WeeksResponse,
} from '../../src/lib/domain/types.ts';

type Outcome<T> = T | SourceError | Error;

export class FakeHttp implements HttpClient {
	async loadCalendar(): Promise<never> {
		throw new Error('Неожиданный вызов loadCalendar');
	}
	list: Outcome<SourcesResponse>[] = [];
	source: Outcome<SourceResponse>[] = [];
	start: Outcome<SyncResponse>[] = [];
	sync: Outcome<SyncResponse>[] = [];
	disconnect: Outcome<SourceResponse>[] = [];
	del: Outcome<void>[] = [];
	weeks: Outcome<WeeksResponse>[] = [];
	activity: Outcome<ActivityCard>[] = [];

	calls: string[] = [];

	async loadWeeks(query: WeeksQuery): Promise<WeeksResponse> {
		this.calls.push(`weeks:${query.source}:${query.sport}:${query.week}`);
		return this.shift(this.weeks, 'loadWeeks');
	}

	async loadActivity(url: string): Promise<ActivityCard> {
		this.calls.push(`activity:${url}`);
		return this.shift(this.activity, 'loadActivity');
	}

	async listSources(): Promise<SourcesResponse> {
		this.calls.push('list');
		return this.shift(this.list, 'listSources');
	}

	async getSource(id: string): Promise<SourceResponse> {
		this.calls.push(`source:${id}`);
		return this.shift(this.source, 'getSource');
	}

	async startSync(id: string): Promise<SyncResponse> {
		this.calls.push(`start:${id}`);
		return this.shift(this.start, 'startSync');
	}

	async getSync(id: string): Promise<SyncResponse> {
		this.calls.push(`sync:${id}`);
		return this.shift(this.sync, 'getSync');
	}

	async disconnectSource(id: string): Promise<SourceResponse> {
		this.calls.push(`disconnect:${id}`);
		return this.shift(this.disconnect, 'disconnectSource');
	}

	async deleteSource(id: string): Promise<void> {
		this.calls.push(`delete:${id}`);
		return this.shift(this.del, 'deleteSource');
	}

	private shift<T>(queue: Outcome<T>[], name: string): T {
		if (queue.length === 0) throw new Error(`Нет запрограммированного ответа для ${name}`);
		const item = queue.shift() as Outcome<T>;
		if (item instanceof SourceError || item instanceof Error) throw item;
		return item as T;
	}
}

/** Обёртка успешного ответа: { schema_version, sync }. */
export function syncResponse(sync: SyncResource): SyncResponse {
	return { schema_version: '1.0', sync };
}

/** Обёртка успешного ответа: { schema_version, source }. */
export function sourceResponse(source: SourceResource): SourceResponse {
	return { schema_version: '1.0', source };
}

/** Обёртка успешного ответа: { schema_version, sources }. */
export function sourcesResponse(sources: SourceResource[]): SourcesResponse {
	return { schema_version: '1.0', sources };
}

/** Ресурс импорта с разумными значениями по умолчанию. */
export function syncResource(overrides: Partial<SyncResource> = {}): SyncResource {
	return {
		id: '00000000-0000-4000-8000-000000000008',
		source: 'garmin',
		state: 'running',
		started_at: '2026-12-20T09:00:00Z',
		finished_at: null,
		offset: 0,
		received: 0,
		saved: 0,
		skipped_duplicate: 0,
		skipped_invalid: 0,
		coverage: null,
		error_code: null,
		diagnostics: [],
		...overrides,
	};
}

/** Ресурс источника с разумными значениями по умолчанию. */
export function sourceResource(overrides: Partial<SourceResource> = {}): SourceResource {
	return {
		id: 'garmin',
		state: 'active',
		last_success_at: null,
		coverage: [],
		last_sync: null,
		...overrides,
	};
}
