// Представление: превращает состояние приложения в DOM.
// Все числа берёт из тела контракта и не знает, откуда оно пришло.
import {
  WEEKDAY_SHORT, addDays, capitalize, formatDateTime, formatDayMonth, formatDuration, formatGap, formatKm, formatKmValue,
  formatSessions, formatSignedKm, formatSignedPercent, formatTime, formatWeekRange, formatWeekday, isMonday,
} from './format.js';

const SPORT_LABELS = { run: 'Бег', bike: 'Велосипед' };
const WEEK_LABELS = { current: 'Выбранная неделя', previous: 'Предыдущая неделя' };
const REASON_LABELS = { incomplete_coverage: 'неполное покрытие истории', unknown_distance: 'занятие без дистанции' };
const ERROR_KINDS = { 422: 'invalid', 404: 'missing', 503: 'unavailable' };
const ERROR_TITLES = {
  invalid: 'Неверный параметр запроса',
  missing: 'Источник не найден',
  unavailable: 'Источник временно недоступен',
  failed: 'Не удалось загрузить данные',
};
const ROLES = ['current', 'previous'];
const ACTIVITY_PATH = '/api/v1/activities/';

export function renderControls(controls, state) {
  const { sport, week, source } = state.query;
  for (const radio of controls.radios) radio.checked = radio.value === sport;
  const options = state.weeks.map(value => h('option', { value }, formatWeekRange(value, addDays(value, 6))));
  if (week && state.weeks.length > 0 && !state.weeks.includes(week)) options.push(h('option', { value: week }, week));
  controls.week.replaceChildren(...options);
  controls.week.value = week ?? '';
  controls.week.disabled = options.length === 0;
  controls.sourceName.textContent = source;
  controls.sourceBadge.hidden = source !== state.defaultSource;
}

export function mountResult(root, { onToggleDay, onRetry, onResetSource }) {
  let ready = null;
  // Кнопка действия исчезает при перерисовке; после загрузки фокус возвращается к ней же.
  let pendingAction = null;

  root.addEventListener('click', event => {
    const button = event.target.closest('button');
    if (!button || !root.contains(button)) return;
    if (button.classList.contains('day')) onToggleDay(Number(button.dataset.weekday));
    else if (button.dataset.action === 'retry') onRetry();
    else if (button.dataset.action === 'reset-source') onResetSource();
  });

  function selectDay(weekday) {
    if (!ready) return;
    for (const button of ready.dayButtons) {
      button.setAttribute('aria-expanded', String(Number(button.dataset.weekday) === weekday));
    }
    fillDayDetails(ready.details, ready.weeks, weekday);
    if (weekday !== null) {
      // Занятия раскрываются под графиком: показываем их, иначе на невысоком экране нажатие выглядит бесполезным.
      ready.details.scrollIntoView({ block: 'nearest', behavior: reducedMotion() ? 'auto' : 'smooth' });
    }
  }

  function render(state) {
    const active = document.activeElement;
    const inside = root.contains(active);
    if (!inside) pendingAction = null;
    else if (active.dataset?.action) pendingAction = active.dataset.action;
    ready = null;
    root.setAttribute('aria-busy', String(state.status === 'loading'));
    root.replaceChildren(...build(state));
    if (state.status === 'ready') {
      ready = { weeks: state.body.weeks, dayButtons: [...root.querySelectorAll('.day')], details: root.querySelector('#day-details') };
    }
    if (!inside) return;
    // Во время загрузки кнопки ещё нет: фокус на области результата, а ожидание кнопки сохраняется.
    const target = pendingAction && root.querySelector(`[data-action="${pendingAction}"]`);
    if (target || state.status !== 'loading') pendingAction = null;
    (target ?? root).focus({ preventScroll: true });
  }

  return { render, selectDay };
}

