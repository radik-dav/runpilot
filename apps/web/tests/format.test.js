// Показ величин weeks/format.js: округление только при показе.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  WEEKDAY_SHORT, addDays, capitalize, formatDateTime, formatDayMonth, formatDuration, formatGap, formatKm, formatKmValue,
  formatSessions, formatSignedKm, formatSignedPercent, formatTime, formatWeekRange, formatWeekday, isMonday, toUtcDate,
} from '../weeks/format.js';

// Разделитель групп в формате ru-RU зависит от версии ICU (NBSP или узкий NBSP).
const groups = value => value.replace(/[\u00a0\u202f]/g, ' ');

test('километры и проценты округляются только при показе', () => {
  assert.equal(formatKm(36000), '36 км');
  assert.equal(formatKm(31000), '31 км');
  assert.equal(formatKm(0), '0 км');
  assert.equal(formatKm(null), null);
  assert.equal(formatKmValue(9500), '10');
  assert.equal(formatKmValue(12500), '13');
  assert.equal(groups(formatKmValue(1234567)), '1 235');

  assert.equal(formatSignedKm(5000), '+5 км');
  assert.equal(formatSignedKm(-5000), '−5 км');
  assert.equal(formatSignedKm(0), '0 км');
  assert.equal(formatSignedKm(null), null);

  assert.equal(formatSignedPercent(16.129032258064516), '+16 %');
  assert.equal(formatSignedPercent(-10.0), '−10 %');
  assert.equal(formatSignedPercent(0), '0 %');
  assert.equal(formatSignedPercent(null), null);

  // Дробные километры округляются до целого, а не отбрасываются.
  assert.equal(formatKm(36500), '37 км');
  assert.equal(formatKm(36400), '36 км');
  assert.equal(formatSignedKm(600), '+1 км');
  assert.equal(formatSignedKm(500), '+1 км');
  assert.equal(formatSignedKm(-400), '0 км');
  assert.equal(formatSignedKm(-500), '−1 км');
  assert.equal(formatSignedKm(-600), '−1 км');
});

test('дробные проценты округляются до целого, а не отбрасываются', () => {
  assert.equal(formatSignedPercent(16.6), '+17 %');
  assert.equal(formatSignedPercent(16.4), '+16 %');
  assert.equal(formatSignedPercent(0.4), '0 %');
  assert.equal(formatSignedPercent(0.5), '+1 %');
  assert.equal(formatSignedPercent(-10.4), '−10 %');
  assert.equal(formatSignedPercent(-10.6), '−11 %');
  assert.equal(formatSignedPercent(-0.4), '0 %');
  assert.equal(formatSignedPercent(-0.5), '−1 %');
  assert.equal(formatSignedPercent(-0.6), '−1 %');
  assert.equal(formatSignedPercent(16.5), '+17 %');
  assert.equal(formatSignedPercent(-16.5), '−17 %');
});

test('знаковые величины округляются от нуля: половина уходит в сторону знака', () => {
  // Одинаковый по модулю показатель одинаков при любом знаке, меняется только знак.
  for (const meters of [500, 1500, 16500, 123500, 500500]) {
    const plus = formatSignedKm(meters);
    assert.ok(plus.startsWith('+'), String(meters));
    assert.equal(formatSignedKm(-meters), `−${plus.slice(1)}`, String(meters));
  }
  for (const percent of [0.5, 1.5, 16.5, 10.05, 123.475]) {
    const plus = formatSignedPercent(percent);
    assert.ok(plus.startsWith('+'), String(percent));
    assert.equal(formatSignedPercent(-percent), `−${plus.slice(1)}`, String(percent));
  }

  // Ноль остаётся без знака, как бы он ни получился.
  for (const value of [0, -0, 0.4, -0.4]) {
    assert.equal(formatSignedPercent(value), '0 %', String(value));
    assert.equal(formatSignedKm(value * 1000), '0 км', String(value));
  }

  // Значения демо и положительные дробные не меняются.
  assert.equal(formatSignedKm(5000), '+5 км');
  assert.equal(formatSignedKm(-5000), '−5 км');
  assert.equal(formatSignedKm(600), '+1 км');
  assert.equal(formatSignedPercent(16.129032258064516), '+16 %');
  assert.equal(formatSignedPercent(-10.0), '−10 %');
  assert.equal(formatSignedPercent(16.5), '+17 %');
  assert.equal(formatSignedPercent(16.6), '+17 %');
  assert.equal(formatSignedPercent(16.4), '+16 %');
});

