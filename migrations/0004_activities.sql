-- Нормализованные занятия источника: только поля модели данных, без названий и координат.
-- На конфликте (source_id, external_id) обновляются изменённые поля, локальный id сохраняется.
CREATE TABLE activities (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     uuid NOT NULL,
    source_id   uuid NOT NULL,
    external_id text NOT NULL,
    started_at  timestamptz NOT NULL,
    sport       text NOT NULL,
    distance_m  numeric(12, 2),
    duration_s  numeric(12, 2),
    created_at  timestamptz NOT NULL,
    updated_at  timestamptz NOT NULL,
    FOREIGN KEY (user_id, source_id) REFERENCES sources (user_id, id) ON DELETE CASCADE,
    UNIQUE (user_id, id),
    UNIQUE (source_id, external_id),
    CONSTRAINT activities_sport CHECK (sport IN ('run', 'bike', 'other')),
    CONSTRAINT activities_distance_nonnegative CHECK (distance_m IS NULL OR distance_m >= 0),
    CONSTRAINT activities_duration_nonnegative CHECK (duration_s IS NULL OR duration_s >= 0)
);

CREATE INDEX activities_read_idx ON activities (user_id, source_id, sport, started_at);
