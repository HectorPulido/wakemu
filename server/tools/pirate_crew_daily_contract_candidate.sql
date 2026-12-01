-- Independent optional source. The native daily rotation, acceptances and seasonal island remain untouched.
INSERT INTO recurring_hunter_contracts
    (definition_id, version, objective_id, minimum_level, required_distinct, anchor_ms,
     period_ms, cooldown_ms, interpretation_policy, source_authority)
VALUES (4165, 1, 8652, 51, 3, 1475452800000, 86400000, 0,
        'wakemu.local-daily-hunter-pirate-crew-v1',
        'Wakemu original dock challenge; archived native objective and reward digest 4bd63e9dcff236eceac6a50cab5c7ec18b2bcf629fc3c3cc7e5c1d27787ff562');
INSERT INTO recurring_hunter_targets VALUES
    (4165, 1, 5914, 'wakemu.local-daily.pirate-crew.captain'),
    (4165, 1, 4905, 'wakemu.local-daily.pirate-crew.shoveler'),
    (4165, 1, 4906, 'wakemu.local-daily.pirate-crew.sentry');
INSERT INTO recurring_hunter_rewards VALUES
    (4165, 1, 7793, 5, 21001, 20, false),
    (4165, 1, 7794, 6, NULL, 732590, false);