// Текст для экранного диктора: итог запроса без визуального оформления.
export function describeState(state) {
  const request = requestLabel(state.query);
  if (state.status === 'loading') return `Загрузка: ${request}.`;
  if (state.status === 'error') return `${errorTitle(state.error)}. ${errorText(state.error)}`;
  const { weeks, comparison } = state.body;
  if (isEmpty(weeks)) return `${request}. Данных за эту неделю нет.`;
  const total = week => formatKm(week.total_m) ?? 'итог неизвестен';
  const change = comparison.dynamics_available ? `Разница ${formatSignedKm(comparison.change_m)}` : 'Вывод о динамике недоступен';
  return `${request}. ${WEEK_LABELS.current}: ${total(weeks.current)}, ${WEEK_LABELS.previous.toLowerCase()}: ${total(weeks.previous)}. ${change}.`;
}

function build(state) {
  if (state.status === 'loading') return [buildLoading(state)];
  if (state.status === 'error') return [buildError(state)];
  const { body, selectedDay } = state;
  if (isEmpty(body.weeks)) return [buildEmpty(body)];
  const details = h('section', { class: 'card day-details', id: 'day-details' });
  fillDayDetails(details, body.weeks, selectedDay);
  return [buildSummary(body), buildChart(body, selectedDay), details, buildTable(body.weeks)];
}

// Об обеих неделях источнику неизвестно ничего: ни покрытия, ни занятий.
function isEmpty(weeks) {
  return ROLES.every(role => weeks[role].days.every(day => day.state === 'missing'));
}

function buildEmpty(body) {
  return h('section', { class: 'state', 'aria-labelledby': 'empty-title' },
    h('h2', { class: 'state__title', id: 'empty-title' }, 'Данных за эту неделю нет'),
    h('p', { class: 'state__text' }, `Источник ${body.source} не подтвердил ни одного дня и не передал занятий ни за эту неделю, ни за предыдущую. Выберите другую неделю или вид спорта.`),
    h('p', { class: 'state__meta' }, requestLabel({ sport: body.sport, week: body.weeks.current.week_start })));
}

function buildSummary(body) {
  const { weeks, comparison } = body;
  return h('section', { class: 'card', 'aria-labelledby': 'summary-title' },
    h('h2', { class: 'card__title', id: 'summary-title' }, `${sportLabel(body.sport)} · ${formatWeekRange(weeks.current.week_start, weeks.current.week_end)}`),
    h('p', { class: 'card__meta' }, `Часовой пояс ${body.timezone} · данные на ${formatDateTime(body.as_of, body.timezone)}`),
    h('div', { class: 'tiles' },
      buildWeekTile(weeks, 'current'),
      buildWeekTile(weeks, 'previous'),
      buildChangeTile(comparison, weeks.previous)),
    comparison.dynamics_available ? null : buildNotice(weeks));
}

function tileText(label, ...lines) {
  return h('div', { class: 'tile__text' },
    h('span', { class: 'tile__label' }, label),
    lines.map(line => h('span', { class: 'tile__meta' }, line)));
}

function buildWeekTile(weeks, role) {
  const week = weeks[role];
  const known = week.total_m !== null;
  const meta = [formatSessions(week.sessions), formatDuration(week.duration_s)];
  if (week.coverage_status !== 'complete') meta.push(`покрыто ${week.covered_days} из 7 дней`);
  return h('div', { class: known ? 'tile' : 'tile tile--empty' },
    tileText(WEEK_LABELS[role], formatWeekRange(week.week_start, week.week_end), meta.filter(Boolean).join(' · ')),
    h('p', { class: known ? 'tile__value' : 'tile__value tile__value--empty' }, known ? formatKm(week.total_m) : 'Итог неизвестен'),
    known ? null : h('p', { class: 'tile__note' }, unknownTotalReason(week)));
}

