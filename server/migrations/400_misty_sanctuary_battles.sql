CREATE TABLE misty_sanctuary_alignments (
    object_id integer NOT NULL REFERENCES misty_sanctuary_crucibles,
    leader_id bigint NOT NULL REFERENCES characters ON DELETE CASCADE,
    opening_id bigint NOT NULL CHECK (opening_id > 0),
    started_at timestamptz NOT NULL,
    next_station smallint NOT NULL CHECK (next_station BETWEEN 1 AND 3),
    PRIMARY KEY (object_id, leader_id)
);

CREATE TABLE misty_sanctuary_battles (
    group_id bigint PRIMARY KEY CHECK (group_id > 0),
    object_id integer NOT NULL REFERENCES misty_sanctuary_crucibles,
    opening_id bigint NOT NULL CHECK (opening_id > 0),
    leader_id bigint NOT NULL REFERENCES characters,
    actor_id bigint NOT NULL UNIQUE CHECK (actor_id < 0),
    monster_reference integer NOT NULL CHECK (monster_reference IN (5663,5753,5754,5755,5756)),
    roster jsonb NOT NULL CHECK (jsonb_typeof(roster) = 'array' AND jsonb_array_length(roster) = 1),
    fight_id integer UNIQUE REFERENCES combat_fights,
    created_at timestamptz NOT NULL,
    UNIQUE (object_id, opening_id, leader_id)
);
