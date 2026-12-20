// Оркестратор источника: список, выбор, запуск чтения с опросом, отключение и удаление.
// Обычный TypeScript без рун — проверяется node --test с подставным HttpClient;
// реактивную обёртку добавляет SourceStore в sources.svelte.ts.

import { SourceError } from '../domain/errors.ts';
import type { HttpClient } from '../domain/http.ts';
import type { SourceResource, SyncResource } from '../domain/types.ts';
import {
	GARMIN_KEY,
	isTerminalSyncState,
	mapOperationError,
	type OperationError,
	type SourceChoice,
} from './source-model.ts';

export interface SourceControllerOptions {
	http: HttpClient;
	/** Интервал опроса состояния импорта, мс. Для тестов задаётся малым. */
	pollIntervalMs?: number;
	/** Вызывается после перехода импорта в конечное состояние и перечитывания источника. */
	onSettled?: () => void;
	/** Число подряд неудачных опросов, после которого опрос останавливается. */
	maxPollErrors?: number;
}

export class SourceController {
	private readonly http: HttpClient;
	private readonly pollIntervalMs: number;
	private readonly maxPollErrors: number;
	private readonly onSettled: (() => void) | undefined;

	private selectedValue: SourceChoice = 'demo';
	private sourcesValue: SourceResource[] = [];
	private loadingValue = false;
	private storageErrorValue: OperationError | null = null;
	private syncValue: SyncResource | null = null;
	private actionErrorValue: OperationError | null = null;
	private actionBusyValue = false;

	private pollTimer: ReturnType<typeof setTimeout> | null = null;
	private settleResolver: (() => void) | null = null;
	private pollErrors = 0;
	private pollSeq = 0;
	private refreshSeq = 0;
	private startSeq = 0;
	private listeners = new Set<() => void>();
	private disposed = false;

	constructor(options: SourceControllerOptions) {
		this.http = options.http;
		this.pollIntervalMs = options.pollIntervalMs ?? 1000;
		this.maxPollErrors = options.maxPollErrors ?? 5;
		this.onSettled = options.onSettled;
	}

	// --- доступное состояние (только чтение) ---

	get selected(): SourceChoice {
		return this.selectedValue;
	}

	get sources(): SourceResource[] {
		return this.sourcesValue;
	}

	get garmin(): SourceResource | null {
		return this.sourcesValue.find(source => source.id === GARMIN_KEY) ?? null;
	}

	get loading(): boolean {
		return this.loadingValue;
	}

	get storageError(): OperationError | null {
		return this.storageErrorValue;
	}

	get sync(): SyncResource | null {
		return this.syncValue;
	}

	get running(): boolean {
		return this.syncValue?.state === 'running';
	}

	get actionError(): OperationError | null {
		return this.actionErrorValue;
	}

	get actionBusy(): boolean {
		return this.actionBusyValue;
	}

	onChange(listener: () => void): () => void {
		this.listeners.add(listener);
		return () => this.listeners.delete(listener);
	}

	private notify(): void {
		for (const listener of [...this.listeners]) listener();
	}

	/** Загрузка списка источников GET /api/v1/sources. silent — без индикатора загрузки. */
	async refresh(silent = false): Promise<void> {
		if (!silent) this.loadingValue = true;
		this.storageErrorValue = null;
		this.notify();
		const seq = ++this.refreshSeq;
		try {
			const response = await this.http.listSources();
			if (this.disposed || seq !== this.refreshSeq) return;
			this.sourcesValue = response.sources;
			this.storageErrorValue = null;
		} catch (error) {
			if (this.disposed || seq !== this.refreshSeq) return;
			this.storageErrorValue = mapOperationError(toSourceError(error));
		} finally {
			if (this.disposed || seq !== this.refreshSeq) return;
			if (!silent) this.loadingValue = false;
			this.notify();
		}
	}

	/** Выбор источника: переключение останавливает опрос текущего импорта. */
	select(id: SourceChoice): void {
		if (this.disposed || id === this.selectedValue) return;
		this.selectedValue = id;
		this.startSeq += 1;
		this.stopPolling();
		this.syncValue = null;
		this.actionErrorValue = null;
		this.notify();
	}

	/**
	 * Запуск чтения POST /api/v1/sources/garmin/sync и опрос GET /api/v1/syncs/{id}
	 * до конечного состояния. Повторный вызов во время running не создаёт второй опрос.
	 * Промис разрешается после перехода в конечное состояние, при ошибке запуска
	 * или при остановке опроса (смена источника, отключение, удаление, dispose).
	 */
	async startSync(): Promise<void> {
		if (this.disposed || this.actionBusyValue || this.running) return;
		const seq = ++this.startSeq;
		const sourceAtStart = this.selectedValue;
		this.actionBusyValue = true;
		this.actionErrorValue = null;
		this.notify();
		let started: SyncResource | null = null;
		let failed = false;
		try {
			const response = await this.http.startSync(GARMIN_KEY);
			if (!this.disposed && seq === this.startSeq && this.selectedValue === sourceAtStart) {
				this.syncValue = response.sync;
				this.notify();
				started = response.sync;
			}
		} catch (error) {
			if (!this.disposed && seq === this.startSeq && this.selectedValue === sourceAtStart) {
				failed = true;
				this.syncValue = null;
				this.actionErrorValue = mapOperationError(toSourceError(error));
				this.notify();
			}
		} finally {
			if (!this.disposed && seq === this.startSeq) {
				this.actionBusyValue = false;
				this.notify();
			}
		}
		if (failed || this.disposed || seq !== this.startSeq || started === null) return;
		if (isTerminalSyncState(started.state)) {
			await this.settle();
			return;
		}
		await this.pollUntilSettled(started.id);
	}

