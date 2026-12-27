<script lang="ts">
	// Раскрытие дня: занятия выбранной даты в текущей и предыдущей неделях.
	import { formatDayMonth, formatWeekday } from '../../domain/format.ts';
	import { isSafeActivityLink } from '../../domain/links.ts';
	import type { ActivityCard, DaySummary, WeeksResponse } from '../../domain/types.ts';
	import { daySummary, isPlainClick, sessionsForDay, sessionParts, WEEK_LABELS } from './presentation.ts';

	let {
		weeks,
		weekday,
		onActivity,
	}: {
		weeks: WeeksResponse['weeks'];
		weekday: number | null;
		onActivity: (url: string) => void;
	} = $props();

	interface DaySide {
		role: 'current' | 'previous';
		day: DaySummary;
		sessions: ActivityCard[];
	}

	const sides = $derived<DaySide[]>(
		weekday === null
			? []
			: (['current', 'previous'] as const).map(role => {
					const day = weeks[role].days.find(item => item.weekday === weekday)!;
					return { role, day, sessions: sessionsForDay(weeks, role, day) };
				}),
	);

	function openActivity(event: MouseEvent, activity: ActivityCard): void {
		if (!isPlainClick(event)) return;
		event.preventDefault();
		onActivity(activity.url);
	}
</script>

<section class="card day-details" id="day-details" hidden={weekday === null}>
	{#if sides.length > 0}
		<h2 class="card__title" id="day-title">{formatWeekday(sides[0].day.date)}</h2>
		<div class="day-sides">
			{#each sides as side}
				<div class="day-side">
					<h3 class="day-side__title">
						<span class="swatch swatch--{side.role}" aria-hidden="true"></span>
						{WEEK_LABELS[side.role]} · {formatDayMonth(side.day.date)}
					</h3>
					<p class="day-side__summary">{daySummary(side.day)}</p>
					{#if side.sessions.length > 0}
						<ul class="sessions">
							{#each side.sessions as activity}
								<li>
									{#if isSafeActivityLink(activity)}
										<a href={activity.url} onclick={(event) => openActivity(event, activity)}>
											<span class="vh">{formatWeekday(side.day.date)}, {formatDayMonth(side.day.date)}: </span>
											{sessionParts(activity)}
										</a>
									{:else}
										<span class="session">
											<span class="vh">{formatWeekday(side.day.date)}, {formatDayMonth(side.day.date)}: </span>
											{sessionParts(activity)}
										</span>
									{/if}
								</li>
							{/each}
						</ul>
					{/if}
				</div>
			{/each}
		</div>
	{/if}
</section>

<style>
	.day-details {
		display: grid;
		gap: 14px;
	}

	.day-sides {
		display: grid;
		gap: 12px;
	}

	@media (min-width: 720px) {
		.day-sides {
			grid-template-columns: repeat(2, minmax(0, 1fr));
			gap: 24px;
		}
	}

	.day-side__title {
		display: flex;
		align-items: flex-start;
		gap: 8px;
		margin: 0;
		font-size: 15px;
		font-weight: 650;
	}

	.day-side__title .swatch {
		flex: none;
		margin-top: 4px;
	}

	.day-side__summary {
		margin: 6px 0 0;
		color: var(--ink-2);
		font-size: 14px;
	}

	.sessions {
		display: grid;
		gap: 8px;
		margin: 10px 0 0;
		padding: 0;
		list-style: none;
	}

	.sessions a,
	.sessions .session {
		display: inline-block;
		padding: 8px 12px;
		border: 1px solid var(--line);
		border-radius: 10px;
		color: var(--ink);
		font-weight: 600;
		font-variant-numeric: tabular-nums;
		text-decoration: none;
	}

	.sessions a:hover {
		border-color: var(--ink-3);
		text-decoration: underline;
		text-underline-offset: 4px;
	}
</style>
