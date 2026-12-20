<script lang="ts">
	import type { SourceStore } from '../../stores/sources.svelte.ts';
	import { GARMIN_KEY } from '../../stores/source-model.ts';

	let {
		store,
		open = $bindable(false),
	}: { store: SourceStore; open?: boolean } = $props();

	let dialog: HTMLDialogElement;
	let inputEl: HTMLInputElement;
	let key = $state('');
	let error = $state<string | null>(null);
	let busy = $state(false);
	let opener: HTMLElement | null = null;

	const uid = $props.id();

	$effect(() => {
		if (open) {
			if (!dialog.open) {
				opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
				dialog.showModal();
				key = '';
				error = null;
				queueMicrotask(() => inputEl?.focus());
			}
		} else if (dialog.open) {
			dialog.close();
		}
	});

	function handleClose(): void {
		open = false;
		opener?.focus();
	}

	async function confirm(): Promise<void> {
		if (key !== GARMIN_KEY || busy) return;
		busy = true;
		error = null;
		await store.deleteSource();
		busy = false;
		if (store.actionError) {
			error = store.actionError.message;
			return;
		}
		dialog.close();
	}
</script>

<dialog bind:this={dialog} class="dialog" aria-labelledby={`${uid}-title`} onclose={handleClose}>
	<form
		class="content"
		onsubmit={(event) => {
			event.preventDefault();
			confirm();
		}}
	>
		<h2 id={`${uid}-title`} class="title">Удалить источник Garmin</h2>
		<p class="text">
			Введите ключ источника <code>{GARMIN_KEY}</code>, чтобы подтвердить удаление.
			Будут удалены источник, его импорты и занятия.
		</p>
		<label class="field">
			<span>Ключ источника</span>
			<input
				bind:this={inputEl}
				type="text"
				autocomplete="off"
				spellcheck="false"
				bind:value={key}
				oninput={() => (error = null)}
			/>
		</label>
		{#if error}
			<p class="error" role="status">{error}</p>
		{/if}
		<div class="actions">
			<button class="btn btn--secondary" type="button" onclick={() => dialog.close()}>Отмена</button>
			<button class="btn btn--danger" type="submit" disabled={key !== GARMIN_KEY || busy}>Удалить</button>
		</div>
	</form>
</dialog>

<style>
	.dialog {
		width: min(420px, calc(100vw - 28px));
		padding: 22px 20px;
		border: 0;
		border-radius: var(--radius, 18px);
		background: var(--surface, #1b2521);
		color: var(--ink, #fafcf6);
		font: inherit;
	}

	.dialog::backdrop {
		background: rgba(0, 0, 0, 0.6);
	}

	.content {
		display: grid;
		gap: 10px;
	}

	.title {
		margin: 0;
		font-size: 18px;
		font-weight: 650;
	}

	.text {
		margin: 0;
		color: var(--ink-2, #b4c5bd);
		font-size: 14px;
	}

	.text code {
		padding: 1px 6px;
		border-radius: 6px;
		background: var(--control, #27352e);
		color: var(--ink, #fafcf6);
	}

	.field {
		display: grid;
		gap: 6px;
		color: var(--ink-2, #b4c5bd);
		font-size: 14px;
	}

	.field input {
		width: 100%;
		min-height: 40px;
		padding: 0 12px;
		border: 1px solid var(--line, #2f3b36);
		border-radius: 12px;
		background: var(--control, #27352e);
		color: var(--ink, #fafcf6);
		font: inherit;
	}

	.field input:focus-visible {
		outline: 2px solid var(--accent, #c0fa68);
		outline-offset: 2px;
	}

	.error {
		margin: 0;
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
