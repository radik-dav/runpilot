// Контракт источника errors.ts: форма конверта ошибки и задержка для проверки гонки.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { SourceError, delayFor, parseDelaySpec } from '../../src/lib/domain/errors.ts';
import { errorFixtures } from './contract.ts';

const envelope = (code: string, details: unknown, message = 'Сообщение'): unknown =>
	({ error: { code, message, details } });
const sport = (details: unknown): unknown => envelope('invalid_sport', details);

// Конверты отсутствующих параметров — как в apps/api/tests/test_api.py и apps/api/errors.py.
const MISSING: [string, string, Record<string, unknown>][] = [
	['invalid_source', 'Параметр source обязателен и не должен быть пустым', { field: 'source' }],
	['invalid_sport', 'Параметр sport обязателен', { field: 'sport', allowed: ['run', 'bike'] }],
	['invalid_week', 'Параметр week обязателен', { field: 'week', reason: 'invalid_format' }],
	['invalid_source', 'Параметр source обязателен и не должен быть пустым', { field: 'source', value: '' }],
	['invalid_source', 'Параметр source обязателен и не должен быть пустым', { field: 'source', value: '  ' }],
];

// Некорректные тела: всё, что не конверт в форме контракта, — сбой доставки.
const MALFORMED: [string, number, unknown][] = [
	['allowed — строка', 422, sport({ field: 'sport', value: 'swim', allowed: 'run, bike' })],
	['allowed — null', 422, sport({ allowed: null })],
	['allowed — массив не из строк', 422, sport({ allowed: ['run', 1] })],
	['нет details', 422, { error: { code: 'invalid_sport', message: 'Сообщение' } }],
	['details — null', 422, sport(null)],
	['details — массив', 422, { error: { code: 'x', message: 'Сообщение', details: [] } }],
	['details — строка', 422, { error: { code: 'x', message: 'Сообщение', details: 'field' } }],
	['details — объект с массивом', 503, envelope('source_unavailable', { source: ['garmin'] })],
	['details — объект с вложенным объектом', 404, envelope('source_not_found', { source: { id: 1 } })],
	['error — строка', 422, { error: 'invalid_sport' }],
	['error — null', 422, { error: null }],
	['error — массив', 422, { error: ['invalid_sport'] }],
	['нет code', 422, { error: { message: 'Сообщение', details: {} } }],
	['code — пустая строка', 422, { error: { code: '', message: 'Сообщение', details: {} } }],
	['code — число', 422, { error: { code: 422, message: 'Сообщение', details: {} } }],
	['code — null', 422, { error: { code: null, message: 'Сообщение', details: {} } }],
	['message — число', 422, { error: { code: 'invalid_sport', message: 5, details: {} } }],
	['message отсутствует', 422, { error: { code: 'invalid_sport', details: {} } }],
	['message — пустая строка', 422, { error: { code: 'invalid_sport', message: '', details: {} } }],
	['пустой объект', 422, {}],
	['тело — null', 422, null],
	['тело — массив', 422, []],
	['тело — строка', 422, 'oops'],
	['тело — число', 503, 42],
	['тело отсутствует', 404, undefined],
	['то же на 404', 404, { error: 'not found' }],
	['то же на 503', 503, { error: { code: 'source_unavailable', details: {} } }],
];

test('SourceError.fromResponse принимает все фикстуры ошибок контракта', () => {
	const fixtures = errorFixtures();
	assert.ok(fixtures.length >= 5);
	for (const fixture of fixtures) {
		const { status, body } = fixture.expected;
		const error = SourceError.fromResponse(status, body);
		assert.equal(error.status, status, fixture.meta.id);
		assert.deepEqual(error.envelope, body, fixture.meta.id);
		assert.equal(error.code, body.error.code, fixture.meta.id);
		assert.deepEqual(error.details, body.error.details, fixture.meta.id);
		assert.equal(error.message, body.error.message, fixture.meta.id);
		assert.equal(error.hint, '', fixture.meta.id);
		assert.ok(error instanceof SourceError, fixture.meta.id);
	}
});

test('SourceError.fromResponse принимает конверты отсутствующих параметров', () => {
	for (const [code, message, details] of MISSING) {
		const body = envelope(code, details, message);
		const error = SourceError.fromResponse(422, body);
		assert.equal(error.status, 422, code);
		assert.deepEqual(error.envelope, body, code);
		assert.equal(error.code, code);
		assert.deepEqual(error.details, details);
	}
});

test('SourceError.fromResponse отклоняет не менее 20 некорректных тел', () => {
	assert.ok(MALFORMED.length >= 20);
	for (const [name, status, body] of MALFORMED) {
		const error = SourceError.fromResponse(status, body);
		assert.equal(error.status, 0, name);
		assert.equal(error.envelope, null, name);
		assert.equal(error.code, null, name);
		assert.equal(error.details, null, name);
		assert.ok(error.hint.includes(`HTTP ${status}`), `${name}: ${error.hint}`);
		assert.equal(error.message, error.hint, name);
	}
});

test('массив в details допустим только для allowed', () => {
	assert.equal(SourceError.fromResponse(422, sport({ allowed: ['run', 'bike'] })).status, 422);
	assert.equal(SourceError.fromResponse(422, sport({ allowed: [] })).status, 422);
	assert.equal(SourceError.fromResponse(404, envelope('source_not_found', { source: 42, retryable: false, note: null })).status, 404);
	for (const details of [{ allowed: 'run, bike' }, { allowed: null }, { allowed: [1] }, { activity_id: ['a'] }, { source: {} }]) {
		assert.equal(SourceError.fromResponse(422, envelope('invalid_sport', details)).status, 0, JSON.stringify(details));
	}
});

test('SourceError без конверта поясняет сбой подсказкой', () => {
	const error = new SourceError({ hint: 'Нет соединения с сервером.' });
	assert.equal(error.status, 0);
	assert.equal(error.envelope, null);
	assert.equal(error.message, 'Нет соединения с сервером.');
	assert.equal(new SourceError({}).message, 'Источник данных недоступен');
});

test('parseDelaySpec разбирает общую задержку и правила', () => {
	const spec = parseDelaySpec('run:4000,bike:200');
	assert.equal(spec.default, 0);
	assert.deepEqual([...spec.rules], [['run', 4000], ['bike', 200]]);

	assert.equal(parseDelaySpec('800').default, 800);
	assert.equal(parseDelaySpec('').default, 0);
	assert.equal(parseDelaySpec(undefined).default, 0);

	const invalid = parseDelaySpec('run:abc,bike:-5,x:1.5');
	assert.equal(invalid.default, 0);
	assert.deepEqual([...invalid.rules], []);
});

test('delayFor: неделя, затем вид спорта, затем источник, затем общая', () => {
	const spec = parseDelaySpec('demo:1,run:2,bike:3,2026-12-07:4,5');
	const delay = (query: { source: string; sport: string; week: string }): number => delayFor(spec, query);
	assert.equal(delay({ source: 'demo', sport: 'run', week: '2026-12-07' }), 4);
	assert.equal(delay({ source: 'demo', sport: 'run', week: '2026-11-30' }), 2);
	assert.equal(delay({ source: 'demo', sport: 'swim', week: '2026-11-30' }), 1);
	assert.equal(delay({ source: 'garmin', sport: 'swim', week: '2026-11-30' }), 5);
	assert.equal(delayFor(parseDelaySpec(''), { source: 'demo', sport: 'run', week: '2026-12-07' }), 0);
});
