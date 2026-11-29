-- §17.5 house subscriptions and registry events
CREATE TABLE IF NOT EXISTS subscriptions (
    chat_id     INTEGER NOT NULL,            -- Telegram chat id (the only identifier we keep)
    complex_id  TEXT    NOT NULL,
    created_at  TEXT    NOT NULL,            -- UTC ISO
    PRIMARY KEY (chat_id, complex_id)
);
CREATE INDEX IF NOT EXISTS subscriptions_complex ON subscriptions (complex_id);

CREATE TABLE IF NOT EXISTS events (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    complex_id       TEXT NOT NULL,
    field            TEXT NOT NULL,          -- construction_status | basis_status | developer | developer_bin | document_ref | added | removed
    old              TEXT,
    new              TEXT,
    valid_from       TEXT,
    source_ref       TEXT,
    label            TEXT,                   -- complex label from the registry version that produced the event
    registry_version TEXT,                   -- file name in data/registry_history/
    created_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_complex ON events (complex_id);

-- one row per (event, chat) once the bot has delivered it
CREATE TABLE IF NOT EXISTS notifications (
    event_id  INTEGER NOT NULL,
    chat_id   INTEGER NOT NULL,
    sent_at   TEXT    NOT NULL,
    status    TEXT    NOT NULL DEFAULT 'sent',   -- sent | failed
    PRIMARY KEY (event_id, chat_id)
);
