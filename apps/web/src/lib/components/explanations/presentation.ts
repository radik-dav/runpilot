// Чистая логика панели объяснения: разбор SSE-кадров, маппинг шагов, факты и оценка.
// Без обращений к браузеру — проверяется `node --test` в apps/web/tests/explanations/.
import { formatKm, formatSignedKm, formatSignedPercent } from '../../domain/format.ts';
import type { FeedbackReason } from '../../domain/types.ts';

export interface SseFrame {
	id: number;
	event: string;
	data: unknown;
}

function isRecord(value: unknown): value is Record<string, unknown> {
	return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/** Разбор тела `text/event-stream` в упорядоченные кадры `{id, event, data}`. */
export function parseSseFrames(text: string): SseFrame[] {
	const frames: SseFrame[] = [];
	for (const block of text.split('\n\n')) {
		if (!block.trim()) continue;
		let id = 0;
		let event = 'message';
		const dataLines: string[] = [];
		for (const line of block.split('\n')) {
			if (line.startsWith('id: ')) {
				const parsed = Number(line.slice(4));
				if (Number.isInteger(parsed)) id = parsed;
			} else if (line.startsWith('event: ')) {
				event = line.slice(7);
			} else if (line.startsWith('data: ')) {
				dataLines.push(line.slice(6));
			}
		}
		const raw = dataLines.join('\n');
		let data: unknown = raw;
		if (raw !== '') {
			try {
				data = JSON.parse(raw);
			} catch {
				data = raw;
			}
		}
		frames.push({ id, event, data });
	}
	return frames;
}

export const STEP_LABELS: Record<string, string> = {
	snapshot: 'Снимок двух недель',
	facts: 'Факты и подтверждения',
	model: 'Запрос к модели',
	critic: 'Проверка плана',
	template: 'Шаблонная сводка',
};

export const WARNING_LABELS: Record<string, string> = {
	mixed_sources: 'Смешение источников',
	budget_timeout: 'Исчерпан бюджет времени',
	model_failed: 'Сбой модели',
	critic_rejected: 'План отклонён проверкой',
};

export interface StepView {
	kind: 'step' | 'warning';
	label: string;
	code?: string;
}

/** Видимые строки хода выполнения: шаги и предупреждения, без служебных кадров. */
export function progressRows(frames: SseFrame[]): StepView[] {
	const rows: StepView[] = [];
	for (const frame of frames) {
		if (frame.event === 'step' && isRecord(frame.data)) {
			const step = typeof frame.data.step === 'string' ? frame.data.step : '';
			const label = STEP_LABELS[step];
			if (label) rows.push({ kind: 'step', label });
		} else if (frame.event === 'warning' && isRecord(frame.data)) {
			const code = typeof frame.data.code === 'string' ? frame.data.code : '';
			rows.push({ kind: 'warning', label: WARNING_LABELS[code] ?? 'Предупреждение', code });
		}
	}
	return rows;
}

const WEEKDAY_RU: Record<string, string> = {
	monday: 'понедельник',
	tuesday: 'вторник',
	wednesday: 'среда',
	thursday: 'четверг',
	friday: 'пятница',
	saturday: 'суббота',
	sunday: 'воскресенье',
};

const FACT_LABELS: Record<string, string> = {
	current_m: 'Выбранная неделя',
	previous_m: 'Предыдущая неделя',
	change_m: 'Изменение',
	change_percent: 'Изменение, %',
	current_sessions: 'Занятий на выбранной неделе',
	previous_sessions: 'Занятий на предыдущей неделе',
	current_covered_days: 'Подтверждённых дней: выбранная неделя',
	previous_covered_days: 'Подтверждённых дней: предыдущая неделя',
	current_missing_days: 'Пропущенные дни: выбранная неделя',
	previous_missing_days: 'Пропущенные дни: предыдущая неделя',
	current_partial_days: 'Неполные дни: выбранная неделя',
	previous_partial_days: 'Неполные дни: предыдущая неделя',
	unavailable_reasons: 'Причины недоступности',
};

const DELTA_PATTERN = /^(monday|tuesday|wednesday|thursday|friday|saturday|sunday)_delta_m$/;

const UNAVAILABLE_REASON_LABELS: Record<string, string> = {
	incomplete_coverage: 'неполное покрытие',
	unknown_distance: 'неизвестная дистанция',
};

/** Подпись факта: известный ключ, вклад дня или сам ключ как запасной вариант. */
export function factLabel(key: string): string {
	if (key in FACT_LABELS) return FACT_LABELS[key];
	const delta = DELTA_PATTERN.exec(key);
	if (delta) return `Вклад: ${WEEKDAY_RU[delta[1]]}`;
	return key;
}

/** Значение факта для показа: метры в километрах, проценты со знаком, списки через запятую. */
export function formatFactValue(key: string, value: unknown): string {
	if (Array.isArray(value)) {
		if (value.length === 0) return '—';
		if (key === 'unavailable_reasons') {
			return value.map(item => UNAVAILABLE_REASON_LABELS[String(item)] ?? String(item)).join(', ');
		}
		return value.map(item => String(item)).join(', ');
	}
	if (typeof value === 'number') {
		if (key === 'change_percent') return formatSignedPercent(value) ?? String(value);
		if (key === 'change_m' || key.endsWith('_delta_m')) return formatSignedKm(value) ?? String(value);
		if (key.endsWith('_m')) return formatKm(value) ?? String(value);
		return String(value);
	}
	if (typeof value === 'boolean') return value ? 'да' : 'нет';
	if (value === null || value === undefined) return '—';
	return String(value);
}

export interface FeedbackOption {
	code: FeedbackReason;
	label: string;
}

export const FEEDBACK_REASONS: FeedbackOption[] = [
	{ code: 'wrong_number', label: 'Ошибка в цифрах' },
	{ code: 'missing_activity', label: 'Пропущена тренировка' },
	{ code: 'unclear_explanation', label: 'Непонятное объяснение' },
];

export function reasonLabel(code: string): string {
	return FEEDBACK_REASONS.find(item => item.code === code)?.label ?? code;
}

export function isFeedbackReason(value: unknown): value is FeedbackReason {
	return typeof value === 'string' && FEEDBACK_REASONS.some(item => item.code === value);
}

/** Пометка источника ответа: модель или шаблон; неизвестное значение — как шаблон. */
export function answerSourceLabel(source: string | null | undefined): string {
	return source === 'model' ? 'Ответ модели' : 'Шаблонная сводка';
}
