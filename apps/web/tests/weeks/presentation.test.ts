// Чистая логика представления сравнения недель (weeks/presentation.ts):
// модель дней и недели, маппинг ошибок, тексты состояния и параметры адреса.
// Перенесены ключевые сценарии weeks/view.test.js и weeks/app.test.js.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { SourceError } from '../../src/lib/domain/errors.ts';
import type { WeeksResponse } from '../../src/lib/domain/types.ts';
import {
	buildQuery,
	cellText,
	changePercentText,
	changeTile,
	chartCellValue,
	chartMax,
	dayPairs,
	dayProblem,
	daySummary,
	describeState,
	errorFacts,
	errorHint,
	errorKind,
	errorText,
	errorTitle,
	isEmpty,
	noticeEntries,
	requestLabel,
	resolveWeek,
	sessionParts,
	sportLabel,
	unknownTotalReason,
	weekdayParam,
	weekTile,
	WEEK_LABELS,
} from '../../src/lib/components/weeks/presentation.ts';
import { errorFixtures, weekFixture } from '../domain/contract.ts';

const body = (name: string): WeeksResponse => weekFixture(name).expected.body;

const failure = (id: string): SourceError => {
	const fixture = errorFixtures().find(item => item.meta.id === id)!;
	return SourceError.fromResponse(fixture.expected.status, fixture.expected.body);
};

const QUERY = { sport: 'run', week: '2026-12-07' };

// Неделя, о которой источнику неизвестно ничего: все дни missing.
function emptyWeekBody(): WeeksResponse {
	const source = structuredClone(body('run-growth'));
	for (const week of Object.values(source.weeks)) {
		Object.assign(week, { coverage_status: 'incomplete', covered_days: 0, total_m: null, duration_s: null, sessions: 0, activities: [] });
		for (const day of week.days) {
			Object.assign(day, { state: 'missing', distance_m: null, duration_s: null, sessions: 0, activity_ids: [] });
		}
	}
	Object.assign(source.comparison, {
		status: 'incomplete', dynamics_available: false, change_m: null, change_percent: null, unavailable_reasons: ['incomplete_coverage'],
	});
	source.evidence = {};
	return source;
}

// --- Маппинг ошибок ---

test('код ошибки и заголовок по HTTP-статусу', () => {
	assert.equal(errorKind(failure('error-422-invalid-week')), 'invalid');
	assert.equal(errorKind(failure('error-404-source-not-found')), 'missing');
	assert.equal(errorKind(failure('error-503-source-unavailable')), 'unavailable');
	assert.equal(errorKind(new SourceError({ hint: 'Нет соединения' })), 'failed');

	assert.equal(errorTitle(failure('error-422-invalid-week')), 'Неверный параметр запроса');
	assert.equal(errorTitle(failure('error-404-source-not-found')), 'Источник не найден');
	assert.equal(errorTitle(failure('error-503-source-unavailable')), 'Источник временно недоступен');
	assert.equal(errorTitle(new SourceError({})), 'Не удалось загрузить данные');
});

test('текст ошибки: конверт, подсказка адаптера и общий сбой', () => {
	assert.equal(errorText(failure('error-422-invalid-week')), 'Параметр week должен быть понедельником в формате YYYY-MM-DD');
	assert.equal(errorText(new SourceError({ hint: 'Нет соединения с сервером.' })), 'Нет соединения с сервером.');
	assert.equal(errorText(new SourceError({})), 'Ответ источника не получен.');
	// Некорректный конверт приходит общим сбоем без кода.
	const bad = SourceError.fromResponse(422, { error: 'oops' });
	assert.equal(errorTitle(bad), 'Не удалось загрузить данные');
	assert.equal(errorKind(bad), 'failed');
});

test('подсказки ошибок по типу', () => {
	assert.equal(errorHint(failure('error-422-invalid-week'), 'invalid'), 'Выберите понедельник в списке недель.');
	assert.equal(errorHint(failure('error-422-invalid-sport'), 'invalid'), 'Выберите бег или велосипед.');
	assert.equal(errorHint(failure('error-404-source-not-found'), 'missing'), 'Источник недоступен текущему профилю.');
	assert.equal(errorHint(failure('error-503-source-unavailable'), 'unavailable'), 'Повторите попытку позже.');
	assert.equal(errorHint(new SourceError({ hint: 'Нет соединения с сервером.' }), 'failed'), '');
	assert.equal(errorHint(new SourceError({}), 'failed'), 'Проверьте подключение и повторите попытку.');
});

test('факты ошибки: параметр, причина, источник и последний успешный обмен', () => {
	assert.deepEqual(errorFacts(failure('error-422-invalid-week'), 'invalid'), [
		['Параметр', 'week = 2026-12-08'],
		['Причина', 'дата не является понедельником'],
	]);
	assert.deepEqual(errorFacts(failure('error-422-invalid-sport'), 'invalid'), [
		['Параметр', 'sport = swim (поддерживается: run, bike)'],
	]);
	assert.deepEqual(errorFacts(failure('error-503-source-unavailable'), 'unavailable'), [
		['Источник', 'garmin'],
		['Последний успешный обмен', 'нет'],
	]);
	// Конверт 422 без details.field не даёт пустой строки «Параметр».
	const noField = SourceError.fromResponse(422, { error: { code: 'invalid_sport', message: 'm', details: { allowed: ['run'] } } });
	assert.deepEqual(errorFacts(noField, 'invalid'), []);
});

