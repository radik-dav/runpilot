// Показ величин контракта. Метры и секунды приходят без округления;
// до километров, минут и целых процентов округляется только здесь.

const formatNumber = new Intl.NumberFormat('ru-RU').format;
const utc = { timeZone: 'UTC' };
const dayMonth = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'long', ...utc });
const weekdayLong = new Intl.DateTimeFormat('ru-RU', { weekday: 'long', ...utc });

export const WEEKDAY_SHORT = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'];

export function toUtcDate(date) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date ?? '');
  return match ? new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]))) : null;
}

export function isMonday(date) {
  return toUtcDate(date)?.getUTCDay() === 1;
}

export function addDays(date, days) {
  const result = toUtcDate(date);
  if (!result) return null;
  result.setUTCDate(result.getUTCDate() + days);
  return result.toISOString().slice(0, 10);
}

export function formatKmValue(meters) {
  return formatNumber(Math.round(meters / 1000));
}

export function formatKm(meters) {
  if (meters === null) return null;
  return `${formatKmValue(meters)} км`;
}

export function formatSignedKm(meters) {
  if (meters === null) return null;
  const km = roundAwayFromZero(meters / 1000);
  return `${sign(km)}${formatNumber(Math.abs(km))} км`;
}

export function formatSignedPercent(percent) {
  if (percent === null) return null;
  const rounded = roundAwayFromZero(percent);
  return `${sign(rounded)}${formatNumber(Math.abs(rounded))} %`;
}

export function formatDuration(seconds) {
  if (seconds === null) return null;
  const minutes = Math.round(seconds / 60);
  if (minutes === 0) return seconds > 0 ? 'менее минуты' : null;
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return [hours && `${hours} ч`, rest && `${rest} мин`].filter(Boolean).join(' ');
}

export function formatSessions(count) {
  if (count === 0) return 'занятий не было';
  return `${count} ${plural(count, 'занятие', 'занятия', 'занятий')}`;
}

export function formatWeekRange(start, end) {
  const first = toUtcDate(start);
  const last = toUtcDate(end);
  if (!first || !last) return String(start ?? '—');
  if (first.getUTCFullYear() === last.getUTCFullYear() && first.getUTCMonth() === last.getUTCMonth()) {
    return `${first.getUTCDate()}–${dayMonth.format(last)} ${last.getUTCFullYear()}`;
  }
  return `${dayMonth.format(first)} ${first.getUTCFullYear()} – ${dayMonth.format(last)} ${last.getUTCFullYear()}`;
}

export function formatDayMonth(date) {
  const parsed = toUtcDate(date);
  return parsed ? dayMonth.format(parsed) : String(date ?? '—');
}

export function formatWeekday(date) {
  const parsed = toUtcDate(date);
  return parsed ? capitalize(weekdayLong.format(parsed)) : String(date ?? '—');
}

export function formatTime(isoDateTime) {
  const match = /T(\d{2}:\d{2})/.exec(isoDateTime ?? '');
  return match ? match[1] : '—';
}

export function formatDateTime(value, timeZone) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  const options = { timeZone };
  const parts = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'long', year: 'numeric', ...options }).formatToParts(date);
  const get = type => parts.find(part => part.type === type)?.value ?? '';
  const time = new Intl.DateTimeFormat('ru-RU', { hour: '2-digit', minute: '2-digit', ...options }).format(date);
  return `${get('day')} ${get('month')} ${get('year')}, ${time}`;
}

export function formatGap(gap) {
  const from = formatTime(gap.from);
  const until = formatTime(gap.until);
  if (from === '00:00' && until === '00:00') return 'нет данных за весь день';
  if (from === '00:00') return `нет данных до ${until}`;
  if (until === '00:00') return `нет данных с ${from}`;
  return `нет данных с ${from} до ${until}`;
}

function sign(value) {
  if (value > 0) return '+';
  return value < 0 ? '−' : '';
}

// Половина уходит в сторону знака: Math.round отправляет её к плюс бесконечности,
// и тогда +500 м показываются как +1 км, а −500 м — как 0 км.
function roundAwayFromZero(value) {
  return Math.sign(value) * Math.round(Math.abs(value));
}

function plural(count, one, few, many) {
  const tail = count % 10;
  const head = count % 100;
  if (tail === 1 && head !== 11) return one;
  if (tail >= 2 && tail <= 4 && (head < 12 || head > 14)) return few;
  return many;
}

export function capitalize(text) {
  return text.charAt(0).toUpperCase() + text.slice(1);
}
