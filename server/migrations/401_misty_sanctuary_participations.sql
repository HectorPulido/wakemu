CREATE TABLE misty_sanctuary_participations (
    object_id integer NOT NULL REFERENCES misty_sanctuary_crucibles(object_id),
    opening_id bigint NOT NULL CHECK (opening_id > 0),
    character_id bigint NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    opened_at timestamptz NOT NULL,
    admitted_at timestamptz NOT NULL,
    won_fight_id integer REFERENCES combat_fights(id),
    CHECK (admitted_at >= opened_at AND admitted_at < opened_at + INTERVAL '1 hour'),
    PRIMARY KEY (object_id, opening_id, character_id),
    UNIQUE (character_id, won_fight_id)
);

CREATE INDEX misty_sanctuary_participations_character_idx
    ON misty_sanctuary_participations (character_id, object_id, opening_id DESC);
