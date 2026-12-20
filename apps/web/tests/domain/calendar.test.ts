// Календарь calendar.ts: 52 понедельника и неделя по умолчанию по местной дате.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { completedWeeks, defaultWeek } from '../../src/lib/domain/calendar.ts';
import { toUtcDate } from '../../src/lib/domain/format.ts';

const WEEK = 7 * 24 * 60 * 60 * 1000;

// Локальная дата — как new Date() в браузере: результат не зависит от зоны процесса.
const day = (year: number, month: number, date: number, hours = 0, minutes = 0): Date =>
	new Date(year, month - 1, date, hours, minutes);

function checkWeeks(today: Date, first: string): void {
	const weeks = completedWeeks(today);
	assert.equal(weeks.length, 52, String(today));
	assert.equal(weeks[0], first, String(today));
	assert.equal(new Set(weeks).size, 52, String(today));
	weeks.forEach((week, index) => {
		assert.equal(toUtcDate(week)?.getUTCDay(), 1, `${week} — не понедельник`);
		if (index) {
			assert.equal(
				(toUtcDate(weeks[index - 1])?.getTime() ?? 0) - (toUtcDate(week)?.getTime() ?? 0),
				WEEK,
				`${weeks[index]} идёт не через 7 дней после ${weeks[index - 1]}`,
			);
		}
	});
}

test('completedWeeks: 52 понедельника, первый — неделя перед неделей today', () => {
	checkWeeks(day(2026, 12, 20), '2026-12-07'); // воскресенье
	checkWeeks(day(2026, 12, 21), '2026-12-14'); // понедельник
	checkWeeks(day(2026, 12, 19), '2026-12-07'); // суббота
	checkWeeks(day(2026, 12, 21, 0, 5), '2026-12-14'); // только что наступил понедельник
	checkWeeks(day(2026, 12, 20, 23, 59), '2026-12-07'); // последняя минута воскресенья
});

test('completedWeeks на границе месяца и года', () => {
	checkWeeks(day(2026, 11, 1), '2026-10-19'); // воскресенье 1 ноября: текущая неделя началась в октябре
	checkWeeks(day(2026, 6, 1), '2026-05-25'); // понедельник 1 июня
	checkWeeks(day(2027, 1, 1), '2026-12-21'); // 1 января 2027: последняя завершённая неделя — в прошлом году
	checkWeeks(day(2026, 12, 31), '2026-12-21');
	checkWeeks(day(2028, 2, 29), '2028-02-21'); // високосный день внутри текущей недели
	assert.equal(completedWeeks(day(2027, 1, 1)).at(-1), '2025-12-29');
});

test('defaultWeek: понедельник текущей недели минус 7 дней', () => {
	assert.equal(defaultWeek(day(2026, 12, 20)), '2026-12-07'); // воскресенье
	assert.equal(defaultWeek(day(2026, 12, 21)), '2026-12-14'); // понедельник
	assert.equal(defaultWeek(day(2026, 12, 19)), '2026-12-07'); // суббота
});

test('defaultWeek совпадает с первой неделей списка', () => {
	for (const today of [day(2026, 12, 20), day(2026, 12, 21), day(2027, 1, 1), day(2028, 2, 29)]) {
		assert.equal(defaultWeek(today), completedWeeks(today)[0], String(today));
	}
});