test('длительности — в минутах и часах', () => {
  assert.equal(formatDuration(2520), '42 мин');
  assert.equal(formatDuration(12960), '3 ч 36 мин');
  assert.equal(formatDuration(3600), '1 ч');
  assert.equal(formatDuration(5400), '1 ч 30 мин');
  assert.equal(formatDuration(30), '1 мин');
  assert.equal(formatDuration(29), 'менее минуты');
  assert.equal(formatDuration(0), null);
  assert.equal(formatDuration(null), null);
});

test('число занятий склоняется по-русски', () => {
  assert.equal(formatSessions(0), 'занятий не было');
  assert.equal(formatSessions(1), '1 занятие');
  assert.equal(formatSessions(2), '2 занятия');
  assert.equal(formatSessions(5), '5 занятий');
  assert.equal(formatSessions(11), '11 занятий');
  assert.equal(formatSessions(21), '21 занятие');
});

test('даты, недели и дни недели', () => {
  assert.deepEqual(WEEKDAY_SHORT, ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']);
  assert.equal(formatWeekRange('2026-12-07', '2026-12-13'), '7–13 декабря 2026');
  assert.equal(formatWeekRange('2026-11-30', '2026-12-06'), '30 ноября 2026 – 6 декабря 2026');
  assert.equal(formatWeekRange('bad', 'bad'), 'bad');
  assert.equal(formatDayMonth('2026-12-08'), '8 декабря');
  assert.equal(formatWeekday('2026-12-08'), 'Вторник');
  assert.equal(formatWeekday('2026-12-07'), 'Понедельник');
  assert.equal(capitalize('неполное покрытие'), 'Неполное покрытие');
});

test('моменты времени — в заданной зоне', () => {
  assert.equal(formatTime('2026-12-08T07:00:00+03:00'), '07:00');
  assert.equal(formatTime(null), '—');
  assert.equal(formatDateTime('2026-12-18T12:00:00Z', 'Europe/Moscow'), '18 декабря 2026, 15:00');
  assert.equal(formatDateTime('2026-12-18T12:00:00Z', 'UTC'), '18 декабря 2026, 12:00');
  assert.equal(formatDateTime('не дата', 'UTC'), 'не дата');
});

test('пропуски описываются границами суток', () => {
  const day = '2026-10-24T';
  assert.equal(formatGap({ from: `${day}00:00:00+03:00`, until: '2026-10-25T00:00:00+03:00' }), 'нет данных за весь день');
  assert.equal(formatGap({ from: `${day}00:00:00+03:00`, until: `${day}12:00:00+03:00` }), 'нет данных до 12:00');
  assert.equal(formatGap({ from: `${day}15:00:00+03:00`, until: `${day}00:00:00+03:00` }), 'нет данных с 15:00');
  assert.equal(formatGap({ from: `${day}08:00:00+03:00`, until: `${day}12:00:00+03:00` }), 'нет данных с 08:00 до 12:00');
});

test('календарные даты считаются в UTC и не зависят от зоны процесса', () => {
  assert.equal(toUtcDate('2026-12-07').toISOString(), '2026-12-07T00:00:00.000Z');
  assert.equal(toUtcDate('2026-1-7'), null);
  assert.equal(toUtcDate(null), null);

  assert.equal(isMonday('2026-12-07'), true);
  assert.equal(isMonday('2026-12-08'), false);
  assert.equal(isMonday('не дата'), false);
  assert.equal(isMonday(null), false);

  assert.equal(addDays('2026-12-31', 1), '2027-01-01');
  assert.equal(addDays('2026-12-07', -7), '2026-11-30');
  assert.equal(addDays('2028-02-28', 1), '2028-02-29');
  assert.equal(addDays('2026-02-28', 1), '2026-03-01');
  assert.equal(addDays('не дата', 1), null);
});
