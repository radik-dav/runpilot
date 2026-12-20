// Календарь завершённых недель по местному времени браузера.
import { addDays, toUtcDate } from './format.ts';

const pad = (value: number): string => String(value).padStart(2, '0');

function localDate(today: Date): string {
	return `${today.getFullYear()}-${pad(today.getMonth() + 1)}-${pad(today.getDate())}`;
}

// Понедельник недели, к которой относится локальная дата (0 — у понедельника, 6 — у воскресенья).
function mondayOf(today: Date): string {
	const local = localDate(today);
	const offset = (toUtcDate(local)!.getUTCDay() + 6) % 7;
	return addDays(local, -offset)!;
}

/** Понедельники последних 52 завершённых недель по местному календарю, новый первым. */
export function completedWeeks(today = new Date()): string[] {
	const monday = mondayOf(today);
	// Текущая неделя ещё не завершена: последняя завершённая началась неделю назад.
	return Array.from({ length: 52 }, (_, index) => addDays(monday, -7 * (index + 1))!);
}

/** Неделя по умолчанию: понедельник текущей недели минус 7 дней. */
export function defaultWeek(today = new Date()): string {
	return addDays(mondayOf(today), -7)!;
}
