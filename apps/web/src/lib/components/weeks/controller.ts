// Оркестрация загрузки обзора недель: порядок запросов и защита от устаревших ответов.
// Перенесено из weeks/app.js. Не зависит от Svelte и проверяется node --test.
import { completedWeeks } from '../../domain/calendar.ts';
import { SourceError } from '../../domain/errors.ts';
import type { WeeksResponse } from '../../domain/types.ts';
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

		// Календарь 52 понедельников одинаков для обоих видов спорта.
		const available = completedWeeks();
		snap.week = resolveWeek(snap.week, available, keepWeek);
		snap.weeks = available;
		snap.status = 'loading';
		snap.body = null;
		snap.error = null;
		emit();

		try {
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