	/** Отключение источника POST /api/v1/sources/garmin/disconnect. */
	async disconnect(): Promise<void> {
		if (this.disposed || this.actionBusyValue) return;
		this.actionBusyValue = true;
		this.actionErrorValue = null;
		this.notify();
		try {
			const response = await this.http.disconnectSource(GARMIN_KEY);
			if (!this.disposed) {
				this.refreshSeq += 1;
				this.startSeq += 1;
				this.loadingValue = false;
				this.stopPolling();
				this.syncValue = response.source.last_sync;
				this.upsertSource(response.source);
				this.notify();
			}
		} catch (error) {
			if (!this.disposed) {
				this.actionErrorValue = mapOperationError(toSourceError(error));
				this.notify();
			}
		} finally {
			if (!this.disposed) {
				this.actionBusyValue = false;
				this.notify();
			}
		}
	}

	/** Удаление источника DELETE /api/v1/sources/garmin с подтверждением ключа. */
	async deleteSource(): Promise<void> {
		if (this.disposed || this.actionBusyValue) return;
		this.actionBusyValue = true;
		this.actionErrorValue = null;
		this.notify();
		try {
			await this.http.deleteSource(GARMIN_KEY);
			if (!this.disposed) {
				this.refreshSeq += 1;
				this.startSeq += 1;
				this.loadingValue = false;
				this.stopPolling();
				this.syncValue = null;
				this.sourcesValue = this.sourcesValue.filter(source => source.id !== GARMIN_KEY);
				this.notify();
				// Снимок удалён вместе с источником: обзор недель должен перечитаться
				// и перейти в состояние отсутствия снимка.
				this.onSettled?.();
			}
		} catch (error) {
			if (!this.disposed) {
				this.actionErrorValue = mapOperationError(toSourceError(error));
				this.notify();
			}
		} finally {
			if (!this.disposed) {
				this.actionBusyValue = false;
				this.notify();
			}
		}
	}

	/** Остановка опроса и освобождение ресурсов при уничтожении. */
	dispose(): void {
		if (this.disposed) return;
		this.disposed = true;
		this.startSeq += 1;
		this.stopPolling();
		this.listeners.clear();
	}

	private pollUntilSettled(syncId: string): Promise<void> {
		return new Promise(resolve => {
			this.stopPolling();
			this.settleResolver = resolve;
			const seq = ++this.pollSeq;
			this.pollErrors = 0;
			const finish = (): void => {
				this.stopPolling();
			};
			const poll = async (): Promise<void> => {
				if (this.disposed || seq !== this.pollSeq) {
					finish();
					return;
				}
				try {
					const response = await this.http.getSync(syncId);
					if (this.disposed || seq !== this.pollSeq) {
						finish();
						return;
					}
					this.pollErrors = 0;
					this.syncValue = response.sync;
					this.notify();
					if (isTerminalSyncState(response.sync.state)) {
						await this.settle();
						finish();
						return;
					}
				} catch (error) {
					if (this.disposed || seq !== this.pollSeq) {
						finish();
						return;
					}
					this.pollErrors += 1;
					this.actionErrorValue = mapOperationError(toSourceError(error));
					this.notify();
					if (this.pollErrors >= this.maxPollErrors) {
						finish();
						return;
					}
				}
				this.pollTimer = setTimeout(poll, this.pollIntervalMs);
			};
			this.pollTimer = setTimeout(poll, this.pollIntervalMs);
		});
	}

	private stopPolling(): void {
		if (this.pollTimer !== null) {
			clearTimeout(this.pollTimer);
			this.pollTimer = null;
		}
		this.pollSeq += 1;
		const resolver = this.settleResolver;
		this.settleResolver = null;
		resolver?.();
	}

	private async settle(): Promise<void> {
		await this.refresh(true);
		if (this.disposed) return;
		this.onSettled?.();
	}

	private upsertSource(source: SourceResource): void {
		const index = this.sourcesValue.findIndex(item => item.id === source.id);
		if (index === -1) this.sourcesValue = [...this.sourcesValue, source];
		else this.sourcesValue = this.sourcesValue.map((item, i) => (i === index ? source : item));
	}
}

function toSourceError(error: unknown): SourceError {
	if (error instanceof SourceError) return error;
	return new SourceError({ hint: error instanceof Error ? error.message : 'Не удалось выполнить действие.' });
}