function buildChangeTile(comparison, previous) {
  const label = 'Разница с предыдущей неделей';
  if (!comparison.dynamics_available || comparison.change_m === null) {
    const reasons = comparison.unavailable_reasons.map(reason => REASON_LABELS[reason] ?? reason);
    return h('div', { class: 'tile tile--empty' },
      tileText(label),
      h('p', { class: 'tile__value tile__value--empty' }, 'Недоступна'),
      h('p', { class: 'tile__note' }, `Вывод о динамике недоступен: ${reasons.join(', ')}.`));
  }
  const percent = comparison.change_percent !== null
    ? `${formatSignedPercent(comparison.change_percent)} к предыдущей неделе`
    : previous.total_m === 0
      ? `Процент не показан: на предыдущей неделе дистанция была ${formatKm(previous.total_m)}`
      : 'Процент недоступен';
  return h('div', { class: 'tile' },
    tileText(label),
    h('p', { class: 'tile__value' }, formatSignedKm(comparison.change_m)),
    h('p', { class: 'tile__note' }, percent));
}

function buildNotice(weeks) {
  const entries = ROLES.map(role => {
    const items = weeks[role].days
      .filter(day => day.state === 'missing' || day.state === 'partial')
      .map(day => `${formatWeekday(day.date).toLowerCase()} ${formatDayMonth(day.date)} — ${dayProblem(day)}`);
    return { label: WEEK_LABELS[role], range: weekRange(weeks[role]), items };
  }).filter(entry => entry.items.length > 0);
  return h('div', { class: 'notice' },
    warningIcon(),
    h('div', null,
      h('p', { class: 'notice__title' }, 'Данные неполные: вывод о динамике недоступен'),
      entries.length
        ? h('ul', { class: 'notice__list' }, entries.map(entry => h('li', null, `${entry.label} (${entry.range}): ${entry.items.join('; ')}.`)))
        : null));
}

function buildChart(body, selectedDay) {
  const { weeks } = body;
  const max = Math.max(0, ...ROLES.flatMap(role => weeks[role].days.map(day => day.distance_m ?? 0))) || 1;
  return h('section', { class: 'card', 'aria-labelledby': 'chart-title' },
    h('div', { class: 'chart__head' },
      h('h2', { class: 'card__title', id: 'chart-title' }, 'Дистанция по дням, км'),
      h('ul', { class: 'legend' }, ROLES.map(role => h('li', { class: 'legend__item' }, swatch(role), WEEK_LABELS[role])))),
    h('p', { class: 'card__meta' }, 'Нажмите на день, чтобы увидеть занятия обеих недель.'),
    h('div', { class: 'plot' }, dayPairs(weeks).map(pair => buildDay(pair, max, selectedDay))),
    h('p', { class: 'key' }, '0 — подтверждённый день отдыха, ? — данных нет или они неполные.'));
}

function buildDay({ current, previous }, max, selectedDay) {
  const name = `${formatWeekday(current.date)}, ${formatDayMonth(current.date)}. `
    + `${WEEK_LABELS.current}: ${daySpeech(current)}. `
    + `${WEEK_LABELS.previous}, ${formatDayMonth(previous.date)}: ${daySpeech(previous)}.`;
  return h('button', { type: 'button', class: 'day', 'data-weekday': current.weekday, 'aria-expanded': String(current.weekday === selectedDay), 'aria-controls': 'day-details' },
    h('span', { class: 'vh' }, name),
    h('span', { class: 'day__plot', 'aria-hidden': 'true' }, buildCell('current', current, max), buildCell('previous', previous, max)),
    h('span', { class: 'day__name', 'aria-hidden': 'true' }, WEEKDAY_SHORT[current.weekday - 1]));
}

function buildCell(role, day, max) {
  if (day.distance_m === null) {
    return h('span', { class: `cell cell--${role}` }, h('span', { class: 'cell__value' }, '?'), h('span', { class: 'bar bar--unknown' }));
  }
  return h('span', { class: `cell cell--${role}` },
    h('span', { class: 'cell__value' }, formatKmValue(day.distance_m)),
    h('span', { class: 'bar', style: { '--v': day.distance_m / max } }));
}

