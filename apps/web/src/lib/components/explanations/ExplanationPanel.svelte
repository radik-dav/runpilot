<script lang="ts">
	import AiDiagnostics from '../AiDiagnostics.svelte';
	import type { AiTrace } from '../../domain/types.ts';
	import { publicDemo } from '../../domain/public-demo.ts';
	// Панель объяснения недельного объёма (RP-23): запуск, SSE-шаги без скрытых
	// рассуждений модели, результат с пометкой модель/шаблон, ссылки на занятия и оценка.
	import { SourceError } from '../../domain/errors.ts';
	import type { HttpClient } from '../../domain/http.ts';
	import type { FeedbackReason, RunFeedback, RunResource } from '../../domain/types.ts';
	import {
		FEEDBACK_REASONS,
		answerSourceLabel,
		factLabel,
		formatFactValue,
		progressRows,
		reasonLabel,
		type SseFrame,
	} from './presentation.ts';

	let {
		source,
		sport,
		week,
		client,
		onOpenActivity,
	}: {
		source: string;
		sport: string | null;
		week: string | null;
		client: HttpClient;
		onOpenActivity: (activityId: string) => void;
	} = $props();

	let phase = $state<'idle' | 'starting' | 'streaming' | 'ready' | 'error'>('idle');
	let runId = $state<string | null>(null);
	let run = $state<RunResource | null>(null);
	let frames = $state<SseFrame[]>([]);
	let runError = $state<SourceError | null>(null);
	let feedback = $state<RunFeedback | null>(null);
	let feedbackError = $state<string | null>(null);
	let chooseReason = $state(false);
	let sending = $state(false);

	const canStart = $derived(week !== null && sport !== null && phase !== 'starting' && phase !== 'streaming');
	const rows = $derived(progressRows(frames));
	const factEntries = $derived(toFactEntries(run));

	function toFactEntries(resource: RunResource | null) {
		if (resource === null) return [];
		return Object.entries(resource.facts).map(([key, value]) => ({
			key,
			label: factLabel(key),
			text: formatFactValue(key, value),
			evidence: resource.evidence?.[key] ?? [],
		}));
	}

	const ERROR_TEXT: Record<string, string> = {
		source_unavailable: 'Источник временно недоступен, сохранённого снимка нет.',
		mixed_sources: 'В снимке смешаны данные разных источников.',
		invalid_week: 'Неделя задана неверно.',
		invalid_sport: 'Вид спорта задан неверно.',
		internal_error: 'Внутренняя ошибка.',
	};

	// Смена источника, спорта или недели сбрасывает панель и закрывает поток.
	$effect(() => {
		source;
		sport;
		week;
		reset();
	});

	// Подписка на SSE: шаги накапливаются, после done подтягиваем полный ресурс запуска.
	$effect(() => {
		const id = runId;
		if (id === null || publicDemo) return;
		const stream = new EventSource(`/api/v1/runs/${id}/events`);

		const handle = (event: MessageEvent) => {
			const seq = Number(event.lastEventId ?? 0);
			let data: unknown = event.data;
			if (typeof data === 'string' && data !== '') {
				try {
					data = JSON.parse(data);
				} catch {
					// Не-JSON полезная нагрузка остаётся строкой.
				}
			}
			frames = [...frames, { id: seq, event: event.type, data }];
		};
		const done = (event: MessageEvent) => {
			handle(event);
			stream.close();
			void loadRun(id);
		};

		stream.addEventListener('started', handle);
		stream.addEventListener('step', handle);
		stream.addEventListener('warning', handle);
		stream.addEventListener('result', handle);
		stream.addEventListener('done', done);
		stream.onerror = () => {
			// EventSource переподключается сам с Last-Event-ID последнего события.
		};

		return () => stream.close();
	});

	function reset(): void {
		runId = null;
		phase = 'idle';
		run = null;
		frames = [];
		runError = null;
		feedback = null;
		feedbackError = null;
		chooseReason = false;
		sending = false;
	}

	async function start(): Promise<void> {
		if (week === null || sport === null) return;
		phase = 'starting';
		run = null;
		frames = [];
		runError = null;
		feedback = null;
		feedbackError = null;
		chooseReason = false;
		try {
			const requestedWeek = week;
			const requestedSport = sport;
			const response = await client.createRun({ source, sport, week });
			if (requestedWeek !== week || requestedSport !== sport || phase !== 'starting') return;
			if (publicDemo) {
				run = response.run;
				phase = 'ready';
				return;
			}
			runId = response.run.id;
			phase = 'streaming';
		} catch (error) {
			runError = toSourceError(error, 'Не удалось запустить объяснение.');
			phase = 'error';
		}
	}

	async function loadRun(id: string): Promise<void> {
		try {
			const response = await client.getRun(id);
			if (runId !== id) return;
			run = response.run;
			feedback = response.run.feedback;
			phase = 'ready';
		} catch (error) {
			if (runId !== id) return;
			runError = toSourceError(error, 'Не удалось получить результат объяснения.');
			phase = 'error';
		}
	}

	async function sendRating(helpful: boolean): Promise<void> {
		if (helpful) {
			chooseReason = false;
			await sendFeedback(true);
		} else {
			chooseReason = true;
		}
	}

	async function sendReason(reason: FeedbackReason): Promise<void> {
		await sendFeedback(false, reason);
	}

	async function sendFeedback(helpful: boolean, reason: FeedbackReason | null = null): Promise<void> {
		if (run === null) return;
		sending = true;
		feedbackError = null;
		try {
			const body = helpful ? { helpful: true } : { helpful: false, reason };
			const response = await client.sendFeedback(run.id, body);
			feedback = response.feedback;
		} catch (error) {
			feedbackError = toSourceError(error, 'Не удалось сохранить оценку.').message;
		} finally {
			sending = false;
		}
	}

	function toSourceError(error: unknown, hint: string): SourceError {
		return error instanceof SourceError ? error : new SourceError({ hint });
	}

	function runErrorText(resource: RunResource): string {
		const code = typeof resource.error?.code === 'string' ? resource.error.code : '';
		return ERROR_TEXT[code] ?? (code || 'Не удалось построить объяснение');
	}

	function missingList(resource: RunResource): string {
		const missing = Array.isArray(resource.clarification?.missing)
			? (resource.clarification.missing as string[])
			: [];
		const labels: Record<string, string> = { sport: 'вид спорта', week: 'неделю' };
		return missing.length > 0 ? missing.map(item => labels[item] ?? item).join(' и ') : 'параметры';
	}
