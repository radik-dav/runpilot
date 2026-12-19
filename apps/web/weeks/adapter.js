// Контракт источника данных для обзора недель. Представление работает только с ним
// и не знает, откуда приходят данные: из HTTP или из фикстур.

/**
 * Ошибка источника.
 *
 * @property {number} status HTTP-статус ответа; 0, если ответ не получен или не разобран
 * @property {object|null} envelope конверт контракта {"error": {code, message, details}} для 422, 404 и 503;
 *   иную форму ответа адаптер считает сбоем доставки
 * @property {string|null} code error.code из конверта
 * @property {*} details error.details из конверта
 * @property {string} hint пояснение адаптера, когда конверта нет
 */
export class SourceError extends Error {
  constructor({ status = 0, envelope = null, hint = '' }) {
    const error = envelope?.error ?? {};
    super(error.message ?? (hint || 'Источник данных недоступен'));
    this.name = 'SourceError';
    this.status = status;
    this.envelope = envelope;
    this.code = error.code ?? null;
    this.details = error.details ?? null;
    this.hint = hint;
  }

  /**
   * Ошибка из ответа сервера. Конверт принимается только в форме контракта
   * (docs/contracts/weeks.md, раздел 4); остальное — сбой доставки с общим состоянием и повтором.
   */
  static fromResponse(status, body) {
    const error = body?.error;
    // Форма контракта: непустые code и message, details — объект скаляров; единственный список — allowed.
    const valid = isRecord(error)
      && isText(error.code) && isText(error.message)
      && isRecord(error.details)
      && Object.entries(error.details).every(([name, value]) => (name === 'allowed' ? isList(value) : isScalar(value)));
    if (valid) return new SourceError({ status, envelope: body });
    return new SourceError({ hint: `Сервер вернул HTTP ${status} с ошибкой не в форме контракта.` });
  }
}

const isRecord = value => typeof value === 'object' && value !== null && !Array.isArray(value);
const isText = value => typeof value === 'string' && value !== '';
const isScalar = value => value === null || typeof value !== 'object';
const isList = value => Array.isArray(value) && value.every(item => typeof item === 'string');

/** @typedef {{source: string, sport: string, week: string}} WeeksQuery */

/**
 * @typedef {object} WeeksSource
 * @property {(sport?: string) => Promise<string[]>} listWeeks Понедельники завершённых недель,
 *   для которых у источника есть данные; новый — первым. Без аргумента — все недели.
 * @property {(query: WeeksQuery) => Promise<object>} load Тело ответа 200 контракта
 *   docs/contracts/weeks.md. Для 422, 404 и 503 промис отвергается с SourceError,
 *   у которого envelope содержит {"error": {...}} в форме контракта.
 * @property {(url: string) => Promise<object>} loadActivity Карточка занятия по ссылке
 *   `activities[].url` — элемент той же формы, что в `weeks.*.activities`.
 *   Для 404 промис отвергается с SourceError.
 */

/**
 * Задержка ответов — только для проверки гонки запросов.
 *
 * @typedef {{default: number, rules: Map<string, number>}} DelaySpec
 */

/** "800" — задержка всех ответов; "run:4000,bike:200" — отдельная для спорта, недели или источника. */
export function parseDelaySpec(spec) {
  const delay = { default: 0, rules: new Map() };
  for (const token of (spec ?? '').split(',')) {
    const [key, value] = token.split(':');
    const ms = Number(value ?? key);
    if (!Number.isInteger(ms) || ms < 0) continue;
    if (value === undefined) delay.default = ms;
    else delay.rules.set(key, ms);
  }
  return delay;
}

/** Задержка запроса: правило недели, затем спорта, источника и общее. */
export function delayFor(delay, { source, sport, week }) {
  return delay.rules.get(week) ?? delay.rules.get(sport) ?? delay.rules.get(source) ?? delay.default;
}
