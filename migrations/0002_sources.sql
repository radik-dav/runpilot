-- Подключение к провайдеру. account_ref — непрозрачный локальный идентификатор аккаунта.
-- UNIQUE (user_id, id) — цель составных внешних ключей импортов и занятий.
CREATE TABLE sources (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    provider        text NOT NULL,
    account_ref     text NOT NULL,
    state           text NOT NULL,
    last_success_at timestamptz,
    created_at      timestamptz NOT NULL,
    UNIQUE (user_id, id),
    UNIQUE (user_id, provider, account_ref),
    CONSTRAINT sources_state CHECK (state IN ('active', 'disconnected'))
);
