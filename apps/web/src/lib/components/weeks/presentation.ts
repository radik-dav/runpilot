// Чистая логика представления сравнения недель: перенесена из weeks/view.js и weeks/app.js.
// Не трогает DOM и не зависит от Svelte, поэтому проверяется встроенным node --test.
// Все числа берутся из тела контракта; округление — только в domain/format.ts.
import { SourceError } from '../../domain/errors.ts';
import {
	WEEKDAY_SHORT,
	addDays,
	capitalize,
	formatDateTime,
	formatDayMonth,
	formatDuration,
	formatGap,
	formatKm,
	formatKmValue,
	formatSessions,
	formatSignedKm,
	formatSignedPercent,
	formatTime,
	formatWeekRange,
	formatWeekday,
	isMonday,
} from '../../domain/format.ts';
import type {
	ActivityCard,
	Comparison,
	DaySummary,
	WeekSummary,
	WeeksResponse,
} from '../../domain/types.ts';

export type ViewStatus = 'loading' | 'ready' | 'error';
export type ErrorKind = 'invalid' | 'missing' | 'unavailable' | 'failed';

export const SPORT_LABELS: Record<string, string> = { run: 'Бег', bike: 'Велосипед' };
export const WEEK_LABELS = { current: 'Выбранная неделя', previous: 'Предыдущая неделя' } as const;
export const REASON_LABELS: Record<string, string> = {
	incomplete_coverage: 'неполное покрытие истории',
	unknown_distance: 'занятие без дистанции',
};

const ERROR_KINDS: Record<number, ErrorKind> = { 422: 'invalid', 404: 'missing', 503: 'unavailable' };
const ERROR_TITLES: Record<ErrorKind, string> = {
	invalid: 'Неверный параметр запроса',
	missing: 'Источник не найден',
	unavailable: 'Источник временно недоступен',
	failed: 'Не удалось загрузить данные',
};

export interface DayPair {
	current: DaySummary;
	previous: DaySummary;
}

export interface NoticeEntry {
	label: string;
	range: string;
	items: string[];
}

// --- Ошибки источника ---

export function errorKind(error: SourceError): ErrorKind {
	return ERROR_KINDS[error.status] ?? 'failed';
}

export function errorTitle(error: SourceError): string {
	return ERROR_TITLES[errorKind(error)];
}

export function errorText(error: SourceError): string {
	return error.envelope ? error.message : error.hint || 'Ответ источника не получен.';
}

// Когда адаптер сам объяснил сбой, общая подсказка о подключении не нужна.
export function errorHint(error: SourceError, kind: ErrorKind): string {
	if (kind === 'invalid') {
		if (error.code === 'invalid_week') return 'Выберите понедельник в списке недель.';
		if (error.code === 'invalid_sport') return 'Выберите бег или велосипед.';
		return 'Исправьте параметры запроса в адресе страницы.';
	}
	if (kind === 'missing') return 'Источник недоступен текущему профилю.';
	if (kind === 'unavailable') return 'Повторите попытку позже.';
	return error.hint ? '' : 'Проверьте подключение и повторите попытку.';
}

/** Факты ошибки для dl: пары «термин — значение» в порядке контракта. */
export function errorFacts(error: SourceError, kind: ErrorKind): [string, string][] {
	const facts: [string, string][] = [];
	const details = error.details ?? {};
	if (kind === 'invalid') {
		const allowed = Array.isArray(details.allowed)
			? details.allowed.filter((item): item is string => typeof item === 'string')
			: [];
		const field = typeof details.field === 'string' ? details.field : '';
		const value = details.value !== undefined ? `= ${String(details.value)}` : '';
		const allowedText = allowed.length ? `(поддерживается: ${allowed.join(', ')})` : '';
		if (field) facts.push(['Параметр', [field, value, allowedText].filter(Boolean).join(' ')]);
		if (typeof details.reason === 'string') {
			facts.push(['Причина', details.reason === 'not_monday' ? 'дата не является понедельником' : 'неверный формат, ожидается YYYY-MM-DD']);
		}
	}
	if (typeof details.source === 'string') facts.push(['Источник', details.source]);
	if (error.code === 'source_unavailable') {
		const lastSuccess = typeof details.last_success_at === 'string' ? details.last_success_at : null;
		facts.push(['Последний успешный обмен', lastSuccess ? formatDateTime(lastSuccess, systemTimeZone()) : 'нет']);
	}
	return facts;
}

// --- Тексты состояния ---

export function sportLabel(sport: string): string {
	return SPORT_LABELS[sport] ?? `вид спорта «${sport}»`;
}

export function requestLabel(query: { sport: string; week: string | null }): string {
	// Неделю, которая не понедельник, показываем как есть: диапазон из неё получился бы обманчивым.
	const label = query.week
		? (isMonday(query.week) ? formatWeekRange(query.week, addDays(query.week, 6)!) : query.week)
		: 'не выбрана';
	return `${sportLabel(query.sport)}, неделя ${label}`;
}

