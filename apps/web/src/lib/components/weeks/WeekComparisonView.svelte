<script lang="ts">
	// Публичный компонент сравнения недель. В RP-16 его встроят рядом с панелью источника.
	// source — идентификатор источника; client — HTTP-клиент контракта (по умолчанию с задержкой из ?delay).
	import { page } from '$app/state';
	import { goto } from '$app/navigation';
	import { untrack } from 'svelte';
	import { parseDelaySpec, SourceError } from '../../domain/errors.ts';
	import { createHttpClient, type HttpClient } from '../../domain/http.ts';
	import { addDays, formatWeekRange } from '../../domain/format.ts';
	import type { ActivityCard, WeeksResponse } from '../../domain/types.ts';
	import { asSourceError, createController, type Controller, type ViewSnapshot } from './controller.ts';
	import {
		buildQuery,
		describeState,
		errorFacts,
		errorHint,
		errorKind,
		errorText,
		errorTitle,
		isEmpty,
		requestLabel,
		weekdayParam,
	} from './presentation.ts';
	import { createActivityController } from './activity-controller.ts';
	import ExplanationPanel from '../explanations/ExplanationPanel.svelte';
	import ActivityDialog from './ActivityDialog.svelte';
	import DayDetails from './DayDetails.svelte';
	import WeekChart from './WeekChart.svelte';
	import WeekSummary from './WeekSummary.svelte';
	import WeekTable from './WeekTable.svelte';

	interface Props {
		source?: string;
		client?: HttpClient;
		/** Меняется, когда нужно перезагрузить обзор без смены источника (после импорта). */
		reloadToken?: number;
		/** Вызывается, когда пользователь просит вернуться к демо-источнику. */
		onResetSource?: () => void;
	}

	let {
		source = 'demo',
		client = createHttpClient({ delay: parseDelaySpec(page.url.searchParams.get('delay') ?? '') }),
		reloadToken = 0,
		onResetSource = undefined,
	}: Props = $props();

	const DEFAULT_SOURCE = 'demo';
	// Параметры адреса читаются один раз при загрузке; delay сохраняется в адресе.
	const pathname = page.url.pathname;
	const delayParam = page.url.searchParams.get('delay') ?? '';
	const initialSport = page.url.searchParams.get('sport') || 'run';
	const initialWeek = page.url.searchParams.get('week');
	const initialDay = weekdayParam(page.url.searchParams.get('day'));

	// Реактивное состояние — зеркало контроллера плюс локальный раскрытый день.
	let sport = $state(initialSport);
	let week = $state<string | null>(initialWeek);
	let selectedDay = $state(initialDay);
	let weeks = $state<string[]>([]);
	let status = $state<'loading' | 'ready' | 'error'>('loading');
	let body = $state<WeeksResponse | null>(null);
	let error = $state<SourceError | null>(null);

	// Живые области для экранного диктора.
	let statusText = $state('');
	let alertText = $state('');

	// Область результата и возврат фокуса на кнопку действия после перерисовки.
	let resultRef = $state<HTMLElement | undefined>(undefined);
	let pendingAction: string | null = null;

	// Диалог карточки занятия.
	let dialogOpen = $state(false);
	let dialogLoading = $state(false);
	let dialogActivity = $state<ActivityCard | null>(null);
	let dialogError = $state<SourceError | null>(null);
	let dialogTimeZone = $state('UTC');
	const activityDialog = createActivityController(
		(url) => client.loadActivity(url),
		(snap) => {
			dialogOpen = snap.open;
			dialogLoading = snap.loading;
			dialogActivity = snap.activity;
			dialogError = snap.error;
		},
	);

	// Контроллер загрузки: создаётся для текущего источника, старый отбрасывается по токену.
	const loader = (query: { source: string; sport: string; week: string }) => client.loadWeeks(query);
	let controller: Controller | undefined = undefined;
	let controllerToken = 0;
	let weekExplicit = initialWeek !== null;

	function applySnapshot(snap: ViewSnapshot): void {
		sport = snap.sport;
		week = snap.week;
		weeks = snap.weeks;
		status = snap.status;
		body = snap.body;
		error = snap.error;
		announce();
	}

	// Первая загрузка, перезагрузка при смене источника и после завершения импорта:
	// спорт и неделя сохраняются.
	$effect(() => {
		source; reloadToken; // источник и требование перезагрузки обзора
		const seed = controller?.snapshot();
		const token = ++controllerToken;
		const next = createController(
			source,
			{ sport: seed?.sport ?? initialSport, week: weekExplicit ? (seed?.week ?? initialWeek) : null },
			{ load: loader, calendar: (currentSource) => client.loadCalendar(currentSource) },
			(snap) => {
				if (token === controllerToken) applySnapshot(snap);
			},
		);
		controller = next;
		// Запуск вне отслеживания: applySnapshot объявляет состояние через живую область,
		// и её чтения не должны становиться зависимостями этого эффекта.
		untrack(() => {
			void next.select({}, true);
		});
	});

	// Параметры адреса: source, sport, week, day синхронизируются через shallow-навигацию.
	$effect(() => {
		const query = buildQuery(source, sport, week, selectedDay, delayParam);
		void goto(`${pathname}?${query}`, { shallow: true, replace: true });
	});

	// Возврат фокуса: кнопка действия исчезает при перерисовке и появляется снова.
	$effect.pre(() => {
		status; body; error;
		const active = document.activeElement as HTMLElement | null;
		if (!active || !resultRef?.contains(active)) {
			pendingAction = null;
		} else if (active.dataset?.action) {
			pendingAction = active.dataset.action;
		}
	});

	$effect(() => {
		status; body; error;
		if (pendingAction === null) return;
		const target = resultRef?.querySelector<HTMLElement>(`[data-action="${pendingAction}"]`) ?? null;
		if (target || status !== 'loading') pendingAction = null;
		(target ?? resultRef)?.focus({ preventScroll: true });
	});

	function announce(): void {
		const text = describeState({ sport, week, status, body, error });
		if (status !== 'error') {
			alertText = '';
			statusText = text;
		} else {
			// Тот же текст после повтора должен прозвучать заново.
			statusText = '';
			alertText = '';
			requestAnimationFrame(() => {
				alertText = text;
			});
		}
	}

	const weekOptions = $derived([
		...weeks.map(value => ({ value, label: formatWeekRange(value, addDays(value, 6))! })),
		...(week && weeks.length > 0 && !weeks.includes(week) ? [{ value: week, label: week }] : []),
	]);

	const errorModel = $derived(error ? errorModelOf(error) : null);

	function errorModelOf(err: SourceError) {
		const kind = errorKind(err);
		return {
			kind,
			title: errorTitle(err),
			text: errorText(err),
			hint: errorHint(err, kind),
			facts: errorFacts(err, kind),
			hasRetry: kind === 'unavailable' || kind === 'failed',
			hasReset: source !== DEFAULT_SOURCE,
		};
	}

	function onSport(value: string): void {
		void controller?.select({ sport: value }, false);
	}

	function onWeekChange(event: Event): void {
		const value = (event.currentTarget as HTMLSelectElement).value;
		weekExplicit = Boolean(value);
		void controller?.select({ week: value || null }, true);
	}

	function retry(): void {
		void controller?.retry();
	}

	function resetSource(): void {
		onResetSource?.();
	}

	function toggleDay(weekday: number): void {
		selectedDay = selectedDay === weekday ? null : weekday;
	}

	async function openActivity(url: string): Promise<void> {
		dialogTimeZone = body?.timezone ?? 'UTC';
		await activityDialog.open(url);
	}

	function closeActivity(): void {
		activityDialog.close();
	}
