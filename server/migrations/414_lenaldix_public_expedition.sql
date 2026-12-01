CREATE TABLE lenaldix_expeditions (
    instance_id bigint PRIMARY KEY REFERENCES environmental_event_instances(instance_id),
    harvest_token text NOT NULL UNIQUE REFERENCES resource_harvest_receipts(token),
    stage smallint NOT NULL DEFAULT 0 CHECK (stage BETWEEN 0 AND 3)
);

CREATE TABLE lenaldix_expedition_trips (
    instance_id bigint NOT NULL REFERENCES lenaldix_expeditions(instance_id),
    character_id bigint NOT NULL,
    account_id bigint NOT NULL,
    departed_at_ms bigint NOT NULL CHECK (departed_at_ms >= 0),
    returned_at_ms bigint CHECK (returned_at_ms >= departed_at_ms),
    PRIMARY KEY (instance_id, character_id),
    FOREIGN KEY (account_id, character_id) REFERENCES characters(account_id, id)
);

CREATE TABLE lenaldix_expedition_victories (
    instance_id bigint NOT NULL REFERENCES lenaldix_expeditions(instance_id),
    group_ordinal integer NOT NULL CHECK (group_ordinal IN (0, 1)),
    fight_id integer NOT NULL,
    character_id bigint NOT NULL,
    account_id bigint NOT NULL,
    PRIMARY KEY (instance_id, group_ordinal, character_id),
    FOREIGN KEY (instance_id, group_ordinal)
        REFERENCES environmental_owned_groups(instance_id, group_ordinal),
    FOREIGN KEY (fight_id, character_id, account_id)
        REFERENCES combat_fight_participants(fight_id, character_id, account_id)
);
