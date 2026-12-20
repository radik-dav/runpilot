<script lang="ts">
	// Дублирующая таблица: график доступен и в текстовом виде.
	import { WEEKDAY_SHORT, formatDayMonth, formatWeekRange } from '../../domain/format.ts';
	import type { WeeksResponse } from '../../domain/types.ts';
	import { cellText, dayPairs } from './presentation.ts';

	let { body }: { body: WeeksResponse } = $props();

	const pairs = $derived(dayPairs(body.weeks));
	const currentRange = $derived(formatWeekRange(body.weeks.current.week_start, body.weeks.current.week_end));
	const previousRange = $derived(formatWeekRange(body.weeks.previous.week_start, body.weeks.previous.week_end));
</script>

<details class="table-view">
	<summary>
		<span class="when-closed">Показать таблицей</span>
		<span class="when-open">Скрыть таблицу</span>
	</summary>
	<table>
		<caption class="vh">Дистанция по дням, км</caption>
		<thead>
			<tr>
				<th scope="col">День</th>
				<th scope="col">Выбранная неделя, {currentRange}</th>
				<th scope="col">Предыдущая неделя, {previousRange}</th>
			</tr>
		</thead>
		<tbody>
			{#each pairs as pair}
				<tr>
					<th scope="row">{WEEKDAY_SHORT[pair.current.weekday - 1]}, {formatDayMonth(pair.current.date)}</th>
					<td>{cellText(pair.current)}</td>
					<td>{cellText(pair.previous)}</td>
				</tr>
			{/each}
		</tbody>
	</table>
</details>

<style>
	.table-view {
		padding: 14px 16px;
		border-radius: var(--radius);
		background: var(--surface);
		font-size: 14px;
	}

	@media (min-width: 720px) {
		.table-view {
			padding: 16px 24px;
		}
	}

	.table-view summary {
		width: fit-content;
		padding: 6px 0;
		color: var(--ink);
		font-weight: 600;
		cursor: pointer;
		text-decoration: underline;
		text-decoration-color: var(--ink-3);
		text-underline-offset: 4px;
	}

	.table-view summary:hover {
		text-decoration-color: var(--accent);
	}

	.table-view:not([open]) .when-open,
	.table-view[open] .when-closed {
		display: none;
	}

	.table-view table {
		width: 100%;
		margin-top: 10px;
		border-collapse: collapse;
		font-variant-numeric: tabular-nums;
	}

	.table-view th,
	.table-view td {
		padding: 8px 8px 8px 0;
		border-bottom: 1px solid var(--line);
		text-align: left;
		vertical-align: top;
	}

	.table-view thead th {
		color: var(--ink-2);
		font-size: 13px;
	}
</style>