</script>

<main>
	<h1>Сравнение недель</h1>
		<div class="controls">
			<fieldset class="sport">
				<legend>Вид спорта</legend>
				<label class="pill">
					<input type="radio" name="sport" value="run" checked={sport === 'run'} onchange={() => onSport('run')} />
					<span>Бег</span>
				</label>
				<label class="pill">
					<input type="radio" name="sport" value="bike" checked={sport === 'bike'} onchange={() => onSport('bike')} />
					<span>Велосипед</span>
				</label>
			</fieldset>
			<div class="week">
				<label for="week">Неделя</label>
				<select id="week" value={week ?? ''} onchange={onWeekChange} disabled={weeks.length === 0}>
					{#each weekOptions as option}
						<option value={option.value}>{option.label}</option>
					{/each}
				</select>
			</div>
		</div>

		<div class="result" bind:this={resultRef} aria-busy={status === 'loading'} tabindex="-1">
			{#if status === 'loading'}
				<div class="state">
					<span class="spinner" aria-hidden="true"></span>
					<h2 class="state__title">Загрузка…</h2>
					<p class="state__meta">{requestLabel({ sport, week })}</p>
				</div>
			{:else if status === 'error' && errorModel}
				<div class="state state--error">
					<svg class="icon" viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
						<path d="M12 3.5 2.6 19.6a.9.9 0 0 0 .8 1.4h17.2a.9.9 0 0 0 .8-1.4L12 3.5z" />
						<path d="M12 10v4.5" />
						<path d="M12 17.8h.01" />
					</svg>
					<h2 class="state__title">{errorModel.title}</h2>
					<p class="state__text">{errorModel.text}</p>
					<p class="state__meta">{requestLabel({ sport, week })}</p>
					{#if errorModel.facts.length > 0}
						<dl class="state__facts">
							{#each errorModel.facts as fact}
								<dt>{fact[0]}</dt>
								<dd>{fact[1]}</dd>
							{/each}
						</dl>
					{/if}
					{#if errorModel.hint}
						<p class="state__text">{errorModel.hint}</p>
					{/if}
					<div class="actions">
						{#if errorModel.hasRetry}
							<button type="button" class="btn" data-action="retry" onclick={retry}>Повторить</button>
						{/if}
						{#if errorModel.hasReset}
							<button type="button" class="btn btn--secondary" data-action="reset-source" onclick={resetSource}>
								Вернуться к источнику {DEFAULT_SOURCE}
							</button>
						{/if}
					</div>
					{#if error?.status}
						<p class="state__code">{error.status} · {error.code}</p>
					{/if}
				</div>
			{:else if body && isEmpty(body.weeks)}
				<div class="state">
					<h2 class="state__title">Данных за эту неделю нет</h2>
					<p class="state__text">
						Источник {body.source} не подтвердил ни одного дня и не передал занятий ни за эту неделю, ни за предыдущую.
						Выберите другую неделю или вид спорта.
					</p>
					<p class="state__meta">{requestLabel({ sport: body.sport, week: body.weeks.current.week_start })}</p>
				</div>
			{:else if body}
				<WeekSummary {body} />
				<WeekChart {body} {selectedDay} onToggleDay={toggleDay} />
				<DayDetails weeks={body.weeks} weekday={selectedDay} onActivity={openActivity} />
				<WeekTable {body} />
			{/if}
		</div>

	{#if body}
		<ExplanationPanel
			source={source}
			sport={sport}
			week={week}
			client={client}
			onOpenActivity={(activityId) => openActivity(`/api/v1/activities/${activityId}`)}
		/>
	{/if}

	<p class="vh" role="status">{statusText}</p>
	<p class="vh" role="alert">{alertText}</p>

	<ActivityDialog
		open={dialogOpen}
		loading={dialogLoading}
		activity={dialogActivity}
		error={dialogError}
		timeZone={dialogTimeZone}
		onClose={closeActivity}
	/>
</main>

<style>
	h1 {
		margin: 20px 0 16px;
		font-size: clamp(24px, 4vw, 34px);
		line-height: 1.2;
	}

	.controls {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 12px 24px;
		margin-bottom: 16px;
	}

	@media (min-width: 720px) {
		.controls {
			align-items: end;
		}
	}

	.sport {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 8px 10px;
		margin: 0;
		padding: 0;
		border: 0;
	}

	.sport legend,
	.week > label {
		padding: 0;
		color: var(--ink-2);
		font-size: 14px;
	}

	.sport legend {
		margin-bottom: 8px;
	}

	.pill {
		position: relative;
		display: inline-flex;
	}

	.pill input {
		position: absolute;
		inset: 0;
		width: 100%;
		height: 100%;
		margin: 0;
		opacity: 0;
		cursor: pointer;
	}

	.pill span {
		display: inline-flex;
		align-items: center;
		min-height: 40px;
		padding: 0 16px;
		border: 1px solid var(--line);
		border-radius: 999px;
		background: var(--control);
		color: var(--ink);
		font-weight: 600;
	}

	.pill input:checked + span {
		border-color: var(--accent);
		background: var(--accent);
		color: var(--on-accent);
	}

	.pill input:focus-visible + span {
		outline: 2px solid var(--accent);
		outline-offset: 3px;
	}

	.week {
		display: grid;
		grid-template-columns: auto minmax(0, 1fr);
		align-items: center;
		flex: 1 1 14rem;
		gap: 10px;
		min-width: 0;
		max-width: 24rem;
	}

	.week select {
		width: 100%;
		min-height: 40px;
		padding: 0 38px 0 14px;
		border: 1px solid var(--line);
		border-radius: 12px;
		background: var(--control) url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='8'%3E%3Cpath d='M1 1l5 5 5-5' fill='none' stroke='%23fafcf6' stroke-width='2'/%3E%3C/svg%3E") no-repeat right 14px center;
		color: var(--ink);
		font: inherit;
		font-weight: 600;
		appearance: none;
	}

	.result {
		display: grid;
		gap: 14px;
	}
</style>
