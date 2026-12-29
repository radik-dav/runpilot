// Оркестрация загрузки обзора недель: порядок запросов и защита от устаревших ответов.
// Контроллер принимает загрузчики и публикует снимки состояния через обратный вызов.
import { SourceError } from '../../domain/errors.ts';
import { addDays, isMonday } from '../../domain/format.ts';
import type { CalendarResponse, WeeksResponse } from '../../domain/types.ts';
import { resolveWeek, type ViewStatus } from './presentation.ts';

export interface WeeksQuery {
	source: string;
	sport: string;
	week: string;
}

export interface ViewSnapshot {
	source: string;
	sport: string;
	week: string | null;
	weeks: string[];
	status: ViewStatus;
	body: WeeksResponse | null;
	error: SourceError | null;
}

export interface Loader {
	calendar(source: string): Promise<CalendarResponse>;
	load(query: WeeksQuery): Promise<WeeksResponse>;
}

export interface Controller {
	select(change: { sport?: string; week?: string | null }, keepWeek: boolean): Promise<void>;
	retry(): Promise<void>;
	snapshot(): ViewSnapshot;
}

export function createController(
	source: string,
	initial: { sport: string; week: string | null },
	loader: Loader,
	onState: (snapshot: ViewSnapshot) => void,
): Controller {
	// Номер последнего действия. Ответ с меньшим номером устарел и отбрасывается.
	let sequence = 0;
	const snap: ViewSnapshot = {
		source,
		sport: initial.sport,
		week: initial.week,
		weeks: [],
		status: 'loading',
		body: null,
		error: null,
	};

	const emit = (): void => onState({ ...snap });

	async function select(change: { sport?: string; week?: string | null }, keepWeek: boolean): Promise<void> {
		const id = ++sequence;
		if (change.sport !== undefined) snap.sport = change.sport;
		if (change.week !== undefined) snap.week = change.week;

		snap.status = 'loading';
		snap.body = null;
		snap.error = null;
		emit();

		try {
			const calendar = await loader.calendar(snap.source);
			if (id !== sequence) return;
			if (!calendar || calendar.source !== snap.source || !Array.isArray(calendar.weeks) || calendar.weeks.length !== 52 || calendar.weeks.some((week, index) =>
				typeof week !== 'string' || !isMonday(week) || addDays(week, 0) !== week || (index > 0 && addDays(calendar.weeks[index - 1], -7) !== week))) {
				throw new SourceError({ hint: 'Не удалось прочитать календарь профиля. Повторите попытку.' });
			}
			const configuredDemoWeek = calendar.demo_week;
			const demoWeek = snap.source === 'demo' && typeof configuredDemoWeek === 'string'
				&& isMonday(configuredDemoWeek) && addDays(configuredDemoWeek, 0) === configuredDemoWeek
				&& configuredDemoWeek <= calendar.weeks[0] ? configuredDemoWeek : null;
			snap.weeks = demoWeek && !calendar.weeks.includes(demoWeek)
				? [...calendar.weeks, demoWeek] : calendar.weeks;
			snap.week = resolveWeek(snap.week ?? demoWeek, snap.weeks, keepWeek);
			emit();
			const body = await loader.load({ source: snap.source, sport: snap.sport, week: snap.week ?? '' });
			if (id !== sequence) return;
			snap.body = body;
			snap.status = 'ready';
			emit();
		} catch (error) {
			if (id !== sequence) return;
			snap.error = asSourceError(error, 'Ответ источника получен, но его не удалось показать.');
			snap.status = 'error';
			emit();
		}
	}

	function retry(): Promise<void> {
		return select({}, true);
	}

	return { select, retry, snapshot: () => snap };
}

export function asSourceError(error: unknown, hint = ''): SourceError {
	return error instanceof SourceError ? error : new SourceError({ hint });
}
