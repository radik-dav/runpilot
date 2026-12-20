// Показ величин контракта. Метры и секунды приходят без округления;
// до километров, минут и целых процентов округляется только здесь.

const formatNumber = new Intl.NumberFormat('ru-RU').format;
const utc = { timeZone: 'UTC' };
const dayMonth = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'long', ...utc });
const weekdayLong = new Intl.DateTimeFormat('ru-RU', { weekday: 'long', ...utc });

export const WEEKDAY_SHORT: string[] = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'];

export function toUtcDate(date: string | null | undefined): Date | null {
	const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date ?? '');
	return match ? new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]))) : null;
}

export function isMonday(date: string | null | undefined): boolean {
	return toUtcDate(date)?.getUTCDay() === 1;
}

export function addDays(date: string | null | undefined, days: number): string | null {
	const result = toUtcDate(date);
	if (!result) return null;
	result.setUTCDate(result.getUTCDate() + days);
	return result.toISOString().slice(0, 10);
}

export function formatKmValue(meters: number): string {
	return formatNumber(Math.round(meters / 1000));
}

export function formatKm(meters: number | null): string | null {
	if (meters === null) return null;
	return `${formatKmValue(meters)} км`;
}

export function formatSignedKm(meters: number | null): string | null {
	if (meters === null) return null;
	const km = roundAwayFromZero(meters / 1000);
	return `${sign(km)}${formatNumber(Math.abs(km))} км`;
}

export function formatSignedPercent(percent: number | null): string | null {
	if (percent === null) return null;
	const rounded = roundAwayFromZero(percent);
	return `${sign(rounded)}${formatNumber(Math.abs(rounded))} %`;
}

export function formatDuration(seconds: number | null): string | null {
	if (seconds === null) return null;
	const minutes = Math.round(seconds / 60);
	if (minutes === 0) return seconds > 0 ? 'менее минуты' : null;
	const hours = Math.floor(minutes / 60);
	const rest = minutes % 60;
	return [hours && `${hours} ч`, rest && `${rest} мин`].filter(Boolean).join(' ');
}

export function formatSessions(count: number): string {
	if (count === 0) return 'занятий не было';
	return `${count} ${plural(count, 'занятие', 'занятия', 'занятий')}`;
}

export function formatWeekRange(start: string | null | undefined, end: string | null | undefined): string {
	const first = toUtcDate(start);
	const last = toUtcDate(end);
	if (!first || !last) return String(start ?? '—');
	if (first.getUTCFullYear() === last.getUTCFullYear() && first.getUTCMonth() === last.getUTCMonth()) {
		return `${first.getUTCDate()}–${dayMonth.format(last)} ${last.getUTCFullYear()}`;
	}
	return `${dayMonth.format(first)} ${first.getUTCFullYear()} – ${dayMonth.format(last)} ${last.getUTCFullYear()}`;
}

export function formatDayMonth(date: string | null | undefined): string {
	const parsed = toUtcDate(date);
	return parsed ? dayMonth.format(parsed) : String(date ?? '—');
}

export function formatWeekday(date: string | null | undefined): string {
	const parsed = toUtcDate(date);
	return parsed ? capitalize(weekdayLong.format(parsed)) : String(date ?? '—');
}

export function formatTime(isoDateTime: string | null | undefined): string {
	const match = /T(\d{2}:\d{2})/.exec(isoDateTime ?? '');
	return match ? match[1] : '—';
}

export function formatDateTime(value: string, timeZone: string): string {
	const date = new Date(value);
	if (Number.isNaN(date.getTime())) return String(value);
	const options = { timeZone };
	const parts = new Intl.DateTimeFormat('ru-RU', {
		day: 'numeric', month: 'long', year: 'numeric', ...options,
	}).formatToParts(date);
	const get = (type: Intl.DateTimeFormatPartTypes): string =>
		parts.find(part => part.type === type)?.value ?? '';
	const time = new Intl.DateTimeFormat('ru-RU', { hour: '2-digit', minute: '2-digit', ...options }).format(date);
	return `${get('day')} ${get('month')} ${get('year')}, ${time}`;
}

export function formatGap(gap: { from: string | null | undefined; until: string | null | undefined }): string {
	const from = formatTime(gap.from);
	const until = formatTime(gap.until);
	if (from === '00:00' && until === '00:00') return 'нет данных за весь день';
	if (from === '00:00') return `нет данных до ${until}`;
	if (until === '00:00') return `нет данных с ${from}`;
	return `нет данных с ${from} до ${until}`;
}

function sign(value: number): string {
	if (value > 0) return '+';
	return value < 0 ? '−' : '';
}

// Половина уходит в сторону знака: Math.round отправляет её к плюс бесконечности,
// и тогда +500 м показываются как +1 км, а −500 м — как 0 км.
function roundAwayFromZero(value: number): number {
	return Math.sign(value) * Math.round(Math.abs(value));
}

function plural(count: number, one: string, few: string, many: string): string {
	const tail = count % 10;
	const head = count % 100;
	if (tail === 1 && head !== 11) return one;
	if (tail >= 2 && tail <= 4 && (head < 12 || head > 14)) return few;
	return many;
}

export function capitalize(text: string): string {
	return text.charAt(0).toUpperCase() + text.slice(1);
}
