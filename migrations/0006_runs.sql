-- Запуск объяснения недели: снимок входа, итог, метрики и оценка ответа.
-- source_id равен NULL только для демо-источника (source_key='demo'); запуски реальных
-- источников ссылаются на sources составным ключом и удаляются каскадом вместе с источником (P6).
CREATE TABLE runs (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id          uuid NOT NULL,
    source_id        uuid,
    source_key       text NOT NULL,
    sport            text,
    week_start       date,
    timezone         text NOT NULL,
    state            text NOT NULL,
    outcome          text,
    question         text,
    snapshot         jsonb,
    result           jsonb,
    model            text,
    template_version text,
    error_code       text,
    clarification    jsonb,
    metrics          jsonb NOT NULL DEFAULT '{}',
    created_at       timestamptz NOT NULL,
    started_at       timestamptz,
    finished_at      timestamptz,
    FOREIGN KEY (user_id, source_id) REFERENCES sources (user_id, id) ON DELETE CASCADE,
    UNIQUE (user_id, id),
    CONSTRAINT runs_state CHECK (
        state IN ('queued', 'running', 'needs_input', 'completed', 'partial', 'failed', 'cancelled', 'interrupted')
    ),
    CONSTRAINT runs_outcome CHECK (
        outcome IN ('answer', 'gaps', 'clarification', 'rejected', 'unavailable')
    ),
    CONSTRAINT runs_metrics_is_object CHECK (jsonb_typeof(metrics) = 'object')
);

CREATE INDEX runs_read_idx ON runs (user_id, created_at DESC);
CREATE INDEX runs_source_idx ON runs (source_id);

-- События запуска для SSE: seq монотонно растёт в пределах запуска, PK(run_id, seq).
CREATE TABLE run_events (
    run_id     uuid NOT NULL,
    user_id    uuid NOT NULL,
    seq        integer NOT NULL,
    kind       text NOT NULL,
    payload    jsonb NOT NULL,
    created_at timestamptz NOT NULL,
    PRIMARY KEY (run_id, seq),
    FOREIGN KEY (user_id, run_id) REFERENCES runs (user_id, id) ON DELETE CASCADE,
    CONSTRAINT run_events_kind CHECK (kind IN ('started', 'step', 'warning', 'result', 'done')),
    CONSTRAINT run_events_payload_is_object CHECK (jsonb_typeof(payload) = 'object')
);

-- Подтверждения фактов ссылками на занятия снимка: только UUID занятий PostgreSQL.
-- Для демо-занятий со строковыми идентификаторами ссылки хранятся внутри runs.result.
CREATE TABLE evidence (
    run_id      uuid NOT NULL,
    user_id     uuid NOT NULL,
    activity_id uuid NOT NULL,
    fact_key    text NOT NULL,
    PRIMARY KEY (run_id, activity_id, fact_key),
    FOREIGN KEY (user_id, run_id) REFERENCES runs (user_id, id) ON DELETE CASCADE,
    FOREIGN KEY (user_id, activity_id) REFERENCES activities (user_id, id) ON DELETE CASCADE
);

-- Оценка ответа: одна на запуск, повторная оценка заменяет прежнюю.
CREATE TABLE feedback (
    run_id     uuid PRIMARY KEY,
    user_id    uuid NOT NULL,
    helpful    boolean NOT NULL,
    reason     text,
    updated_at timestamptz NOT NULL,
    FOREIGN KEY (user_id, run_id) REFERENCES runs (user_id, id) ON DELETE CASCADE,
    CONSTRAINT feedback_reason CHECK (
        (helpful AND reason IS NULL)
        OR (NOT helpful AND reason IN ('wrong_number', 'missing_activity', 'unclear_explanation'))
    )
);
