-- The named henchmen are ordinary final-room monsters. The four-boss
-- authority and previously sealed daily selection pools remain immutable.
CREATE TABLE recurring_hunter_daily_nox_henchmen_authority (
    definition_id integer NOT NULL CHECK (definition_id = 5400),
    version integer NOT NULL CHECK (version = 1),
    category_id integer NOT NULL CHECK (category_id = 904),
    minimum_level integer NOT NULL CHECK (minimum_level = 231),
    minimum_level_authority text NOT NULL CHECK (minimum_level_authority = 'wakemu-reconstruction:original-native-category-bracket-minimum'),
    dungeon_definition_id integer NOT NULL CHECK (dungeon_definition_id = 202),
    route_key text NOT NULL CHECK (route_key = 'native_dungeon_202'),
    route_policy_version integer NOT NULL CHECK (route_policy_version = 1),
    final_room_order integer NOT NULL CHECK (final_room_order = 1),
    henchman_family_id integer NOT NULL CHECK (henchman_family_id = 1150),
    target_references integer[] NOT NULL CHECK (target_references = ARRAY[5715,5716,5717]),
    native_catalog_revision text NOT NULL,
    monsters_path text NOT NULL,
    monsters_sha256 text NOT NULL,
    plan_sha256 text NOT NULL CHECK (plan_sha256 ~ '^[0-9a-f]{64}$'),
    reward_policy text NOT NULL CHECK (reward_policy = 'fixed-native-parameter-no-booster'),
    native_reward_order integer[] NOT NULL CHECK (native_reward_order = ARRAY[10089,10090]),
    PRIMARY KEY (definition_id, version),
    FOREIGN KEY (definition_id, version) REFERENCES recurring_hunter_contracts,
    FOREIGN KEY (native_catalog_revision, monsters_path, monsters_sha256)
        REFERENCES recurring_hunter_catalog_sources (native_catalog_revision, monsters_path, monsters_sha256)
);

CREATE TRIGGER recurring_hunter_daily_nox_henchmen_authority_immutable
    BEFORE UPDATE OR DELETE ON recurring_hunter_daily_nox_henchmen_authority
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
        OR EXISTS(SELECT 1 FROM recurring_hunter_daily_nox_henchmen_authority a WHERE a.definition_id=c.definition_id AND a.version=c.version AND a.category_id=NEW.category_id AND c.interpretation_policy='wakemu.daily-hunter-native-final-nox-henchmen-v1')
    );
    IF NOT FOUND THEN RAISE EXCEPTION 'Daily hunter member lacks qualified daily authority'; END IF;
    RETURN NEW;
END $$;

INSERT INTO recurring_hunter_contracts VALUES
    (5400,1,11110,231,3,1346457600000,86400000,0,'wakemu.daily-hunter-native-final-nox-henchmen-v1',
     'Native objective 11110 names the Nox Henchmen in D202. Credit ordinary family 1150 references 5715, 5716, and 5717 from the complete frozen final formation.');

INSERT INTO recurring_hunter_targets VALUES
    (5400,1,5715,'wakemu.daily.henchman.5715'),
    (5400,1,5716,'wakemu.daily.henchman.5716'),
    (5400,1,5717,'wakemu.daily.henchman.5717');

INSERT INTO recurring_hunter_rewards VALUES
    (5400,1,10089,5,32303,20,false), (5400,1,10090,6,NULL,288038370,false);

INSERT INTO recurring_hunter_daily_nox_henchmen_authority (
    definition_id, version, category_id, minimum_level, minimum_level_authority,
    dungeon_definition_id, route_key, route_policy_version, final_room_order,
    henchman_family_id, target_references, native_catalog_revision, monsters_path,
    monsters_sha256, plan_sha256, reward_policy, native_reward_order
) VALUES (
    5400,1,904,231,'wakemu-reconstruction:original-native-category-bracket-minimum',
    202,'native_dungeon_202',1,1,1150,ARRAY[5715,5716,5717],
    'b3963fc05f1d8ec1eb9afc268fab0350f4de120144d67f7eee470747750b2450',
    'monsters.json','5480cb2cf3611cbbdd268c66e467f3404645dcdeb98a7b9fbb2cc620f018acc4',
    '8dfdba74a4be9b128023495360aac5f31092fa39f668f85893d3c4e085c3fdb8',
    'fixed-native-parameter-no-booster',ARRAY[10089,10090]
);
