<script lang="ts">
	// Дневные серии понедельник–воскресенье: кнопки дней с парой столбцов.
	import { WEEKDAY_SHORT } from '../../domain/format.ts';
	import type { WeeksResponse } from '../../domain/types.ts';
	import { chartCellValue, chartMax, dayButtonName, dayPairs } from './presentation.ts';

	let {
		body,
		selectedDay,
		onToggleDay,
	}: {
		body: WeeksResponse;
		selectedDay: number | null;
		onToggleDay: (weekday: number) => void;
	} = $props();

	const pairs = $derived(dayPairs(body.weeks));
	const max = $derived(chartMax(body.weeks));
</script>

<section class="card" aria-labelledby="chart-title">
	<div class="chart__head">
		<h2 class="card__title" id="chart-title">Дистанция по дням, км</h2>
		<ul class="legend">
			<li class="legend__item"><span class="swatch swatch--current" aria-hidden="true"></span>Выбранная неделя</li>
			<li class="legend__item"><span class="swatch swatch--previous" aria-hidden="true"></span>Предыдущая неделя</li>
		</ul>
	</div>
	<p class="card__meta">Нажмите на день, чтобы увидеть занятия обеих недель.</p>

	<div class="plot">
		{#each pairs as pair}
			<button
				type="button"
				class="day"
				data-weekday={pair.current.weekday}
				aria-expanded={pair.current.weekday === selectedDay}
				aria-controls="day-details"
				onclick={() => onToggleDay(pair.current.weekday)}
			>
				<span class="vh">{dayButtonName(pair)}</span>
				<span class="day__plot" aria-hidden="true">
					<span class="cell cell--current">
						<span class="cell__value">{chartCellValue(pair.current)}</span>
						{#if pair.current.distance_m === null}
							<span class="bar bar--unknown"></span>
						{:else}
							<span class="bar" style:--v={pair.current.distance_m / max}></span>
						{/if}
					</span>
					<span class="cell cell--previous">
						<span class="cell__value">{chartCellValue(pair.previous)}</span>
						{#if pair.previous.distance_m === null}
							<span class="bar bar--unknown"></span>
						{:else}
							<span class="bar" style:--v={pair.previous.distance_m / max}></span>
						{/if}
					</span>
				</span>
				<span class="day__name" aria-hidden="true">{WEEKDAY_SHORT[pair.current.weekday - 1]}</span>
			</button>
		{/each}
	</div>

	<p class="key">0 — подтверждённый день отдыха, ? — данных нет или они неполные.</p>
</section>

<style>
	.chart__head {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		justify-content: space-between;
		gap: 6px 16px;
	}

	.legend {
		display: flex;
		flex-wrap: wrap;
		gap: 4px 18px;
		margin: 0;
		padding: 0;
		list-style: none;
		color: var(--ink-2);
		font-size: 14px;
	}

	.legend__item {
		display: inline-flex;
		align-items: center;
		gap: 8px;
	}

	.plot {
		display: grid;
		grid-template-columns: repeat(7, minmax(0, 1fr));
		margin-top: 8px;
		border-bottom: 1px solid var(--baseline);
	}

	.day {
		display: grid;
		padding: 6px 0 0;
		border: 0;
		border-radius: 12px;
		background: none;
		color: var(--ink);
		font: inherit;
		cursor: pointer;
	}

	.day:hover,
	.day[aria-expanded="true"] {
		background: var(--wash);
	}

	.day:focus-visible {
		outline-offset: -2px;
	}

	.day__plot {
		display: grid;
		grid-template-columns: 1fr 1fr;
		gap: 2px;
		padding: 0 4px;
	}

	.cell {
		display: grid;
		grid-template-rows: minmax(0, 1fr) auto auto;
		height: calc(var(--plot-h) + var(--label-h));
		justify-items: center;
	}

	.cell__value {
		grid-row: 2;
		color: var(--ink-2);
		font-size: 12px;
		line-height: var(--label-h);
		font-variant-numeric: tabular-nums;
	}

	.bar {
		grid-row: 3;
		width: min(var(--bar-w), 100%);
		height: calc(var(--v) * var(--plot-h));
		border-radius: 4px 4px 0 0;
	}

	.cell--current .bar {
		background-color: var(--series-current);
	}

	.cell--previous .bar {
		background-color: var(--series-previous);
	}

	.bar--unknown {
		height: 12px;
		background-image: repeating-linear-gradient(135deg, transparent 0 3px, currentColor 3px 5px);
	}

	.cell--current {
		color: var(--series-current);
	}

	.cell--previous {
		color: var(--series-previous);
	}

	.day__name {
		padding: 6px 0 8px;
		color: var(--ink-2);
		font-size: 12px;
		text-align: center;
	}

	.day[aria-expanded="true"] .day__name {
		color: var(--ink);
		font-weight: 700;
		text-decoration: underline;
		text-decoration-color: var(--accent);
		text-decoration-thickness: 2px;
		text-underline-offset: 4px;
	}

	.key {
		margin: 8px 0 0;
		color: var(--ink-3);
		font-size: 13px;
	}
</style>
