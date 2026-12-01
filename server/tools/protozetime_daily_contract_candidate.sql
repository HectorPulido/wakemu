-- Held local source data. Apply only after installing the reviewed route in
-- the same release transaction. This does not select the quest in any pool.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM dungeon_runtime_configurations
        WHERE route_key = 'quest-offer-protozetime-daily-5399' AND policy_version = 1
          AND configuration->'evidence_hashes'->>'plan' = 'dbdd03436b6868bae7055676992e136bf27919f5f5fad24917cd1d056d61dbaf'
          AND configuration->'topology'->'protozetime_daily_trial' = '{"maximum_members":1}'::jsonb
    ) THEN
        RAISE EXCEPTION 'Missing reviewed immutable Protozetime daily route';
    END IF;
END $$;

INSERT INTO recurring_hunter_contracts VALUES
    (5399,1,11109,231,1,1346457600000,86400000,0,
     'wakemu.daily-hunter-native-objective-final-room-v1',
     'Original daily objective and native Protozetime in a separate locally authored owned factory visit');
INSERT INTO recurring_hunter_targets VALUES (5399,1,5650,'wakemu.daily.boss.5650');
INSERT INTO recurring_hunter_rewards VALUES
    (5399,1,10087,5,32303,20,false),
    (5399,1,10088,6,NULL,288038370,false);
INSERT INTO recurring_hunter_native_target_authority (
    definition_id,version,boss_reference,dungeon_definition_id,route_key,route_policy_version,
    final_room_order,category_id,minimum_level,minimum_level_authority,native_catalog_revision,
    monsters_path,monsters_sha256,plan_sha256,interpretation_policy,reward_policy,
    native_property_id,source_authority,proof_sha256,native_reward_order,provenance
) VALUES (
    5399,1,5650,2001418,'quest-offer-protozetime-daily-5399',1,1,904,231,
    'wakemu-reconstruction:original-native-category-bracket-minimum',
    'b3963fc05f1d8ec1eb9afc268fab0350f4de120144d67f7eee470747750b2450',
    'monsters.json','5480cb2cf3611cbbdd268c66e467f3404645dcdeb98a7b9fbb2cc620f018acc4',
    'dbdd03436b6868bae7055676992e136bf27919f5f5fad24917cd1d056d61dbaf',
    'wakemu.daily-hunter-native-objective-final-room-v1','fixed-native-parameter-no-booster',
    43,'Installed native objective 11109 and monster world property BOSS 43',
    'dd914b84c30fad252acf00d0f6eff1689908670aa0cf91d43bfe000969f0f97d',ARRAY[10087,10088],
    '{"acceptance":{"action_id":703,"choice_id":14040,"node_id":6266,"source_reference":3819},"boss_reference":5650,"configuration_sha256":"72ea2f8995bbd9ace438bf8442d85cdaaaf6144a7faf5b35a4ebf1e4f30ddf4d","definition_id":5399,"dungeon_definition_id":2001418,"final_room_order":1,"native_entry":[1401,34980,4688],"native_exit":[1418,35007,4696],"native_property_id":43,"objective_id":11109,"original_public_dungeon_id":201,"route_key":"quest-offer-protozetime-daily-5399","route_policy_version":1,"source_identity_kind":"original-native-goal+exact-native-boss+explicit-local-owned-factory-variant"}'::jsonb
);
INSERT INTO recurring_hunter_native_target_occurrences VALUES (5399,1,0,'boss',1);
INSERT INTO recurring_hunter_acceptance_sources VALUES
    (5399,1,'npc_dialogue',3819,703,'wakemu.hunter-choice-daily-and-weekly-v1');
