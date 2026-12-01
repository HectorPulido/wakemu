-- Distinct local offer. No native acceptance source, rotation entry or enable setting.
INSERT INTO recurring_hunter_contracts
    (definition_id, version, objective_id, minimum_level, required_distinct, anchor_ms,
     period_ms, cooldown_ms, interpretation_policy, source_authority)
VALUES (4143, 1, 8630, 6, 1, 1475452800000, 86400000, 0,
        'wakemu.local-daily-hunter-maine-goon-v1',
        'Wakemu authored offer and verified local final room; archived native definition bc01d62d7a877cdff1685eef556b8a3292ef4c9d98b739187e3edf87cf6df863');
INSERT INTO recurring_hunter_targets VALUES (4143, 1, 1816, 'wakemu.local-daily.maine-goon');
INSERT INTO recurring_hunter_rewards VALUES
    (4143, 1, 7743, 6, NULL, 33890, false),
    (4143, 1, 7744, 5, 12686, 20, false);
