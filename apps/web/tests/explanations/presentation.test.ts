// Чистая логика панели объяснения: разбор SSE, шаги, факты и оценка.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
	FEEDBACK_REASONS,
	answerSourceLabel,
	factLabel,
	formatFactValue,
	isFeedbackReason,
	parseSseFrames,
	progressRows,
	reasonLabel,
} from '../../src/lib/components/explanations/presentation.ts';

test('parseSseFrames разбирает id, event и data с JSON-полезной нагрузкой', () => {
	const text = [
		'id: 1',
		'event: started',
		'data: {"source":"demo","sport":"run","week":"2026-12-07"}',
		'',
		'id: 2',
		'event: step',
		'data: {"step":"snapshot","state":"ok"}',
		'',
		'id: 3',
		'event: result',
		'data: {"state":"completed","facts":{"change_m":5000}}',
		'',
	].join('\n');
	assert.deepEqual(parseSseFrames(text), [
		{ id: 1, event: 'started', data: { source: 'demo', sport: 'run', week: '2026-12-07' } },
		{ id: 2, event: 'step', data: { step: 'snapshot', state: 'ok' } },
		{ id: 3, event: 'result', data: { state: 'completed', facts: { change_m: 5000 } } },
	]);
});

test('parseSseFrames оставляет не-JSON data как строку и пропускает пустые блоки', () => {
	const text = '\n\nid: 7\nevent: done\ndata: \n\nid: 8\nevent: step\ndata: raw\n\n';
	assert.deepEqual(parseSseFrames(text), [
		{ id: 7, event: 'done', data: '' },
		{ id: 8, event: 'step', data: 'raw' },
	]);
});

test('parseSseFrames без id и event даёт id=0 и event=message', () => {
	assert.deepEqual(parseSseFrames('data: {"a":1}\n\n'), [
		{ id: 0, event: 'message', data: { a: 1 } },
	]);
});

test('progressRows превращает step и warning в подписанные строки и отбрасывает служебные кадры', () => {
	const frames = [
		{ id: 1, event: 'started', data: {} },
		{ id: 2, event: 'step', data: { step: 'snapshot', state: 'ok' } },
		{ id: 3, event: 'step', data: { step: 'facts', dynamics_available: true } },
		{ id: 4, event: 'warning', data: { code: 'critic_rejected', codes: ['unknown_key'] } },
		{ id: 5, event: 'step', data: { step: 'template' } },
		{ id: 6, event: 'result', data: { state: 'completed' } },
		{ id: 7, event: 'done', data: {} },
	];
	assert.deepEqual(progressRows(frames), [
		{ kind: 'step', label: 'Снимок двух недель' },
		{ kind: 'step', label: 'Факты и подтверждения' },
		{ kind: 'warning', label: 'План отклонён проверкой', code: 'critic_rejected' },
		{ kind: 'step', label: 'Шаблонная сводка' },
	]);
});

test('progressRows пропускает неизвестные шаги и помечает неизвестные предупреждения', () => {
	const frames = [
		{ id: 1, event: 'step', data: { step: 'thinking' } },
		{ id: 2, event: 'warning', data: { code: 'something_else' } },
	];
	assert.deepEqual(progressRows(frames), [
		{ kind: 'warning', label: 'Предупреждение', code: 'something_else' },
	]);
});

test('factLabel даёт подпись известному факту, вкладу дня и запасному ключу', () => {
	assert.equal(factLabel('current_m'), 'Выбранная неделя');
	assert.equal(factLabel('change_percent'), 'Изменение, %');
	assert.equal(factLabel('sunday_delta_m'), 'Вклад: воскресенье');
	assert.equal(factLabel('unknown_key'), 'unknown_key');
});

test('formatFactValue форматирует метры, проценты, списки и пустые значения', () => {
	assert.equal(formatFactValue('current_m', 36000), '36 км');
	assert.equal(formatFactValue('change_m', 5000), '+5 км');
	assert.equal(formatFactValue('sunday_delta_m', -2000), '−2 км');
	assert.equal(formatFactValue('change_percent', 16.1), '+16 %');
	assert.equal(formatFactValue('current_sessions', 4), '4');
	assert.equal(formatFactValue('current_missing_days', ['2026-10-21']), '2026-10-21');
	assert.equal(formatFactValue('unavailable_reasons', ['incomplete_coverage', 'unknown_distance']), 'неполное покрытие, неизвестная дистанция');
	assert.equal(formatFactValue('unavailable_reasons', []), '—');
	assert.equal(formatFactValue('current_m', null), '—');
	assert.equal(formatFactValue('flag', true), 'да');
});

test('оценка: причины, подпись причины и пометка источника ответа', () => {
	assert.deepEqual(FEEDBACK_REASONS.map(item => item.code), [
		'wrong_number',
		'missing_activity',
		'unclear_explanation',
	]);
	assert.equal(reasonLabel('wrong_number'), 'Ошибка в цифрах');
	assert.equal(reasonLabel('unknown'), 'unknown');
	assert.equal(isFeedbackReason('missing_activity'), true);
	assert.equal(isFeedbackReason('nope'), false);
	assert.equal(isFeedbackReason(42), false);
	assert.equal(answerSourceLabel('model'), 'Ответ модели');
	assert.equal(answerSourceLabel('template'), 'Шаблонная сводка');
	assert.equal(answerSourceLabel(null), 'Шаблонная сводка');
	assert.equal(answerSourceLabel(undefined), 'Шаблонная сводка');
});
