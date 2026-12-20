-- Импорт истории источника. Записи страниц: получено, сохранено,
-- пропущено как дубликат, пропущено из-за времени или идентификатора.
-- covered_from — начало самого старого полученного занятия, covered_until — момент запуска;
-- неизвестные границы равны NULL.
CREATE TABLE syncs (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id            uuid NOT NULL,
    source_id          uuid NOT NULL,
    state              text NOT NULL,
    started_at         timestamptz NOT NULL,
    finished_at        timestamptz,
    offset_count       integer NOT NULL DEFAULT 0,
    records_received   integer NOT NULL DEFAULT 0,
    records_saved      integer NOT NULL DEFAULT 0,
    duplicates_skipped integer NOT NULL DEFAULT 0,
    records_skipped    integer NOT NULL DEFAULT 0,
    covered_from       timestamptz,
    covered_until      timestamptz,
    coverage_confirmed boolean NOT NULL DEFAULT false,
    error_code         text,
    diagnostics        jsonb NOT NULL DEFAULT '[]',
    FOREIGN KEY (user_id, source_id) REFERENCES sources (user_id, id) ON DELETE CASCADE,
    CONSTRAINT syncs_state CHECK (state IN ('running', 'complete', 'partial', 'failed', 'interrupted')),
    CONSTRAINT syncs_counters CHECK (
        offset_count >= 0
        AND records_received >= 0
        AND records_saved >= 0
        AND duplicates_skipped >= 0
        AND records_skipped >= 0
    ),
    CONSTRAINT syncs_diagnostics_is_array CHECK (jsonb_typeof(diagnostics) = 'array')
);

-- Не более одного выполняемого импорта на источник — на уровне базы.
CREATE UNIQUE INDEX syncs_one_running_idx ON syncs (source_id) WHERE state = 'running';

CREATE INDEX syncs_read_idx ON syncs (source_id, started_at DESC);
