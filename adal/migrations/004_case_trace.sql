-- §17.7 /case/{id}: the check trace (§17.1) stored with the check, quotes re-anchored to the anonymized text.
-- NULL = not stored (checks saved before this migration, db-import): /case rebuilds it only if the re-run
-- gives the same prediction.
ALTER TABLE listings_checked ADD COLUMN trace TEXT;
