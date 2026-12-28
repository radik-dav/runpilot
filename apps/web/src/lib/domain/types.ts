// Типы контрактов API M1 (обзор недель) и M2 (источники и импорты),
// строго по docs/contracts/schemas/*.schema.json. Числа и метки времени
// приходят из API как есть: клиент агрегаты не считает и не округляет.

export type Sport = 'run' | 'bike';
export type DayState = 'rest' | 'active' | 'partial' | 'missing';
export type CoverageStatus = 'complete' | 'incomplete';
export type UnavailableReason = 'incomplete_coverage' | 'unknown_distance';

/** Интервал без данных в пределах суток. */
export interface Gap {
	from: string;
	until: string;
	reason: string;
}

/** Один день недели (weeks.*.days[]). */
export interface DaySummary {
	date: string;
	weekday: number;
	state: DayState;
	distance_m: number | null;
	duration_s: number | null;
	sessions: number;
	activity_ids: string[];
	gaps: Gap[];
}

/** Нормализованное занятие (weeks.*.activities[] и GET /api/v1/activities/{id}). */
export interface ActivityCard {
	id: string;
	source: string;
	sport: Sport;
	started_at: string;
	started_at_utc: string;
	distance_m: number | null;
	duration_s: number | null;
	url: string;
}

/** Ссылка занятия: поля, по которым проверяется безопасная ссылка. */
export interface ActivityRef {
	id: string;
	url: string;
}

/** Неделя (weeks.current / weeks.previous). */
export interface WeekSummary {
	week_start: string;
	week_end: string;
	starts_at: string;
	ends_at: string;
	coverage_status: CoverageStatus;
	covered_days: number;
	total_m: number | null;
	duration_s: number | null;
	sessions: number;
	days: DaySummary[];
	activities: ActivityCard[];
}

/** Сравнение недель (comparison). */
export interface Comparison {
	status: CoverageStatus;
	dynamics_available: boolean;
	change_m: number | null;
	change_percent: number | null;
	unavailable_reasons: UnavailableReason[];
}

/** Тело 200 GET /api/v1/weeks. */
export interface WeeksResponse {
	schema_version: string;
	source: string;
	sport: Sport;
	timezone: string;
	as_of: string;
	comparison: Comparison;
	weeks: { current: WeekSummary; previous: WeekSummary };
	evidence: Record<string, string[]>;
}

// --- M2: источники и импорты (docs/contracts/sources.md) ---

export type SourceState = 'active' | 'disconnected';
export interface CalendarResponse {
	source: string;
	timezone: string;
	as_of: string;
	weeks: string[];
	demo_week?: string;
}
export type SyncState = 'running' | 'complete' | 'partial' | 'failed' | 'interrupted';

export type SyncErrorCode =
	| 'auth_error'
	| 'rate_limited'
	| 'invalid_limit'
	| 'tool_error'
	| 'timeout'
	| 'protocol_error'
	| 'source_error'
	| 'source_disconnected'
	| 'process_restarted';

export type DiagnosticCode =
	| 'page_limit_reached'
	| 'page_repeated'
	| 'page_overlap'
	| 'duplicate_record'
	| 'invalid_record'
	| 'local_time_assumed'
	| 'invalid_metric';

/** Коды единого конверта ошибки (weeks.md, раздел 4; sources.md, раздел 6). */
export type SourceErrorCode =
	| 'invalid_week'
	| 'invalid_sport'
	| 'invalid_source'
	| 'source_not_found'
	| 'activity_not_found'
	| 'source_unavailable'
	| 'sync_not_found'
	| 'source_disconnected'
	| 'confirmation_required'
	| 'storage_unavailable';

/** Подтверждённый интервал покрытия. */
export interface CoverageInterval {
	from: string;
	until: string;
}

export interface Diagnostic {
	code: DiagnosticCode;
	page: number;
	count?: number;
}

/** Ресурс импорта (sync). */
export interface SyncResource {
	id: string;
	source: string;
	state: SyncState;
	started_at: string;
	finished_at: string | null;
	offset: number;
	received: number;
	saved: number;
	skipped_duplicate: number;
	skipped_invalid: number;
	coverage: CoverageInterval | null;
	error_code: SyncErrorCode | null;
	diagnostics: Diagnostic[];
}

/** Ресурс источника (source). */
export interface SourceResource {
	id: string;
	state: SourceState;
	last_success_at: string | null;
	coverage: CoverageInterval[];
	last_sync: SyncResource | null;
}

export interface SourcesResponse {
	schema_version: string;
	sources: SourceResource[];
}

export interface SourceResponse {
	schema_version: string;
	source: SourceResource;
}

export interface SyncResponse {
	schema_version: string;
	sync: SyncResource;
}

/** Единый конверт ошибки {"error": {code, message, details}}. */
export interface ErrorEnvelope {
	error: {
		code: string;
		message: string;
		details: Record<string, unknown>;
	};
}

// --- M4: запуски объяснений (docs/agents.md, RP-21/RP-23) ---

export type RunState =
	| 'queued'
	| 'running'
	| 'needs_input'
	| 'completed'
	| 'partial'
	| 'failed'
	| 'cancelled'
	| 'interrupted';
export type RunOutcome = 'answer' | 'gaps' | 'clarification' | 'rejected' | 'unavailable';
export type RunEventKind = 'started' | 'step' | 'warning' | 'result' | 'done';
export type FeedbackReason = 'wrong_number' | 'missing_activity' | 'unclear_explanation';
export type AnswerSource = 'model' | 'template';

/** Один кадр SSE запуска: порядковый номер, вид события и JSON-полезная нагрузка. */
export interface RunEvent {
	seq: number;
	kind: RunEventKind;
	payload: Record<string, unknown>;
}

/** Оценка ответа: одна на запуск, повторная оценка заменяет прежнюю. */
export interface RunFeedback {
	run_id: string;
	helpful: boolean;
	reason: FeedbackReason | null;
	updated_at: string;
}

/** Ресурс запуска из GET/POST /api/v1/runs*; итог спроецирован в верхний уровень. */
export interface RunResource {
	id: string;
	source: string;
	sport: string | null;
	week: string | null;
	state: RunState;
	outcome: RunOutcome | null;
	question: string | null;
	answer_source: AnswerSource | null;
	template: string | null;
	template_version: string | null;
	model_version: string | null;
	text: string | null;
	facts: Record<string, unknown>;
	evidence: Record<string, string[]>;
	error: Record<string, unknown> | null;
	clarification: Record<string, unknown> | null;
	access: Record<string, unknown>;
	checks: Record<string, unknown>;
	metrics: Record<string, unknown>;
	feedback: RunFeedback | null;
	created_at: string;
	started_at: string | null;
	finished_at: string | null;
}

export interface RunResponse {
	schema_version: string;
	run: RunResource;
}

export interface FeedbackResponse {
	schema_version: string;
	feedback: RunFeedback;
}

export interface AiTrace {
	stages: { name: string; elapsed_ms: number; status: 'completed' | 'failed' }[];
	models: {
		operation: string;
		model: string | null;
		elapsed_ms: number;
		status: 'completed' | 'failed';
		input_tokens: number | null;
		output_tokens: number | null;
	}[];
	fragments: { ref: string; rank: number; selected: boolean; sent_to_model?: boolean }[];
	fallback_reason: string | null;
	validation: string;
}
