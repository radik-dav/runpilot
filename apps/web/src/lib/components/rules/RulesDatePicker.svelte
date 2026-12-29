<script lang="ts">
	import { parseDate, type DateValue } from '@internationalized/date';
	import { DatePicker } from 'bits-ui';

	let { date, onDateChange }: { date: string; onDateChange: (date: string) => void } = $props();
	const value = $derived(date ? parseDate(date) : undefined);
	let calendar: HTMLElement | null = $state(null);

	function change(next: DateValue | undefined) {
		onDateChange(next?.toString() ?? '');
	}

	function focusCalendar(event: Event) {
		event.preventDefault();
		// The panel can receive focus before the floating layer has been positioned.
		const day = calendar?.querySelector<HTMLElement>('[data-calendar-day][tabindex="0"]');
		(day ?? calendar)?.focus({ preventScroll: true });
	}
</script>

<div class="date-picker">
	<DatePicker.Root {value} onValueChange={change} locale="ru-RU" weekStartsOn={1}
		calendarLabel="Дата редакции регламента" weekdayFormat="short" fixedWeeks preventDeselect>
		<DatePicker.Label class="date-label">Правила на дату</DatePicker.Label>
		<DatePicker.Input class="date-field">
			{#snippet children({ segments })}
				{#each segments as { part, value: text }, index (part + index)}
					<DatePicker.Segment {part} class={part === 'literal' ? 'date-separator' : 'date-segment'}>
						{text}
					</DatePicker.Segment>
				{/each}
				<DatePicker.Trigger class="date-trigger" aria-label="Открыть календарь">
					<span class="calendar-icon" aria-hidden="true"></span>
				</DatePicker.Trigger>
			{/snippet}
		</DatePicker.Input>
		<DatePicker.Content bind:ref={calendar} class="calendar-popover" align="end" sideOffset={8}
			collisionPadding={12} onOpenAutoFocus={focusCalendar}>
			<DatePicker.Calendar>
				{#snippet children({ months, weekdays })}
					<DatePicker.Header class="calendar-header">
						<DatePicker.PrevButton class="calendar-nav" aria-label="Предыдущий месяц">
							<span class="chevron previous" aria-hidden="true"></span>
						</DatePicker.PrevButton>
						<DatePicker.Heading class="calendar-heading" />
						<DatePicker.NextButton class="calendar-nav" aria-label="Следующий месяц">
							<span class="chevron next" aria-hidden="true"></span>
						</DatePicker.NextButton>
					</DatePicker.Header>
					{#each months as month (month.value.toString())}
						<DatePicker.Grid class="calendar-grid">
							<DatePicker.GridHead>
								<DatePicker.GridRow>
									{#each weekdays as weekday (weekday)}
										<DatePicker.HeadCell class="calendar-weekday">{weekday}</DatePicker.HeadCell>
									{/each}
								</DatePicker.GridRow>
							</DatePicker.GridHead>
							<DatePicker.GridBody>
								{#each month.weeks as week (week[0].toString())}
									<DatePicker.GridRow>
										{#each week as day (day.toString())}
											<DatePicker.Cell date={day} month={month.value} class="calendar-cell">
												<DatePicker.Day class="calendar-day">{day.day}</DatePicker.Day>
											</DatePicker.Cell>
										{/each}
									</DatePicker.GridRow>
								{/each}
							</DatePicker.GridBody>
						</DatePicker.Grid>
					{/each}
				{/snippet}
			</DatePicker.Calendar>
		</DatePicker.Content>
	</DatePicker.Root>
</div>

<style>
	.date-picker { min-width: 0; display: grid; gap: 7px; }
	.date-picker :global(.date-label) { color: var(--ink-2); font-size: .875rem; font-weight: 550; }
	.date-picker :global(.date-field) {
		display: flex;
		align-items: center;
		min-height: 48px;
		padding-inline: 12px 3px;
		border: 1px solid var(--baseline);
		border-radius: 12px;
		background: var(--control);
		font-variant-numeric: tabular-nums;
	}
	.date-picker :global(.date-field:focus-within) { border-color: var(--accent); }
	.date-picker :global(.date-segment) { padding: 2px; border-radius: 4px; }
	.date-picker :global(.date-segment:focus-visible) { outline-offset: 0; background: var(--wash); }
	.date-picker :global(.date-separator) { color: var(--ink-3); }
	.date-picker :global(.date-trigger),
	.date-picker :global(.calendar-nav) {
		display: grid;
		place-items: center;
		color: var(--ink-2);
		background: transparent;
		border: 0;
		border-radius: 8px;
		cursor: pointer;
	}
	.date-picker :global(.date-trigger) { margin-left: auto; width: 42px; height: 42px; }
	.date-picker :global(.date-trigger:hover),
	.date-picker :global(.date-trigger[aria-expanded="true"]),
	.date-picker :global(.calendar-nav:hover) { color: var(--ink); background: var(--wash); }
	.calendar-icon { width: 17px; height: 16px; border: 1.5px solid currentColor; border-radius: 4px; position: relative; }
	.calendar-icon::before { content: ''; position: absolute; inset: 4px 0 auto; border-top: 1px solid currentColor; }
	.calendar-icon::after { content: ''; position: absolute; inset: -3px 3px auto; height: 5px; border-inline: 1.5px solid currentColor; }
	.date-picker :global(.calendar-popover) {
		z-index: 20;
		width: min(20rem, calc(100vw - 24px));
		padding: 10px;
		border: 1px solid var(--baseline);
		border-radius: 16px;
		background: var(--surface);
		box-shadow: 0 16px 40px #0007;
	}
	.date-picker :global(.calendar-header) {
		display: grid;
		grid-template-columns: 40px minmax(0, 1fr) 40px;
		align-items: center;
		margin-bottom: 4px;
	}
	.date-picker :global(.calendar-heading) { text-align: center; font-weight: 650; }
	.date-picker :global(.calendar-nav) { height: 40px; }
	.chevron { width: 8px; height: 8px; border: solid currentColor; border-width: 0 1.5px 1.5px 0; }
	.previous { transform: rotate(135deg); }
	.next { transform: rotate(-45deg); }
	.date-picker :global(.calendar-grid) { width: 100%; table-layout: fixed; border-spacing: 2px; }
	.date-picker :global(.calendar-weekday) { color: var(--ink-2); font-size: .75rem; font-weight: 550; padding: 4px 0; }
	.date-picker :global(.calendar-cell) { padding: 0; }
	.date-picker :global(.calendar-day) {
		display: grid;
		place-items: center;
		width: 100%;
		height: 36px;
		border: 1px solid transparent;
		border-radius: 8px;
		cursor: pointer;
		color: var(--ink);
		background: transparent;
		font: inherit;
		font-size: .875rem;
		font-variant-numeric: tabular-nums;
	}
	.date-picker :global(.calendar-day[data-outside-month]) { color: var(--ink-3); }
	.date-picker :global(.calendar-day:hover) { background: var(--wash); }
	.date-picker :global(.calendar-day:focus-visible) { outline-offset: -2px; }
	.date-picker :global(.calendar-day[data-selected]) {
		background: var(--accent);
		color: var(--on-accent);
		font-weight: 650;
	}
	.date-picker :global(.calendar-day[data-selected]:focus-visible) { outline-color: var(--on-accent); }
</style>