export interface DescribeState {
	sport: string;
	week: string | null;
	status: ViewStatus;
	body: WeeksResponse | null;
	error: SourceError | null;
}

/** Текст для экранного диктора: итог запроса без визуального оформления. */
export function describeState(state: DescribeState): string {
	const request = requestLabel({ sport: state.sport, week: state.week });
	if (state.status === 'loading') return `Загрузка: ${request}.`;
	if (state.status === 'error') return `${errorTitle(state.error!)}. ${errorText(state.error!)}`;
	const { weeks, comparison } = state.body!;
	if (isEmpty(weeks)) return `${request}. Данных за эту неделю нет.`;
	const total = (week: WeekSummary): string => formatKm(week.total_m) ?? 'итог неизвестен';
	const change = comparison.dynamics_available
		? `Разница ${formatSignedKm(comparison.change_m)}`
		: 'Вывод о динамике недоступен';
	return `${request}. ${WEEK_LABELS.current}: ${total(weeks.current)}, ${WEEK_LABELS.previous.toLowerCase()}: ${total(weeks.previous)}. ${change}.`;
}

// --- Модель недели и дней ---

// Об обеих неделях источнику неизвестно ничего: ни покрытия, ни занятий.
export function isEmpty(weeks: WeeksResponse['weeks']): boolean {
	return (['current', 'previous'] as const).every(role => weeks[role].days.every(day => day.state === 'missing'));
}

export function dayPairs(weeks: WeeksResponse['weeks']): DayPair[] {
	return weeks.current.days.map(day => ({
		current: day,
		previous: weeks.previous.days.find(other => other.weekday === day.weekday)!,
	}));
}

export function chartMax(weeks: WeeksResponse['weeks']): number {
	const values = (['current', 'previous'] as const).flatMap(role =>
		weeks[role].days.map(day => day.distance_m ?? 0));
	return Math.max(0, ...values) || 1;
}

export function chartCellValue(day: DaySummary): string {
	return day.distance_m === null ? '?' : formatKmValue(day.distance_m);
}

export function cellText(day: DaySummary): string {
	if (day.state === 'active') return formatKm(day.distance_m) ?? '—';
	if (day.state === 'rest') return `${formatKm(day.distance_m)}, отдых`;
	if (day.state === 'missing') return 'нет данных';
	return day.gaps.length ? 'неполные данные' : 'дистанция неизвестна';
}

export function daySummary(day: DaySummary): string {
	if (day.state === 'active') {
		return [formatKm(day.distance_m), formatSessions(day.sessions), formatDuration(day.duration_s)]
			.filter(Boolean).join(' · ');
	}
	if (day.state === 'rest') return 'День отдыха: занятий не было, данные за день полные.';
	if (day.state === 'missing') return 'Нет данных за весь день: история не синхронизирована.';
	return `Дистанция дня неизвестна: ${dayProblem(day)}. Известно занятий: ${day.sessions}`
		+ `${day.duration_s ? ` · ${formatDuration(day.duration_s)}` : ''}.`;
}

export function daySpeech(day: DaySummary): string {
	if (day.state === 'active') {
		return [formatKm(day.distance_m), day.sessions > 1 ? formatSessions(day.sessions) : '']
			.filter(Boolean).join(', ');
	}
	if (day.state === 'rest') return 'день отдыха';
	if (day.state === 'missing') return 'нет данных за весь день';
	return 'дистанция неизвестна, данные неполные';
}

export function dayProblem(day: DaySummary): string {
	if (day.state === 'missing') return 'нет данных за весь день';
	return day.gaps.length ? day.gaps.map(formatGap).join(', ') : unknownDistance(day.sessions);
}

export function unknownDistance(count: number): string {
	return count === 1 ? 'у занятия нет дистанции' : `у ${count} занятий нет дистанции`;
}

export function unknownTotalReason(week: WeekSummary): string {
	const reasons: string[] = [];
	if (week.coverage_status !== 'complete') reasons.push(`неполное покрытие — ${week.covered_days} из 7 дней`);
	const unknown = week.activities.filter(activity => activity.distance_m === null).length;
	if (unknown) reasons.push(unknown === 1 ? 'у одного занятия нет дистанции' : `у ${unknown} занятий нет дистанции`);
	return reasons.length ? `${capitalize(reasons.join(', '))}.` : 'Дистанция не подтверждена.';
}

export function dayButtonName(pair: DayPair): string {
	const { current, previous } = pair;
	return `${formatWeekday(current.date)}, ${formatDayMonth(current.date)}. `
		+ `${WEEK_LABELS.current}: ${daySpeech(current)}. `
		+ `${WEEK_LABELS.previous}, ${formatDayMonth(previous.date)}: ${daySpeech(previous)}.`;
}

// --- Занятия дня и карточка занятия ---