</script>

<section class="explanation card" aria-label="Объяснение динамики недели">
	<header class="explanation__head">
		<h2 class="card__title">За счёт чего изменился объём</h2>
		{#if week === null || sport === null}
			<p class="explanation__hint">Выберите неделю, чтобы запросить объяснение.</p>
		{:else}
			<button type="button" class="btn" disabled={!canStart} onclick={start}>
				За счёт чего изменился объём?
			</button>
		{/if}
	</header>

	{#if runError}
		<div class="notice notice--error" role="alert">
			<p class="notice__text">{runError.message}</p>
			{#if week !== null && sport !== null}
				<button type="button" class="btn btn--secondary" onclick={start}>Повторить</button>
			{/if}
		</div>
	{:else if phase === 'starting' || phase === 'streaming'}
		<div class="progress" aria-busy="true" role="status">
			<span class="spinner" aria-hidden="true"></span>
			<span class="progress__text">{phase === 'starting' ? 'Запуск объяснения…' : 'Выполняются шаги…'}</span>
		</div>
		{#if rows.length > 0}
			<ol class="steps">
				{#each rows as row}
					<li class={row.kind === 'warning' ? 'steps__item steps__item--warning' : 'steps__item'}>
						<span class="steps__dot" aria-hidden="true"></span>
						{row.label}
					</li>
				{/each}
			</ol>
		{/if}
	{:else if run && phase === 'ready'}
		<div class="answer" role="region" aria-label="Результат объяснения">
			{#if run.state === 'completed'}
				<p class="answer__source">{answerSourceLabel(run.answer_source)}</p>
				{#if run.text}
					<p class="answer__text">{run.text}</p>
				{/if}
			{:else if run.state === 'partial'}
				<p class="answer__gaps">
					Данных за выбранные недели не хватает для вывода о динамике. Пропущенные дни перечислены ниже.
				</p>
			{:else if run.state === 'needs_input'}
				<p class="answer__gaps">Уточните запрос: {missingList(run)}.</p>
			{:else if run.state === 'failed'}
				<p class="answer__error">{runErrorText(run)}</p>
			{:else}
				<p class="answer__gaps">Объяснение не было завершено.</p>
			{/if}

			{#if factEntries.length > 0}
				<dl class="facts">
					{#each factEntries as entry}
						<div class="facts__row">
							<dt class="facts__term">{entry.label}</dt>
							<dd class="facts__value">
								<span class="facts__number">{entry.text}</span>
								{#if entry.evidence.length > 0}
									<span class="facts__links">
										{#each entry.evidence as activityId, index}
											<button
												type="button"
												class="fact-link"
												aria-label={`Открыть подтверждающее занятие ${index + 1}`}
												onclick={() => onOpenActivity(activityId)}
											>
												Занятие {index + 1}
											</button>
										{/each}
									</span>
								{/if}
							</dd>
						</div>
					{/each}
				</dl>
			{/if}

			{#if run.metrics.diagnostics}
				<AiDiagnostics trace={run.metrics.diagnostics as AiTrace} />
			{/if}

			{#if run.state === 'completed' && !publicDemo}
				<div class="feedback">
					<span class="feedback__title" id="feedback-title">Оценка ответа</span>
					<div class="feedback__actions" role="group" aria-labelledby="feedback-title">
						<button
							type="button"
							class="btn btn--secondary"
							aria-pressed={feedback?.helpful === true}
							disabled={sending}
							onclick={() => sendRating(true)}
						>
							Помогло
						</button>
						<button
							type="button"
							class="btn btn--secondary"
							aria-pressed={feedback?.helpful === false}
							aria-expanded={chooseReason}
							disabled={sending}
							onclick={() => sendRating(false)}
						>
							Не помогло
						</button>
					</div>

					{#if chooseReason}
						<fieldset class="reasons">
							<legend>Почему не помогло?</legend>
							{#each FEEDBACK_REASONS as option}
								<label class="reason">
									<input
										type="radio"
										name="feedback-reason"
										value={option.code}
										checked={feedback?.reason === option.code}
										onchange={() => sendReason(option.code)}
									/>
									<span>{option.label}</span>
								</label>
							{/each}
						</fieldset>
					{/if}

					{#if feedback?.helpful === false && feedback.reason}
						<p class="feedback__saved" role="status">Причина сохранена: {reasonLabel(feedback.reason)}</p>
					{:else if feedback?.helpful === true}
						<p class="feedback__saved" role="status">Оценка сохранена.</p>
					{/if}
					{#if feedbackError}
						<p class="feedback__error" role="alert">{feedbackError}</p>
					{/if}
				</div>
			{/if}
		</div>
	{/if}
</section>

<style>
	.explanation {
		margin-top: 14px;
	}

	.explanation__head {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: space-between;
		gap: 12px 16px;
	}

	.explanation__head .btn {
		padding-block: 10px;
		justify-content: center;
		text-align: center;
	}

	.explanation__hint {
		margin: 0;
		color: var(--ink-2);
		font-size: 14px;
	}

	.progress {
		display: flex;
		align-items: center;
		gap: 10px;
		margin-top: 12px;
		color: var(--ink-2);
		font-size: 14px;
	}

	.spinner {
		flex: none;
		width: 22px;
		height: 22px;
		border: 3px solid var(--line);
		border-top-color: var(--accent);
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

	.steps {
		display: grid;
		gap: 8px;
		margin: 12px 0 0;
		padding: 0;
		list-style: none;
	}

	.steps__item {
		display: flex;
		align-items: center;
		gap: 10px;
		color: var(--ink);
		font-size: 14px;
	}

	.steps__item--warning {
		color: var(--warning);
	}

	.steps__dot {
		flex: none;
		width: 8px;
		height: 8px;
		border-radius: 50%;
		background: var(--accent);
	}

	.steps__item--warning .steps__dot {
		background: var(--warning);
	}

	.notice {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 10px;
		margin-top: 12px;
		padding: 12px 14px;
		border-radius: 14px;
	}

	.notice--error {
		background: rgba(251, 179, 21, 0.08);
		color: var(--warning);
	}

	.notice__text {
		margin: 0;
		flex: 1 1 100%;
	}

	.answer {
		display: grid;
		gap: 12px;
		margin-top: 12px;
	}

	.answer__source {
		margin: 0;
		display: inline-block;
		justify-self: start;
		padding: 2px 10px;
		border-radius: 999px;
		background: var(--control);
		color: var(--ink-2);
		font-size: 12px;
		font-weight: 650;
	}

	.answer__text {
		margin: 0;
		font-size: 16px;
		line-height: 1.45;
	}

	.answer__gaps,
	.answer__error {
		margin: 0;
		color: var(--ink-2);
	}

	.answer__error {
		color: var(--warning);
	}

	.facts {
		display: grid;
		gap: 8px;
		margin: 0;
	}

	.facts__row {
		display: grid;
		grid-template-columns: minmax(0, 1fr);
		gap: 2px 14px;
	}

	@media (min-width: 720px) {
		.facts__row {
			grid-template-columns: minmax(12rem, auto) minmax(0, 1fr);
		}
	}

	.facts__term {
		color: var(--ink-3);
		font-size: 14px;
	}

	.facts__value {
		margin: 0;
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: 4px 10px;
		font-variant-numeric: tabular-nums;
	}

	.facts__links {
		display: inline-flex;
		flex-wrap: wrap;
		gap: 6px 8px;
	}

	@media (min-width: 720px) {
		.facts__term {
			padding-top: 6px;
		}

		.facts__value {
			display: grid;
			grid-template-columns: 5.5rem minmax(0, 1fr);
			align-items: start;
			min-height: 32px;
		}

		.facts__number {
			padding-top: 5px;
		}
	}

	.fact-link {
		min-height: 32px;
		padding: 4px 8px;
		border: 1px solid var(--line);
		border-radius: 6px;
		background: transparent;
		color: var(--accent);
		font: inherit;
		font-size: 13px;
		cursor: pointer;
	}

	.fact-link:hover {
		border-color: var(--accent);
		color: var(--ink);
	}

	.feedback {
		display: grid;
		gap: 10px;
		padding-top: 12px;
		border-top: 1px solid var(--line);
	}

	.feedback__title {
		font-size: 14px;
		font-weight: 650;
	}

	.feedback__actions {
		display: flex;
		flex-wrap: wrap;
		gap: 10px;
	}

	.reasons {
		display: grid;
		gap: 8px;
		margin: 0;
		padding: 0;
		border: 0;
	}

	.reasons legend {
		padding: 0;
		margin-bottom: 8px;
		color: var(--ink-2);
		font-size: 14px;
	}

	.reason {
		display: inline-flex;
		align-items: center;
		gap: 8px;
		color: var(--ink);
		font-size: 14px;
		cursor: pointer;
	}

	.reason input {
		accent-color: var(--accent);
	}

	.feedback__saved {
		margin: 0;
		color: var(--ink-2);
		font-size: 14px;
	}

	.feedback__error {
		margin: 0;
		color: var(--warning);
		font-size: 14px;
	}

	.btn {
		display: inline-flex;
		align-items: center;
		justify-content: center;
		min-height: 42px;
		padding: 0 18px;
		border: 0;
		border-radius: 999px;
		background: var(--accent);
		color: var(--on-accent);
		font: inherit;
		font-weight: 650;
		cursor: pointer;
	}

	.btn--secondary {
		border: 1px solid var(--line);
		background: var(--control);
		color: var(--ink);
	}

	.btn:hover {
		filter: brightness(1.06);
	}

	.btn:disabled {
		opacity: 0.5;
		cursor: not-allowed;
	}

	.btn[aria-pressed='true'] {
		border-color: var(--accent);
		outline: 2px solid var(--accent);
		outline-offset: 1px;
	}

	.btn:focus-visible,
	.fact-link:focus-visible,
	.reason input:focus-visible + span {
		outline: 2px solid var(--accent);
		outline-offset: 3px;
		border-radius: 4px;
	}
</style>
