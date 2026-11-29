-- §17.6 radar: cursors of the sources (last message id per Telegram channel, last run) and a lookup index
-- used to skip listings that were already taken in (same source + listing_id).
CREATE TABLE IF NOT EXISTS radar_state (
    source      TEXT NOT NULL,                -- telegram | import
    key         TEXT NOT NULL,                -- e.g. channel username, «last_run»
    value       TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (source, key)
);
CREATE INDEX IF NOT EXISTS ix_lc_source_lid ON listings_checked (source, listing_id);