export function sessionsForDay(
	weeks: WeeksResponse['weeks'],
	role: 'current' | 'previous',
	day: DaySummary,
): ActivityCard[] {
	return day.activity_ids
		.map(id => weeks[role].activities.find(activity => activity.id === id))
		.filter((activity): activity is ActivityCard => activity !== undefined);
}

export function sessionParts(activity: ActivityCard): string {
	return [
		formatTime(activity.started_at),
		formatKm(activity.distance_m) ?? 'дистанция неизвестна',
		formatDuration(activity.duration_s) ?? 'длительность неизвестна',
	].join(' · ');
}

export function activityTitle(activity: ActivityCard): string {
	return `${sportLabel(activity.sport)} · ${formatKm(activity.distance_m) ?? 'дистанция неизвестна'}`;
}

export function activityFacts(activity: ActivityCard, timeZone: string): [string, string][] {
	return [
		['Начало', `${formatWeekday(activity.started_at.slice(0, 10))}, ${formatDateTime(activity.started_at_utc, timeZone)}`],
		['Длительность', formatDuration(activity.duration_s) ?? 'длительность неизвестна'],
		['Источник', activity.source],
	];
}

export function activityFailureText(error: SourceError): string {
	return errorText(error);
}

// --- Сводка недель ---

export interface WeekTileModel {
	known: boolean;
	label: string;
	range: string;
	meta: string;
	value: string;
	note: string;
}

export function weekTile(week: WeekSummary, label: string): WeekTileModel {
	const known = week.total_m !== null;
	const meta = [formatSessions(week.sessions), formatDuration(week.duration_s)];
	if (week.coverage_status !== 'complete') meta.push(`покрыто ${week.covered_days} из 7 дней`);
	return {
		known,
		label,
		range: formatWeekRange(week.week_start, week.week_end)!,
		meta: meta.filter(Boolean).join(' · '),
		value: known ? formatKm(week.total_m)! : 'Итог неизвестен',
		note: known ? '' : unknownTotalReason(week),
	};
}

export interface ChangeTileModel {
	available: boolean;
	value: string;
	note: string;
}

export function changeTile(comparison: Comparison, previous: WeekSummary): ChangeTileModel {
	if (!comparison.dynamics_available || comparison.change_m === null) {
		const reasons = comparison.unavailable_reasons.map(reason => REASON_LABELS[reason] ?? reason);
		return {
			available: false,
			value: 'Недоступна',
			note: `Вывод о динамике недоступен: ${reasons.join(', ')}.`,
		};
	}
	return {
		available: true,
		value: formatSignedKm(comparison.change_m)!,
		note: changePercentText(comparison, previous),
	};
}

export function changePercentText(comparison: Comparison, previous: WeekSummary): string {
	if (comparison.change_percent !== null) {
		return `${formatSignedPercent(comparison.change_percent)} к предыдущей неделе`;
	}
	if (previous.total_m === 0) {
		return `Процент не показан: на предыдущей неделе дистанция была ${formatKm(previous.total_m)}`;
	}
	return 'Процент недоступен';
}

export function noticeEntries(weeks: WeeksResponse['weeks']): NoticeEntry[] {
	return (['current', 'previous'] as const)
		.map(role => {
			const week = weeks[role];
			const items = week.days
				.filter(day => day.state === 'missing' || day.state === 'partial')
				.map(day => `${formatWeekday(day.date).toLowerCase()} ${formatDayMonth(day.date)} — ${dayProblem(day)}`);
			return { label: WEEK_LABELS[role], range: formatWeekRange(week.week_start, week.week_end)!, items };
		})
		.filter(entry => entry.items.length > 0);
}

// --- Параметры адреса ---

export function weekdayParam(value: string | null | undefined): number | null {
	const weekday = Number(value);
	return Number.isInteger(weekday) && weekday >= 1 && weekday <= 7 ? weekday : null;
}

/** Неделю из адреса оставляем как есть; при смене спорта берём ближайшую доступную. */
export function resolveWeek(week: string | null, weeks: string[], keepWeek: boolean): string {
	if (week === null || (!keepWeek && !weeks.includes(week))) return weeks[0] ?? '';
	return week;
}

/** Параметры адреса: source, sport, week всегда; day и delay — если заданы. */
export function buildQuery(
	source: string,
	sport: string,
	week: string | null,
	day: number | null,
	delay: string | null,
): string {
	const params = new URLSearchParams();
	if (source) params.set('source', source);
	if (sport) params.set('sport', sport);
	if (week) params.set('week', week);
	if (day) params.set('day', String(day));
	if (delay) params.set('delay', delay);
	return params.toString();
}

function systemTimeZone(): string {
	return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
}

// --- События клика ---

/** Модификаторы клика оставляем браузеру: ссылка открывается как JSON в новой вкладке. */
export function isPlainClick(event: {
	defaultPrevented: boolean;
	button: number;
	metaKey: boolean;
	ctrlKey: boolean;
	shiftKey: boolean;
	altKey: boolean;
}): boolean {
	return !event.defaultPrevented && event.button === 0
		&& !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey;
}
