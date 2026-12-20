-- Локальный профиль. id — ключ владельца для всех зависимых таблиц.
-- Зона — действительная зона IANA; проверяется приложением при записи.
CREATE TABLE users (
    id         uuid PRIMARY KEY,
    timezone   text NOT NULL,
    locale     text NOT NULL,
    created_at timestamptz NOT NULL
);
