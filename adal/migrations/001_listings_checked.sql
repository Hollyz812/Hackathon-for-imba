-- §17.2: every checked listing (web, bot, import; radar later). Text is anonymized before insert.
CREATE TABLE IF NOT EXISTS listings_checked (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    source        TEXT NOT NULL,              -- web | bot | import | radar
    listing_id    TEXT,
    received_at   TEXT NOT NULL,              -- UTC, ISO 8601 «YYYY-MM-DDTHH:MM:SSZ» (date of check / intake)
    listing_date  TEXT,                       -- YYYY-MM-DD from the listing or the check date
    text          TEXT NOT NULL,              -- anonymized (<phone>, <name>, <url>)
    complex_id    TEXT,
    developer_bin TEXT,                       -- from the registry row active on listing_date
    match_status  TEXT NOT NULL,
    risk          TEXT NOT NULL,
    flags         TEXT NOT NULL,              -- JSON array
    prediction    TEXT NOT NULL               -- JSON, quotes re-anchored to the anonymized text
);
CREATE INDEX IF NOT EXISTS ix_lc_complex  ON listings_checked (complex_id, received_at);
CREATE INDEX IF NOT EXISTS ix_lc_bin      ON listings_checked (developer_bin, received_at);
CREATE INDEX IF NOT EXISTS ix_lc_received ON listings_checked (received_at);
