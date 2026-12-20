<script lang="ts">
	// Диалог карточки занятия: открывается по ссылке из списка занятий дня.
	import type { SourceError } from '../../domain/errors.ts';
	import type { ActivityCard } from '../../domain/types.ts';
	import { activityFacts, activityFailureText, activityTitle } from './presentation.ts';

	let {
		open = false,
		loading = false,
		activity = null,
		error = null,
		timeZone = 'UTC',
		onClose = () => {},
	}: {
		open?: boolean;
		loading?: boolean;
		activity?: ActivityCard | null;
		error?: SourceError | null;
		timeZone?: string;
		onClose?: () => void;
	} = $props();

	let dialogRef: HTMLDialogElement;

	// Возврат фокуса на открывшую ссылку — нативное поведение <dialog>. Здесь лишь синхронизация.
	$effect(() => {
		if (open && !dialogRef.open) dialogRef.showModal();
		else if (!open && dialogRef.open) dialogRef.close();
	});
</script>

<dialog bind:this={dialogRef} class="activity" aria-labelledby="activity-title" onclose={onClose}>
	<div class="activity__content">
		{#if loading}
			<h2 class="card__title" id="activity-title">Занятие</h2>
			<p class="state__meta">Загрузка…</p>
		{:else if error}
			<h2 class="card__title" id="activity-title">Занятие недоступно</h2>
			<p class="state__text">{activityFailureText(error)}</p>
		{:else if activity}
			<h2 class="card__title" id="activity-title">{activityTitle(activity)}</h2>
			<dl class="state__facts">
				{#each activityFacts(activity, timeZone) as fact}
					<dt>{fact[0]}</dt>
					<dd>{fact[1]}</dd>
				{/each}
			</dl>
		{/if}
	</div>
	<form class="activity__actions" method="dialog">
		<button class="btn btn--secondary" value="close">Закрыть</button>
	</form>
</dialog>

<style>
	.activity {
		width: min(420px, calc(100vw - 28px));
		padding: 22px 20px;
		border: 0;
		border-radius: var(--radius);
		background: var(--surface);
		color: var(--ink);
		font: inherit;
	}

	.activity::backdrop {
		background: rgba(0, 0, 0, 0.6);
	}

	.activity__content {
		display: grid;
		gap: 10px;
	}

	.activity__actions {
		margin-top: 18px;
	}
</style>