// --- Тексты состояния ---

test('describeState: загрузка, данные, неполное покрытие, пустая база и ошибки', () => {
	const ready = { sport: 'run', week: '2026-12-07', status: 'ready' as const, body: body('run-growth'), error: null };
	assert.equal(
		describeState({ ...ready, status: 'loading' }),
		'Загрузка: Бег, неделя 7–13 декабря 2026.',
	);
	assert.equal(
		describeState(ready),
		'Бег, неделя 7–13 декабря 2026. Выбранная неделя: 36 км, предыдущая неделя: 31 км. Разница +5 км.',
	);
	assert.equal(
		describeState({ sport: 'run', week: '2026-10-19', status: 'ready', body: body('incomplete-coverage'), error: null }),
		'Бег, неделя 19–25 октября 2026. Выбранная неделя: итог неизвестен, предыдущая неделя: 15 км. Вывод о динамике недоступен.',
	);
	assert.equal(
		describeState({ sport: 'run', week: '2026-12-07', status: 'ready', body: emptyWeekBody(), error: null }),
		'Бег, неделя 7–13 декабря 2026. Данных за эту неделю нет.',
	);
	assert.equal(
		describeState({ sport: 'run', week: '2026-12-08', status: 'error', body: null, error: failure('error-422-invalid-week') }),
		'Неверный параметр запроса. Параметр week должен быть понедельником в формате YYYY-MM-DD',
	);
	assert.equal(
		describeState({ sport: 'run', week: '2026-12-07', status: 'error', body: null, error: new SourceError({ hint: 'Нет соединения с сервером.' }) }),
		'Не удалось загрузить данные. Нет соединения с сервером.',
	);
});

test('requestLabel: неделя-понедельник, не-понедельник и не выбранная', () => {
	assert.equal(requestLabel(QUERY), 'Бег, неделя 7–13 декабря 2026');
	assert.equal(requestLabel({ sport: 'run', week: '2026-12-08' }), 'Бег, неделя 2026-12-08');
	assert.equal(requestLabel({ sport: 'swim', week: null }), 'вид спорта «swim», неделя не выбрана');
	assert.equal(sportLabel('bike'), 'Велосипед');
});

// --- Модель недели и дней ---

test('пары дней объединяют текущую и предыдущую недели по номеру дня', () => {
	const pairs = dayPairs(body('run-growth').weeks);
	assert.equal(pairs.length, 7);
	assert.equal(pairs[0].current.weekday, 1);
	assert.equal(pairs[0].previous.weekday, 1);
	assert.equal(pairs[6].current.weekday, 7);
});

test('значения столбцов графика и тексты таблицы различают отдых, пропуск и неполные данные', () => {
	const weeks = body('incomplete-coverage').weeks;
	const values = dayPairs(weeks).flatMap(pair => [chartCellValue(pair.current), chartCellValue(pair.previous)]);
	assert.deepEqual(values, ['0', '5', '8', '0', '?', '0', '6', '0', '0', '10', '?', '0', '0', '0']);
	assert.equal(chartMax(weeks) > 0, true);

	const texts = dayPairs(weeks).flatMap(pair => [cellText(pair.current), cellText(pair.previous)]);
	assert.deepEqual(texts, [
		'0 км, отдых', '5 км',
		'8 км', '0 км, отдых',
		'нет данных', '0 км, отдых',
		'6 км', '0 км, отдых',
		'0 км, отдых', '10 км',
		'неполные данные', '0 км, отдых',
		'0 км, отдых', '0 км, отдых',
	]);
});

test('описание дня: активный, отдых, пропуск и частичный день', () => {
	const days = body('incomplete-coverage').weeks.current.days;
	assert.equal(daySummary(days[1]), '8 км · 1 занятие · 40 мин');
	assert.equal(daySummary(days[0]), 'День отдыха: занятий не было, данные за день полные.');
	assert.equal(daySummary(days[2]), 'Нет данных за весь день: история не синхронизирована.');
	assert.ok(daySummary(days[5]).startsWith('Дистанция дня неизвестна: нет данных до 12:00.'));
	assert.equal(dayProblem(days[2]), 'нет данных за весь день');
	assert.equal(dayProblem(days[5]), 'нет данных до 12:00');
});

test('причина неизвестного итога недели', () => {
	const incomplete = body('incomplete-coverage').weeks.current;
	assert.equal(unknownTotalReason(incomplete), 'Неполное покрытие — 5 из 7 дней.');
	const nullDistance = body('null-distance').weeks.current;
	assert.equal(unknownTotalReason(nullDistance), 'У одного занятия нет дистанции.');
	const complete = body('run-growth').weeks.current;
	assert.equal(unknownTotalReason(complete), 'Дистанция не подтверждена.');
});

