-- Native group objectives name all four bosses in each ordinary final room.
-- The separate topology-validated publisher adds these sources to future choices.
CREATE TABLE recurring_hunter_daily_group_authority (
    definition_id integer NOT NULL,
    version integer NOT NULL,
    category_id integer NOT NULL CHECK (category_id > 0),
    minimum_level integer NOT NULL CHECK (minimum_level BETWEEN 1 AND 245),
    minimum_level_authority text NOT NULL CHECK (minimum_level_authority = 'wakemu-reconstruction:original-native-category-bracket-minimum'),
    dungeon_definition_id integer NOT NULL CHECK (dungeon_definition_id > 0),
    route_key text NOT NULL CHECK (length(route_key) > 0),
    route_policy_version integer NOT NULL CHECK (route_policy_version > 0),
    final_room_order integer NOT NULL CHECK (final_room_order > 0),
    boss_references integer[] NOT NULL CHECK (cardinality(boss_references) = 4),
    native_catalog_revision text NOT NULL,
    monsters_path text NOT NULL,
    monsters_sha256 text NOT NULL,
    plan_sha256 text NOT NULL CHECK (plan_sha256 ~ '^[0-9a-f]{64}$'),
    reward_policy text NOT NULL CHECK (reward_policy = 'fixed-native-parameter-no-booster'),
    native_reward_order integer[] NOT NULL CHECK (cardinality(native_reward_order) = 2),
    PRIMARY KEY (definition_id, version),
    FOREIGN KEY (definition_id, version) REFERENCES recurring_hunter_contracts,
    FOREIGN KEY (native_catalog_revision, monsters_path, monsters_sha256)
        REFERENCES recurring_hunter_catalog_sources (native_catalog_revision, monsters_path, monsters_sha256)
);

CREATE TRIGGER recurring_hunter_daily_group_authority_immutable
    BEFORE UPDATE OR DELETE ON recurring_hunter_daily_group_authority
    FOR EACH ROW EXECUTE FUNCTION recurring_hunter_immutable_source();

CREATE OR REPLACE FUNCTION recurring_hunter_daily_member_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP <> 'INSERT' THEN RAISE EXCEPTION 'Daily hunter member is immutable'; END IF;
    PERFORM 1 FROM recurring_hunter_daily_pools WHERE pool_version=NEW.pool_version AND NOT sealed FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Daily hunter pool is sealed'; END IF;
    PERFORM 1 FROM recurring_hunter_contracts c WHERE c.definition_id=NEW.definition_id AND c.version=NEW.version
    AND c.period_ms=86400000 AND (
        EXISTS(SELECT 1 FROM recurring_hunter_target_authority a WHERE a.definition_id=c.definition_id AND a.version=c.version AND a.category_id=NEW.category_id)
        OR EXISTS(SELECT 1 FROM recurring_modulox_authority a WHERE a.definition_id=c.definition_id AND a.version=c.version AND a.category_id=NEW.category_id)
        OR EXISTS(SELECT 1 FROM recurring_hunter_native_target_authority a WHERE a.definition_id=c.definition_id AND a.version=c.version AND a.category_id=NEW.category_id)
        OR EXISTS(SELECT 1 FROM recurring_hunter_daily_group_authority a WHERE a.definition_id=c.definition_id AND a.version=c.version AND a.category_id=NEW.category_id AND c.interpretation_policy='wakemu.daily-hunter-native-final-boss-group-v1')
    );
    IF NOT FOUND THEN RAISE EXCEPTION 'Daily hunter member lacks qualified daily authority'; END IF;
    RETURN NEW;
END $$;

INSERT INTO recurring_hunter_contracts VALUES
    (5272,1,10949,51,4,1475452800000,86400000,0,'wakemu.daily-hunter-native-final-boss-group-v1','native EN/FR group objective 10949, dungeon 189, four native BOSS43 references'),
    (5273,1,10950,96,4,1475452800000,86400000,0,'wakemu.daily-hunter-native-final-boss-group-v1','native EN/FR group objective 10950, dungeon 79, four native BOSS43 references');

INSERT INTO recurring_hunter_targets (definition_id, version, boss_reference, variable_name)
SELECT definition_id, 1, reference, 'wakemu.daily.boss.' || reference
FROM (VALUES (5272, ARRAY[5445,5446,5447,5448]), (5273, ARRAY[2708,2709,2710,2714])) AS targets(definition_id, breed_ids)
CROSS JOIN LATERAL unnest(targets.breed_ids) AS bosses(reference);

INSERT INTO recurring_hunter_rewards VALUES
    (5272,1,9939,5,21001,20,false), (5272,1,9940,6,NULL,732590,false),
    (5273,1,9941,5,21004,20,false), (5273,1,9942,6,NULL,3235360,false);

INSERT INTO recurring_hunter_daily_group_authority (
    definition_id, version, category_id, minimum_level, minimum_level_authority,
    dungeon_definition_id, route_key, route_policy_version, final_room_order, boss_references,
    native_catalog_revision, monsters_path, monsters_sha256, plan_sha256, reward_policy, native_reward_order
)
VALUES
    (5272,1,691,51,'wakemu-reconstruction:original-native-category-bracket-minimum',189,'native_dungeon_189',4,1,ARRAY[5445,5446,5447,5448],
     'b3963fc05f1d8ec1eb9afc268fab0350f4de120144d67f7eee470747750b2450','monsters.json','5480cb2cf3611cbbdd268c66e467f3404645dcdeb98a7b9fbb2cc620f018acc4',
     '49795c496f4de826c7c5a0d5e99a8988e6d57ab61ec32384424cd3684fdb0db1','fixed-native-parameter-no-booster',ARRAY[9939,9940]),
    (5273,1,694,96,'wakemu-reconstruction:original-native-category-bracket-minimum',79,'native_dungeon_79',1,1,ARRAY[2708,2709,2710,2714],
     'b3963fc05f1d8ec1eb9afc268fab0350f4de120144d67f7eee470747750b2450','monsters.json','5480cb2cf3611cbbdd268c66e467f3404645dcdeb98a7b9fbb2cc620f018acc4',
     'a726b9a9d6fa049b70cf095b114809961fd5861f69b04165b0c84c6ba6ac6cdd','fixed-native-parameter-no-booster',ARRAY[9941,9942]);
