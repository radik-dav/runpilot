<script lang="ts">
	import { formatDateTime } from '../../domain/format.ts';
	import type { CoverageInterval, SourceResource, SyncResource } from '../../domain/types.ts';
	import type { SourceStore } from '../../stores/sources.svelte.ts';
	import { diagnosticText, syncFailureText, syncStateTitle } from '../../stores/source-model.ts';
	import DeleteSourceDialog from './DeleteSourceDialog.svelte';

	let {
		store,
		onSnapshotChanged,
	}: { store: SourceStore; onSnapshotChanged?: () => void } = $props();

	let deleteOpen = $state(false);

	const timeZone = Intl.DateTimeFormat().resolvedOptions().timeZone;

	$effect(() => {
		if (!onSnapshotChanged) return;
		return store.subscribeSettled(onSnapshotChanged);
	});

	function storageDown(): boolean {
		return store.storageError !== null || store.actionError?.storageUnavailable === true;
	}

	function showActionError(): boolean {
		const error = store.actionError;
		return error !== null && !error.connectorNotConfigured && !error.storageUnavailable && !error.confirmationRequired;
	}

	function lastSync(): SyncResource | null {
		return store.sync ?? store.garmin?.last_sync ?? null;
	}

	function startLabel(): string {
		const sync = lastSync();
		return sync && (sync.state === 'failed' || sync.state === 'interrupted')
			? 'Повторить чтение'
			: 'Запустить чтение';
	}

	function coverageText(intervals: CoverageInterval[]): string {
		if (intervals.length === 0) return 'покрытие не подтверждено';
		return intervals
			.map(interval => `с ${formatDateTime(interval.from, timeZone)} до ${formatDateTime(interval.until, timeZone)}`)
			.join('; ');
	}

	function syncSummary(sync: SyncResource): string {
		const parts = [syncStateTitle(sync.state), syncFailureText(sync.error_code)].filter(Boolean);
		if (sync.state === 'partial' && sync.diagnostics.length > 0) {
			parts.push(`Причины: ${sync.diagnostics.map(item => diagnosticText(item.code)).join('; ')}`);
		}
		return parts.join('. ');
	}

	function stateBadge(source: SourceResource | null): string {
		if (!source) return 'чтение ещё не запускалось';
		return source.state === 'active' ? 'активен' : 'отключён';
	}
</script>

