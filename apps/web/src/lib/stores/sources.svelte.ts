// Реактивная обёртка над SourceController. Компоненты читают $state-поля и вызывают
// методы; опрос, маппинг состояний и защита от гонок живут в контроллере (обычный TS).

import { createHttpClient, type HttpClient } from '../domain/http.ts';
import type { SourceResource, SyncResource } from '../domain/types.ts';
import { SourceController } from './source-controller.ts';
import { GARMIN_KEY, type OperationError, type SourceChoice } from './source-model.ts';

export interface SourceStoreOptions {
	/** HTTP-клиент контракта; по умолчанию createHttpClient(). */
	http?: HttpClient;
	pollIntervalMs?: number;
	maxPollErrors?: number;
	/** Вызывается после завершения импорта и перечитывания источника. */
	onSettled?: () => void;
}

export class SourceStore {
	selected = $state<SourceChoice>('demo');
	sources = $state<SourceResource[]>([]);
	loading = $state(false);
	storageError = $state<OperationError | null>(null);
	sync = $state<SyncResource | null>(null);
	actionError = $state<OperationError | null>(null);
	actionBusy = $state(false);

	private readonly controller: SourceController;
	private readonly settledListeners = new Set<() => void>();

	constructor(options: SourceStoreOptions = {}) {
		const http = options.http ?? createHttpClient();
		this.controller = new SourceController({
			http,
			pollIntervalMs: options.pollIntervalMs,
			maxPollErrors: options.maxPollErrors,
			onSettled: () => {
				for (const listener of [...this.settledListeners]) listener();
			},
		});
		if (options.onSettled) this.settledListeners.add(options.onSettled);
		this.controller.onChange(() => this.syncFromController());
		void this.refresh();
	}

	/** Запись Garmin из последнего загруженного списка, если она в нём есть. */
	get garmin(): SourceResource | null {
		return this.sources.find(source => source.id === GARMIN_KEY) ?? null;
	}

	/** Идёт ли чтение прямо сейчас. */
	get running(): boolean {
		return this.sync?.state === 'running';
	}

	refresh(): Promise<void> {
		return this.controller.refresh(false);
	}

	select(id: SourceChoice): void {
		this.controller.select(id);
	}

	startSync(): Promise<void> {
		return this.controller.startSync();
	}

	disconnect(): Promise<void> {
		return this.controller.disconnect();
	}

	deleteSource(): Promise<void> {
		return this.controller.deleteSource();
	}

	/** Подписка на завершение импорта; возвращает функцию отписки. */
	subscribeSettled(listener: () => void): () => void {
		this.settledListeners.add(listener);
		return () => this.settledListeners.delete(listener);
	}

	dispose(): void {
		this.controller.dispose();
	}

	private syncFromController(): void {
		this.selected = this.controller.selected;
		this.sources = this.controller.sources;
		this.loading = this.controller.loading;
		this.storageError = this.controller.storageError;
		this.sync = this.controller.sync;
		this.actionError = this.controller.actionError;
		this.actionBusy = this.controller.actionBusy;
	}
}
