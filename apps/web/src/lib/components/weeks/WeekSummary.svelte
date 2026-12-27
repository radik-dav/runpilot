<script lang="ts">
	// Сводка двух недель: итоги, длительность, число занятий, разница и процент.
	import { formatDateTime, formatWeekRange } from '../../domain/format.ts';
	import type { WeeksResponse } from '../../domain/types.ts';
	import { changeTile, noticeEntries, sportLabel, weekTile } from './presentation.ts';

	let { body }: { body: WeeksResponse } = $props();

	const weeks = $derived(body.weeks);
	const current = $derived(weekTile(weeks.current, 'Выбранная неделя'));
	const previous = $derived(weekTile(weeks.previous, 'Предыдущая неделя'));
	const change = $derived(changeTile(body.comparison, weeks.previous));
	const notice = $derived(noticeEntries(weeks));
</script>

<section class="card" aria-labelledby="summary-title">
	<h2 class="card__title" id="summary-title">
		{sportLabel(body.sport)} · {formatWeekRange(weeks.current.week_start, weeks.current.week_end)}
	</h2>
	<p class="card__meta">Часовой пояс {body.timezone} · данные на {formatDateTime(body.as_of, body.timezone)}</p>

	<div class="tiles">
		<div class={current.known ? 'tile' : 'tile tile--empty'}>
			<div class="tile__text">
				<span class="tile__label">{current.label}</span>
				<span class="tile__meta">{current.range} · {current.meta}</span>
			</div>
			<p class={current.known ? 'tile__value' : 'tile__value tile__value--empty'}>{current.value}</p>
			{#if !current.known}
				<p class="tile__note">{current.note}</p>
			{/if}
		</div>

		<div class={previous.known ? 'tile' : 'tile tile--empty'}>
			<div class="tile__text">
				<span class="tile__label">{previous.label}</span>
				<span class="tile__meta">{previous.range} · {previous.meta}</span>
			</div>
			<p class={previous.known ? 'tile__value' : 'tile__value tile__value--empty'}>{previous.value}</p>
			{#if !previous.known}
				<p class="tile__note">{previous.note}</p>
			{/if}
		</div>

		<div class={change.available ? 'tile' : 'tile tile--empty'}>
			<div class="tile__text">
				<span class="tile__label">Разница с предыдущей неделей</span>
			</div>
			<p class={change.available ? 'tile__value' : 'tile__value tile__value--empty'}>{change.value}</p>
			<p class="tile__note">{change.note}</p>
		</div>
	</div>

	{#if notice.length > 0}
		<div class="notice">
			<svg class="icon" viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
				<path d="M12 3.5 2.6 19.6a.9.9 0 0 0 .8 1.4h17.2a.9.9 0 0 0 .8-1.4L12 3.5z" />
				<path d="M12 10v4.5" />
				<path d="M12 17.8h.01" />
			</svg>
			<div>
				<p class="notice__title">Данные неполные: вывод о динамике недоступен</p>
				<ul class="notice__list">
					{#each notice as entry}
						<li>{entry.label} ({entry.range}): {entry.items.join('; ')}.</li>
					{/each}
				</ul>
			</div>
		</div>
	{/if}
</section>

<style>
	.tiles {
		display: grid;
		margin-top: 14px;
		border: 1px solid var(--line);
		border-radius: 14px;
		overflow: hidden;
	}

	.tile {
		display: grid;
		grid-template-columns: minmax(0, 1fr) auto;
		grid-template-areas: "text value" "note note";
		column-gap: 12px;
		align-items: center;
		padding: 12px 14px;
	}

	.tile + .tile {
		border-top: 1px solid var(--line);
	}

	.tile__text {
		grid-area: text;
		display: grid;
		gap: 2px;
		min-width: 0;
	}

	.tile__label {
		color: var(--ink-2);
		font-size: 14px;
		font-weight: 600;
	}

	.tile__meta {
		color: var(--ink-3);
		font-size: 13px;
	}

	.tile__value {
		grid-area: value;
		margin: 0;
		font-size: 32px;
		font-weight: 650;
		line-height: 1.1;
		white-space: nowrap;
		text-align: right;
	}

	.tile__note {
		grid-area: note;
		margin: 6px 0 0;
		color: var(--ink-2);
		font-size: 14px;
	}

	@media (max-width: 360px) {
		.tile {
			grid-template-columns: minmax(0, 1fr);
			grid-template-areas: "text" "value" "note";
			row-gap: 6px;
		}

		.tile__value {
			text-align: left;
		}

		.tile__note {
			margin-top: 0;
		}
	}

	@media (min-width: 720px) {
		.tiles {
			grid-template-columns: repeat(3, minmax(0, 1fr));
		}

		.tile {
			grid-template-columns: minmax(0, 1fr);
			grid-template-areas: "text" "value" "note";
			grid-template-rows: minmax(4.5rem, auto) auto 1fr;
			align-items: start;
			row-gap: 8px;
			padding: 16px 18px;
		}

		.tile + .tile {
			border-top: 0;
			border-left: 1px solid var(--line);
		}

		.tile__value {
			font-size: 40px;
			text-align: left;
		}
	}

	.tile .tile__value--empty {
		color: var(--ink-2);
		font-size: 20px;
		font-weight: 600;
		white-space: normal;
	}

	.tile--empty {
		grid-template-columns: minmax(0, 1fr);
		grid-template-areas: "text" "value" "note";
	}

	.tile--empty .tile__value--empty {
		margin-top: 4px;
		text-align: left;
	}
</style>
