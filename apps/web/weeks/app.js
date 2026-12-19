// Управление: параметры адреса, порядок запросов и связь адаптера с представлением.
import { SourceError, parseDelaySpec } from './adapter.js';
import { createHttpAdapter } from './http.js';
import { mountActivity } from './activity.js';
import { describeState, mountResult, renderControls } from './view.js';

const params = new URLSearchParams(location.search);
const DEFAULT_SOURCE = 'demo';

// Точка выбора адаптера данных. Откат на фикстуры: импортировать createFixtureAdapter
// из './fixtures.js' и вызвать его здесь вместо createHttpAdapter.
const dataSource = createHttpAdapter({ delay: parseDelaySpec(params.get('delay')) });

const controls = {
  radios: [...document.querySelectorAll('input[name="sport"]')],
  week: document.querySelector('#week'),
  sourceName: document.querySelector('#source-name'),
  sourceBadge: document.querySelector('#source-badge'),
};
const live = { status: document.querySelector('#status'), alert: document.querySelector('#alert') };

const state = {
  query: { source: params.get('source') || DEFAULT_SOURCE, sport: params.get('sport') || 'run', week: params.get('week') },
  defaultSource: DEFAULT_SOURCE,
  weeks: [],
  status: 'loading',
  body: null,
  error: null,
  selectedDay: weekdayParam(params.get('day')),
};

// Номер последнего действия. Ответ или список недель с меньшим номером устарел и отбрасывается.
let sequence = 0;

const result = mountResult(document.querySelector('#result'), {
  onToggleDay(weekday) {
    state.selectedDay = state.selectedDay === weekday ? null : weekday;
    result.selectDay(state.selectedDay);
    writeUrl();
  },
  onRetry: () => select({}, { keepWeek: true }),
  onResetSource: () => select({ source: state.defaultSource }, { keepWeek: false }),
});

mountActivity(document.querySelector('#activity'), {
  load: url => dataSource.loadActivity(url),
  timeZone: () => state.body?.timezone,
});

for (const radio of controls.radios) {
  radio.addEventListener('change', () => select({ sport: radio.value }, { keepWeek: false }));
}
controls.week.addEventListener('change', () => select({ week: controls.week.value }, { keepWeek: true }));

select({}, { keepWeek: true });

async function select(change, { keepWeek }) {
  const id = ++sequence;
  const query = { ...state.query, ...change };
  state.query = query;
  renderControls(controls, state);

  let weeks;
  try {
    weeks = await availableWeeks(query.sport);
  } catch (error) {
    if (id === sequence) show(asSourceError(error), 'error');
    return;
  }
  if (id !== sequence) return;
  // Неделю из адреса оставляем как есть, чтобы источник ответил на неё сам; при смене спорта берём доступную.
  if (query.week === null || (!keepWeek && !weeks.includes(query.week))) query.week = weeks[0] ?? '';
  state.weeks = weeks;
  renderControls(controls, state);
  writeUrl();
  state.status = 'loading';
  result.render(state);
  announce();

  try {
    const body = await dataSource.load(query);
    if (id !== sequence) return;
    state.body = body;
    show(null, 'ready');
  } catch (error) {
    // Здесь и ошибка разбора ответа, и сбой показа: общее состояние сбоя загрузки с повтором.
    if (id === sequence) show(asSourceError(error, 'Ответ источника получен, но его не удалось показать.'), 'error');
  }
}

function show(error, status) {
  state.status = status;
  state.error = error;
  result.render(state);
  announce();
}

async function availableWeeks(sport) {
  const own = await dataSource.listWeeks(sport);
  // Для вида спорта без недель показываем все: запрос всё равно нужен, чтобы источник ответил ошибкой.
  return own.length ? own : dataSource.listWeeks();
}

function asSourceError(error, hint = '') {
  return error instanceof SourceError ? error : new SourceError({ hint });
}

function announce() {
  if (state.status !== 'error') {
    live.alert.textContent = '';
    live.status.textContent = describeState(state);
    return;
  }
  // Тот же текст после повтора должен прозвучать заново.
  const text = describeState(state);
  live.status.textContent = '';
  live.alert.textContent = '';
  requestAnimationFrame(() => {
    live.alert.textContent = text;
  });
}

function writeUrl() {
  const next = new URLSearchParams();
  for (const [key, value] of Object.entries(state.query)) {
    if (value) next.set(key, value);
  }
  if (state.selectedDay) next.set('day', state.selectedDay);
  if (params.has('delay')) next.set('delay', params.get('delay'));
  history.replaceState(null, '', `${location.pathname}?${next}`);
}

function weekdayParam(value) {
  const weekday = Number(value);
  return Number.isInteger(weekday) && weekday >= 1 && weekday <= 7 ? weekday : null;
}