function buildTable(weeks) {
  return h('details', { class: 'table-view' },
    h('summary', null, h('span', { class: 'when-closed' }, 'Показать таблицей'), h('span', { class: 'when-open' }, 'Скрыть таблицу')),
    h('table', null,
      h('caption', { class: 'vh' }, 'Дистанция по дням, км'),
      h('thead', null, h('tr', null,
        h('th', { scope: 'col' }, 'День'),
        ROLES.map(role => h('th', { scope: 'col' }, `${WEEK_LABELS[role]}, ${weekRange(weeks[role])}`)))),
      h('tbody', null, dayPairs(weeks).map(({ current, previous }) => h('tr', null,
        h('th', { scope: 'row' }, `${WEEKDAY_SHORT[current.weekday - 1]}, ${formatDayMonth(current.date)}`),
        h('td', null, cellText(current)),
        h('td', null, cellText(previous)))))));
}

function fillDayDetails(details, weeks, weekday) {
  details.replaceChildren();
  details.hidden = weekday === null;
  if (weekday === null) {
    details.removeAttribute('aria-labelledby');
    return;
  }
  const day = role => weeks[role].days.find(item => item.weekday === weekday);
  details.setAttribute('aria-labelledby', 'day-title');
  details.append(
    h('h2', { class: 'card__title', id: 'day-title' }, formatWeekday(day('current').date)),
    h('div', { class: 'day-sides' }, ROLES.map(role => buildDaySide(weeks, role, day(role)))));
}

function buildDaySide(weeks, role, day) {
  // Контракт исключает ссылки на отсутствующие занятия, но представление на них не падает.
  const sessions = day.activity_ids
    .map(id => weeks[role].activities.find(activity => activity.id === id))
    .filter(activity => activity !== undefined);
  return h('div', { class: 'day-side' },
    h('h3', { class: 'day-side__title' }, swatch(role), `${WEEK_LABELS[role]} · ${formatDayMonth(day.date)}`),
    h('p', { class: 'day-side__summary' }, daySummary(day)),
    sessions.length ? h('ul', { class: 'sessions' }, sessions.map(activity => h('li', null, sessionLink(activity, day.date)))) : null);
}

function sessionLink(activity, date) {
  const parts = [
    formatTime(activity.started_at),
    formatKm(activity.distance_m) ?? 'дистанция неизвестна',
    formatDuration(activity.duration_s) ?? 'длительность неизвестна',
  ];
  const label = [h('span', { class: 'vh' }, `${formatWeekday(date)}, ${formatDayMonth(date)}: `), parts.join(' · ')];
  // Ссылкой допускается только путь занятия с тем же id в своём источнике; остальное показываем текстом.
  return typeof activity.id === 'string' && activity.url === `${ACTIVITY_PATH}${activity.id}`
    ? h('a', { href: activity.url }, ...label)
    : h('span', { class: 'session' }, ...label);
}

/** Содержимое диалога занятия, пока карточка загружается. */
export function buildActivityPending() {
  return [
    h('h2', { class: 'card__title', id: 'activity-title' }, 'Занятие'),
    h('p', { class: 'state__meta' }, 'Загрузка…'),
  ];
}

/** Карточка занятия: тело `GET /api/v1/activities/{id}`, начало — в зоне профиля. */
export function buildActivity(activity, timeZone) {
  const distance = formatKm(activity.distance_m) ?? 'дистанция неизвестна';
  return [
    h('h2', { class: 'card__title', id: 'activity-title' }, `${sportLabel(activity.sport)} · ${distance}`),
    h('dl', { class: 'state__facts' },
      h('dt', null, 'Начало'),
      h('dd', null, `${formatWeekday(activity.started_at.slice(0, 10))}, ${formatDateTime(activity.started_at_utc, timeZone)}`),
      h('dt', null, 'Длительность'),
      h('dd', null, formatDuration(activity.duration_s) ?? 'длительность неизвестна'),
      h('dt', null, 'Источник'),
      h('dd', null, activity.source)),
  ];
}