<section class="panel card" aria-label="Источник данных">
	{#if store.selected === 'demo'}
		<p class="demo">Демонстрационный источник: занятия показаны без учётных записей и ключей.</p>
	{:else if storageDown()}
		<div class="notice" role="status">
			<svg class="icon" viewBox="0 0 24 24" width="22" height="22" aria-hidden="true">
				<path fill="currentColor" d="M12 2 1 21h22L12 2Zm1 14h-2v2h2v-2Zm0-6h-2v4h2v-4Z" />
			</svg>
			<div>
				<h2 class="notice-title">Хранилище истории недоступно</h2>
				<p class="notice-text">Демо продолжает работать. Проверьте хранилище и повторите загрузку источников.</p>
				<div class="actions">
					<button class="btn" type="button" onclick={() => store.refresh()}>Повторить</button>
				</div>
			</div>
		</div>
	{:else if store.actionError?.connectorNotConfigured}
		<div class="notice" role="status">
			<svg class="icon" viewBox="0 0 24 24" width="22" height="22" aria-hidden="true">
				<path fill="currentColor" d="M12 2 1 21h22L12 2Zm1 14h-2v2h2v-2Zm0-6h-2v4h2v-4Z" />
			</svg>
			<div>
				<h2 class="notice-title">Команда коннектора не задана</h2>
				<p class="notice-text">Задайте команду коннектора Garmin, чтобы запустить чтение истории.</p>
			</div>
		</div>
	{:else}
		{#if store.garmin}
			<header class="head">
				<h2 class="brand">Garmin</h2>
				<span class={store.garmin.state === 'disconnected' ? 'badge badge--off' : 'badge'}>
					{stateBadge(store.garmin)}
				</span>
			</header>

			<dl class="facts">
				<dt>Обновлено</dt>
				<dd>{store.garmin.last_success_at ? formatDateTime(store.garmin.last_success_at, timeZone) : '—'}</dd>
				<dt>Покрытие</dt>
				<dd>{coverageText(store.garmin.coverage)}</dd>
				<dt>Последний импорт</dt>
				<dd>{lastSync() ? syncSummary(lastSync()!) : 'импортов не было'}</dd>
			</dl>
		{:else}
			<h2 class="state-title">Чтение ещё не запускалось</h2>
			<p class="state-text">Подключите Garmin, чтобы загрузить историю занятий и сравнить недели по снимку.</p>
		{/if}

		{#if store.running && store.sync}
			<div class="progress" aria-busy="true" role="status">
				<span class="spinner" aria-hidden="true"></span>
				<span class="progress-text">Идёт чтение… получено {store.sync.received}, сохранено {store.sync.saved}</span>
			</div>
		{/if}

		{#if showActionError()}
			<div class="error" role="status">
				{store.actionError!.message}
				{#if store.actionError!.retryable}
					<button class="btn" type="button" disabled={store.actionBusy} onclick={() => store.startSync()}>
						Повторить
					</button>
				{/if}
			</div>
		{/if}

		<div class="actions">
			{#if store.garmin?.state !== 'disconnected' && !store.actionError?.connectorNotConfigured}
				<button class="btn" type="button" disabled={store.running || store.actionBusy} onclick={() => store.startSync()}>
					{startLabel()}
				</button>
			{/if}
			{#if store.garmin?.state === 'active'}
				<button class="btn btn--secondary" type="button" disabled={store.actionBusy} onclick={() => store.disconnect()}>
					Отключить
				</button>
			{/if}
			{#if store.garmin}
				<button class="btn btn--danger" type="button" disabled={store.actionBusy} onclick={() => (deleteOpen = true)}>
					Удалить источник
				</button>
			{/if}
		</div>
	{/if}
</section>

<DeleteSourceDialog {store} bind:open={deleteOpen} />

<style>
	.panel {
		margin-top: 14px;
		padding: 16px 14px;
		border-radius: var(--radius, 18px);
		background: var(--surface, #1b2521);
		color: var(--ink, #fafcf6);
	}

	.demo {
		margin: 0;
		color: var(--ink-2, #b4c5bd);
	}

	.head {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 8px 12px;
	}

	.brand {
		margin: 0;
		font-size: 18px;
		font-weight: 650;
	}

	.badge {
		display: inline-block;
		padding: 0 8px;
		border-radius: 999px;
		background: var(--control, #27352e);
		color: var(--ink-2, #b4c5bd);
		font-size: 12px;
		font-weight: 600;
	}

	.badge--off {
		color: var(--warning, #fbb315);
	}

	.facts {
		display: grid;
		grid-template-columns: auto minmax(0, 1fr);
		gap: 4px 14px;
		margin: 12px 0 0;
		font-size: 14px;
	}

	.facts dt {
		color: var(--ink-3, #93a79d);
	}

	.facts dd {
		margin: 0;
		overflow-wrap: anywhere;
	}

	.progress {
		display: flex;
		align-items: center;
		gap: 10px;
		margin-top: 12px;
		color: var(--ink-2, #b4c5bd);
		font-size: 14px;
	}

	.spinner {
		flex: none;
		width: 22px;
		height: 22px;
		border: 3px solid var(--line, #2f3b36);
		border-top-color: var(--accent, #c0fa68);
		border-radius: 50%;
		animation: spin 0.8s linear infinite;
	}

	@keyframes spin {
		to {
			transform: rotate(1turn);
		}
	}

	@media (prefers-reduced-motion: reduce) {
		.spinner {
			animation: none;
		}
	}

	.state-title {
		margin: 0;
		font-size: 18px;
		font-weight: 650;
	}

	.state-text {
		margin: 6px 0 0;
		color: var(--ink-2, #b4c5bd);
	}

	.notice {
		display: grid;
		grid-template-columns: auto minmax(0, 1fr);
		gap: 10px;
		padding: 12px 14px;
		border-radius: 14px;
		background: rgba(251, 179, 21, 0.08);
	}

	.icon {
		display: block;
		color: var(--warning, #fbb315);
	}

	.notice-title {
		margin: 0;
		font-weight: 650;
	}

	.notice-text {
		margin: 4px 0 0;
		color: var(--ink-2, #b4c5bd);
		font-size: 14px;
	}

	.error {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 10px;
		margin-top: 12px;
		color: var(--warning, #fbb315);
		font-size: 14px;
	}

	.actions {
		display: flex;
		flex-wrap: wrap;
		gap: 10px;
		margin-top: 12px;
	}

	.btn {
		display: inline-flex;
		align-items: center;
		min-height: 42px;
		padding: 0 18px;
		border: 0;
		border-radius: 999px;
		background: var(--accent, #c0fa68);
		color: var(--on-accent, #111111);
		font: inherit;
		font-weight: 650;
		cursor: pointer;
	}

	.btn--secondary {
		border: 1px solid var(--line, #2f3b36);
		background: var(--control, #27352e);
		color: var(--ink, #fafcf6);
	}

	.btn--danger {
		background: var(--warning, #fbb315);
		color: #111111;
	}

	.btn:hover {
		filter: brightness(1.06);
	}

	.btn:disabled {
		opacity: 0.5;
		cursor: not-allowed;
	}
</style>
