// HTTP-клиент контракта: обзор недель M1 и управление источником M2.
// delay задерживает запрос недели в браузере и нужен только для проверки гонки.
import { SourceError, delayFor, parseDelaySpec, type DelaySpec } from './errors.ts';
import type {
	ActivityCard,
	CalendarResponse,
	FeedbackResponse,
	RunResponse,
	SourceResponse,
	SourcesResponse,
	SyncResponse,
	WeeksResponse,
} from './types.ts';

const WEEKS_URL = '/api/v1/weeks';
const SOURCES_URL = '/api/v1/sources';
const SYNCS_URL = '/api/v1/syncs';
const RUNS_URL = '/api/v1/runs';

const sleep = (ms: number): Promise<void> => new Promise(resolve => setTimeout(resolve, ms));

export interface WeeksQuery {
	source: string;
	sport: string;
	week: string;
}

export interface HttpClient {
	loadCalendar(source: string): Promise<CalendarResponse>;
	loadWeeks(query: WeeksQuery): Promise<WeeksResponse>;
	loadActivity(url: string): Promise<ActivityCard>;
	listSources(): Promise<SourcesResponse>;
	getSource(id: string): Promise<SourceResponse>;
	startSync(id: string): Promise<SyncResponse>;
	getSync(id: string): Promise<SyncResponse>;
	disconnectSource(id: string): Promise<SourceResponse>;
	deleteSource(id: string): Promise<void>;
	createRun(input: { source: string; sport?: string | null; week?: string | null }): Promise<RunResponse>;
	getRun(id: string): Promise<RunResponse>;
	sendFeedback(id: string, feedback: { helpful: boolean; reason?: string | null }): Promise<FeedbackResponse>;
}

export function createHttpClient({ delay = parseDelaySpec('') }: { delay?: DelaySpec } = {}): HttpClient {
	return {
		loadCalendar(source) {
			return request<CalendarResponse>(`/api/v1/calendar?${new URLSearchParams({ source })}`);
		},
		async loadWeeks(query) {
			await sleep(delayFor(delay, query));
			return request<WeeksResponse>(`${WEEKS_URL}?${new URLSearchParams(Object.entries(query))}`);
		},
		loadActivity(url) {
			return request<ActivityCard>(url);
		},
		listSources() {
			return request<SourcesResponse>(SOURCES_URL);
		},
		getSource(id) {
			return request<SourceResponse>(`${SOURCES_URL}/${id}`);
		},
		startSync(id) {
			return request<SyncResponse>(`${SOURCES_URL}/${id}/sync`, { method: 'POST' });
		},
		getSync(id) {
			return request<SyncResponse>(`${SYNCS_URL}/${id}`);
		},
		disconnectSource(id) {
			return request<SourceResponse>(`${SOURCES_URL}/${id}/disconnect`, { method: 'POST' });
		},
		deleteSource(id) {
			return request<void>(`${SOURCES_URL}/${id}`, {
				method: 'DELETE',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({ source: id }),
			});
		},
		createRun(input) {
			return request<RunResponse>(RUNS_URL, {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify(input),
			});
		},
		getRun(id) {
			return request<RunResponse>(`${RUNS_URL}/${id}`);
		},
		sendFeedback(id, feedback) {
			return request<FeedbackResponse>(`${RUNS_URL}/${id}/feedback`, {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify(feedback),
			});
		},
	};
}

async function request<T>(url: string, init: RequestInit = {}): Promise<T> {
	let response: Response;
	try {
		response = await fetch(url, { cache: 'no-store', ...init });
	} catch {
		throw new SourceError({ hint: 'Нет соединения с сервером. Проверьте, что он запущен, и повторите попытку.' });
	}
	// 204 — успешное удаление источника без тела.
	if (response.status === 204) return undefined as T;
	let body: unknown;
	try {
		body = await response.json();
	} catch {
		throw new SourceError({ hint: 'Сервер вернул ответ, который не удалось разобрать.' });
	}
	if (response.ok) return body as T;
	throw SourceError.fromResponse(response.status, body);
}