/** Содержимое диалога занятия, когда карточку получить не удалось. */
export function buildActivityFailure(error) {
  return [
    h('h2', { class: 'card__title', id: 'activity-title' }, 'Занятие недоступно'),
    h('p', { class: 'state__text' }, errorText(error)),
  ];
}

function buildLoading(state) {
  return h('div', { class: 'state' },
    h('span', { class: 'spinner', 'aria-hidden': 'true' }),
    h('h2', { class: 'state__title' }, 'Загрузка…'),
    h('p', { class: 'state__meta' }, requestLabel(state.query)));
}

function buildError(state) {
  const error = state.error;
  const kind = ERROR_KINDS[error.status] ?? 'failed';
  const details = error.details ?? {};
  const facts = [];
  if (kind === 'invalid') {
    const value = [details.field, details.value !== undefined ? `= ${details.value}` : '', details.allowed ? `(поддерживается: ${details.allowed.join(', ')})` : ''];
    if (details.field) facts.push(['Параметр', value.filter(Boolean).join(' ')]);
    if (details.reason) facts.push(['Причина', details.reason === 'not_monday' ? 'дата не является понедельником' : 'неверный формат, ожидается YYYY-MM-DD']);
  }
  if (details.source !== undefined) facts.push(['Источник', details.source]);
  if (error.code === 'source_unavailable') {
    facts.push(['Последний успешный обмен', details.last_success_at ? formatDateTime(details.last_success_at) : 'нет']);
  }
  const hint = errorHint(error, kind);
  return h('div', { class: 'state state--error' },
    h('span', { class: 'state__icon' }, warningIcon()),
    h('h2', { class: 'state__title' }, errorTitle(error)),
    h('p', { class: 'state__text' }, errorText(error)),
    h('p', { class: 'state__meta' }, requestLabel(state.query)),
    facts.length ? h('dl', { class: 'state__facts' }, facts.flatMap(([term, value]) => [h('dt', null, term), h('dd', null, value)])) : null,
    hint ? h('p', { class: 'state__text' }, hint) : null,
    h('div', { class: 'actions' },
      kind === 'unavailable' || kind === 'failed'
        ? h('button', { type: 'button', class: 'btn', 'data-action': 'retry' }, 'Повторить')
        : null,
      state.query.source !== state.defaultSource
        ? h('button', { type: 'button', class: 'btn btn--secondary', 'data-action': 'reset-source' }, `Вернуться к источнику ${state.defaultSource}`)
        : null),
    error.status ? h('p', { class: 'state__code' }, `${error.status} · ${error.code}`) : null);
}

function errorTitle(error) {
  return ERROR_TITLES[ERROR_KINDS[error.status] ?? 'failed'];
}

function errorText(error) {
  return error.envelope ? error.message : error.hint || 'Ответ источника не получен.';
}

// Когда адаптер сам объяснил сбой, общая подсказка о подключении не нужна.
function errorHint(error, kind) {
  if (kind === 'invalid') {
    if (error.code === 'invalid_week') return 'Выберите понедельник в списке недель.';
    if (error.code === 'invalid_sport') return 'Выберите бег или велосипед.';
    return 'Исправьте параметры запроса в адресе страницы.';
  }
  if (kind === 'missing') return 'Источник недоступен текущему профилю.';
  if (kind === 'unavailable') return 'Повторите попытку позже.';
  return error.hint ? '' : 'Проверьте подключение и повторите попытку.';
}

function requestLabel({ sport, week }) {
  // Неделю, которая не понедельник, показываем как есть: диапазон из неё получился бы обманчивым.
  const label = week ? (isMonday(week) ? formatWeekRange(week, addDays(week, 6)) : week) : 'не выбрана';
  return `${sportLabel(sport)}, неделя ${label}`;
}

function sportLabel(sport) {
  return SPORT_LABELS[sport] ?? `вид спорта «${sport}»`;
}

