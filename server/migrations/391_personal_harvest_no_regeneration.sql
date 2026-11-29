-- Once-only personal quest harvests have no cooldown or inventory stack UID.
ALTER TABLE monster_harvest_receipts
    DROP CONSTRAINT valid_harvest_regeneration,
    ADD CONSTRAINT valid_harvest_regeneration CHECK (
        regenerates_until > completed_at
        OR (item_uid IS NULL AND regenerates_until = completed_at)
    );
