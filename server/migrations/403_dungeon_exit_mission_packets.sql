ALTER TABLE dungeon_transition_outbox
    ADD COLUMN mission_packets JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD CHECK (jsonb_typeof(mission_packets) = 'array');