function reducedMotion() {
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

function weekRange(week) {
  return formatWeekRange(week.week_start, week.week_end);
}

// Пары «выбранная неделя / предыдущая» по ISO-номеру дня недели.
function dayPairs(weeks) {
  return weeks.current.days.map(day => ({ current: day, previous: weeks.previous.days.find(other => other.weekday === day.weekday) }));
}

function unknownTotalReason(week) {
  const reasons = [];
  if (week.coverage_status !== 'complete') reasons.push(`неполное покрытие — ${week.covered_days} из 7 дней`);
  const unknown = week.activities.filter(activity => activity.distance_m === null).length;
  if (unknown) reasons.push(unknown === 1 ? 'у одного занятия нет дистанции' : `у ${unknown} занятий нет дистанции`);
  return reasons.length ? `${capitalize(reasons.join(', '))}.` : 'Дистанция не подтверждена.';
}

function unknownDistance(count) {
  return count === 1 ? 'у занятия нет дистанции' : `у ${count} занятий нет дистанции`;
}

function dayProblem(day) {
  if (day.state === 'missing') return 'нет данных за весь день';
  return day.gaps.length ? day.gaps.map(formatGap).join(', ') : unknownDistance(day.sessions);
}

function daySummary(day) {
  if (day.state === 'active') {
    return [formatKm(day.distance_m), formatSessions(day.sessions), formatDuration(day.duration_s)].filter(Boolean).join(' · ');
  }
  if (day.state === 'rest') return 'День отдыха: занятий не было, данные за день полные.';
  if (day.state === 'missing') return 'Нет данных за весь день: история не синхронизирована.';
  return `Дистанция дня неизвестна: ${dayProblem(day)}. Известно занятий: ${day.sessions}`
    + `${day.duration_s ? ` · ${formatDuration(day.duration_s)}` : ''}.`;
}

function daySpeech(day) {
  if (day.state === 'active') return [formatKm(day.distance_m), day.sessions > 1 ? formatSessions(day.sessions) : ''].filter(Boolean).join(', ');
  if (day.state === 'rest') return 'день отдыха';
  if (day.state === 'missing') return 'нет данных за весь день';
  return 'дистанция неизвестна, данные неполные';
}

function cellText(day) {
  if (day.state === 'active') return formatKm(day.distance_m);
  if (day.state === 'rest') return `${formatKm(day.distance_m)}, отдых`;
  if (day.state === 'missing') return 'нет данных';
  return day.gaps.length ? 'неполные данные' : 'дистанция неизвестна';
}

function swatch(role) {
  return h('span', { class: `swatch swatch--${role}`, 'aria-hidden': 'true' });
}

function warningIcon() {
  return h('svg', { class: 'icon', viewBox: '0 0 24 24', width: '22', height: '22', fill: 'none', stroke: 'currentColor', 'stroke-width': '2', 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true' },
    h('path', { d: 'M12 3.5 2.6 19.6a.9.9 0 0 0 .8 1.4h17.2a.9.9 0 0 0 .8-1.4L12 3.5z' }),
    h('path', { d: 'M12 10v4.5' }),
    h('path', { d: 'M12 17.8h.01' }));
}

const SVG_NS = 'http://www.w3.org/2000/svg';
const SVG_TAGS = new Set(['svg', 'path']);

function h(tag, attrs, ...children) {
  const node = SVG_TAGS.has(tag) ? document.createElementNS(SVG_NS, tag) : document.createElement(tag);
  for (const [name, value] of Object.entries(attrs ?? {})) {
    if (value === null || value === undefined || value === false) continue;
    if (name === 'style') {
      for (const [property, propertyValue] of Object.entries(value)) node.style.setProperty(property, propertyValue);
    } else {
      node.setAttribute(name, String(value));
    }
  }
  node.append(...children.flat(Infinity).filter(child => child !== null && child !== undefined && child !== false));
  return node;
}
