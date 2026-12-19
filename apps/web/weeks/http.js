// Адаптер, читающий контракт из FastAPI. `delay` задерживает запрос в браузере
// и нужна только для проверки гонки быстрых переключений.
import { SourceError, delayFor, parseDelaySpec } from './adapter.js';
import { addDays, toUtcDate } from './format.js';

const WEEKS_URL = '/api/v1/weeks';

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const pad = value => String(value).padStart(2, '0');

/** Понедельники последних 52 завершённых недель по местному календарю, новый первым. */
export function completedWeeks(today = new Date()) {
  const local = `${today.getFullYear()}-${pad(today.getMonth() + 1)}-${pad(today.getDate())}`;
  const monday = addDays(local, -((toUtcDate(local).getUTCDay() + 6) % 7));
  // Текущая неделя ещё не завершена: последняя завершённая началась неделю назад.
  return Array.from({ length: 52 }, (_, index) => addDays(monday, -7 * (index + 1)));
}

export function createHttpAdapter({ delay = parseDelaySpec('') } = {}) {
  return {
    // Списка недель в контракте нет: календарь одинаков для любого вида спорта.
    listWeeks() {
      return Promise.resolve(completedWeeks());
    },
    async load(query) {
      await sleep(delayFor(delay, query));
      return request(`${WEEKS_URL}?${new URLSearchParams(query)}`);
    },
    loadActivity(url) {
      return request(url);
    },
  };
}

async function request(url) {
  let response;
  try {
    response = await fetch(url, { cache: 'no-store' });
  } catch {
    throw new SourceError({ hint: 'Нет соединения с сервером. Проверьте, что он запущен, и повторите попытку.' });
  }
  let body;
  try {
    body = await response.json();
  } catch {
    throw new SourceError({ hint: 'Сервер вернул ответ, который не удалось разобрать.' });
  }
  if (response.ok) return body;
  throw SourceError.fromResponse(response.status, body);
}