test('пустая база: обе недели или одна неделя', () => {
	assert.equal(isEmpty(emptyWeekBody().weeks), true);
	assert.equal(isEmpty(body('run-growth').weeks), false);
	// Пуста только одна неделя — это не состояние «нет данных».
	const oneEmpty = emptyWeekBody();
	oneEmpty.weeks.previous = body('run-growth').weeks.previous;
	assert.equal(isEmpty(oneEmpty.weeks), false);
});

// --- Сводка недель ---

test('плитки недель: известный итог и «Итог неизвестен»', () => {
	const current = weekTile(body('run-growth').weeks.current, WEEK_LABELS.current);
	assert.equal(current.known, true);
	assert.equal(current.value, '36 км');
	assert.ok(current.meta.includes('4 занятия'));

	const unknown = weekTile(body('incomplete-coverage').weeks.current, WEEK_LABELS.current);
	assert.equal(unknown.known, false);
	assert.equal(unknown.value, 'Итог неизвестен');
	assert.ok(unknown.meta.includes('покрыто 5 из 7 дней'));
});

test('плитка разницы: динамика, недоступность и нулевая база', () => {
	const growth = body('run-growth');
	const change = changeTile(growth.comparison, growth.weeks.previous);
	assert.equal(change.available, true);
	assert.equal(change.value, '+5 км');
	assert.equal(change.note, '+16 % к предыдущей неделе');

	const zero = body('zero-base');
	const zeroChange = changeTile(zero.comparison, zero.weeks.previous);
	assert.equal(zeroChange.value, '+31 км');
	assert.equal(zeroChange.note, 'Процент не показан: на предыдущей неделе дистанция была 0 км');

	const incomplete = body('incomplete-coverage');
	const unavailable = changeTile(incomplete.comparison, incomplete.weeks.previous);
	assert.equal(unavailable.available, false);
	assert.equal(unavailable.value, 'Недоступна');
	assert.equal(unavailable.note, 'Вывод о динамике недоступен: неполное покрытие истории.');
	assert.equal(changePercentText(incomplete.comparison, incomplete.weeks.previous), 'Процент недоступен');
});

test('уведомление о неполных данных перечисляет пропуски отдельно от отдыха', () => {
	const entries = noticeEntries(body('incomplete-coverage').weeks);
	assert.equal(entries.length, 1);
	assert.equal(entries[0].label, 'Выбранная неделя');
	assert.equal(entries[0].items.length, 2);
	assert.ok(entries[0].items[0].includes('среда 21 октября — нет данных за весь день'));
	assert.ok(entries[0].items[1].includes('суббота 24 октября — нет данных до 12:00'));
	assert.equal(entries[0].items.join('; ').includes('среда 14 октября'), false);
});

// --- Занятия и карточка ---

test('занятия дня берутся по activity_ids, а ссылка проверяется отдельно', () => {
	const weeks = body('run-growth').weeks;
	const sunday = weeks.current.days.find(day => day.weekday === 7)!;
	const sessions = sunday.activity_ids.map(id => weeks.current.activities.find(activity => activity.id === id)!);
	assert.equal(sessions.length, 1);
	assert.equal(sessionParts(sessions[0]), '07:00 · 14 км · 1 ч 24 мин');

	// Ссылка на отсутствующее занятие игнорируется, а не падает.
	const broken = structuredClone(body('run-growth'));
	broken.weeks.current.days[6].activity_ids.push('demo:missing:1');
	const byId = broken.weeks.current.days[6].activity_ids
		.map(id => broken.weeks.current.activities.find(activity => activity.id === id))
		.filter(activity => activity !== undefined);
	assert.equal(byId.length, 1);
});

// --- Параметры адреса ---

test('weekdayParam принимает только день недели 1–7', () => {
	assert.equal(weekdayParam('7'), 7);
	assert.equal(weekdayParam('1'), 1);
	assert.equal(weekdayParam('0'), null);
	assert.equal(weekdayParam('8'), null);
	assert.equal(weekdayParam('abc'), null);
	assert.equal(weekdayParam(null), null);
});

test('resolveWeek: неделя из адреса остаётся, при смене спорта берётся ближайшая', () => {
	const weeks = ['2026-12-07', '2026-11-30'];
	assert.equal(resolveWeek(null, weeks, true), '2026-12-07');
	assert.equal(resolveWeek('2020-01-06', weeks, true), '2020-01-06');
	assert.equal(resolveWeek('2020-01-06', weeks, false), '2026-12-07');
	assert.equal(resolveWeek('2026-11-30', weeks, false), '2026-11-30');
	assert.equal(resolveWeek('2026-11-30', [], false), '');
});

test('buildQuery: source, sport, week всегда; day и delay по необходимости', () => {
	assert.equal(buildQuery('demo', 'run', '2026-12-07', null, null), 'source=demo&sport=run&week=2026-12-07');
	assert.equal(buildQuery('demo', 'run', '2026-12-07', 7, null), 'source=demo&sport=run&week=2026-12-07&day=7');
	assert.equal(buildQuery('demo', 'bike', '2026-11-30', null, 'run:60,bike:5'), 'source=demo&sport=bike&week=2026-11-30&delay=run%3A60%2Cbike%3A5');
});
