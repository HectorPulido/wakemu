-- Steel Beak's airborne constructor drives its own attacks. State 3497 checks
-- the current round and targets; 3498 and 3525 schedule the platform and wind
-- callbacks. Register their native paths for the deliberate AI candidate filter.
WITH callbacks(spell_reference, closure_digest, source_nodes) AS (
    VALUES
    (4852, 'a9bfcd5b81bea3138065bf9059e726e171185c47e085c4385e4ca5ef22f439ee',
     '[["state",3501],["effect",152441],["effect",152442],["state",3497],["effect",155136],["effect",155144],["spell",4852]]'::jsonb),
    (4853, 'a9609a4bfc2c6cb9487a2320e945409c92add3ef6bcae990cfb2ef3a962ef12f',
     '[["state",3501],["effect",152441],["effect",152442],["state",3497],["effect",155136],["effect",155140],["effect",155141],["spell",4853]]'::jsonb),
    (4854, 'f5ddc552ec7eba9e509b25fc31909376be432fb4cc1fface05eccc28d4241264',
     '[["state",3501],["effect",152441],["effect",152442],["state",3497],["effect",155136],["effect",155146],["spell",4854]]'::jsonb),
    (4863, 'c81eebb03e41fba60b28616fbd0f8d03677dcf21635a9dd0e4596cccdae21a15',
     '[["state",3501],["effect",152441],["effect",152442],["state",3497],["effect",155136],["effect",155145],["spell",4863]]'::jsonb),
    (4869, '287ba1880d0a38e0e6dcd71dffc9ea03f0256fdb57f4ce3f760e614aa8a728bd',
     '[["state",3501],["effect",152441],["effect",152442],["state",3497],["effect",152647],["effect",152980],["effect",152649],["state",3498],["effect",152996],["effect",153135],["effect",153818],["spell",4869]]'::jsonb),
    (4870, 'f16507eeba24e912215a4fe580cb0424638dcd10195802acee2f04bdeb9e73e1',
     '[["state",3501],["effect",152441],["effect",152442],["state",3497],["effect",152647],["effect",152980],["effect",152649],["state",3498],["effect",152733],["effect",152981],["effect",152735],["state",3525],["effect",153156],["effect",153157],["spell",4870]]'::jsonb),
    (4876, '2f7c07e724139c8605c9a71431f7848eace967306499b7c78a5bec15266054ca',
     '[["state",3501],["effect",152441],["effect",152442],["state",3497],["effect",152647],["effect",152980],["effect",153820],["spell",4876]]'::jsonb),
    (4877, '81f06536c59945086565dadab0728b6f1f35ac0d100237724ea176464433957c',
     '[["state",3501],["effect",152441],["effect",152442],["state",3497],["effect",152647],["effect",152980],["effect",152991],["spell",4877]]'::jsonb),
    (4880, '1e7af72257965cd62bbf4e28d7b80687087f06bf8a7d96b26aa50783fb268f19',
     '[["state",3501],["effect",152441],["effect",152442],["state",3497],["effect",152647],["effect",152980],["effect",152649],["state",3498],["effect",152996],["effect",153135],["effect",153148],["spell",4880]]'::jsonb),
    (4887, '46678895c027560f51366294213fbec2592acf2ce6e2875307488d95c44ed954',
     '[["state",3501],["effect",152441],["effect",152442],["state",3497],["effect",155136],["effect",168833],["effect",168836],["effect",155142],["effect",155143],["spell",4887]]'::jsonb)
), declarations AS (
    INSERT INTO encounter_scripted_phase_spells (
        policy, map_id, layout_policy, layout_authority, actor_reference,
        initial_state, spell_reference, source_effect_path, native_revision,
        source_closure_sha256, authority
    )
    SELECT 'wakemu-steel-aerial-callbacks-v1', 959,
           'wakemu.steel.observed_native_aerial_platforms.v1',
           'reconstructed_world_coordinates_from_observed_platform_layout',
           3582, 3501, spell_reference, NULL,
           '42c92df22787c4dab5af8641708df41f6f7ef5c93a713541ce047776b87492d4',
           closure_digest, 'authorized_wakemu_native_content_reconstruction'
    FROM callbacks
    RETURNING policy, spell_reference
)
INSERT INTO encounter_scripted_phase_spell_nodes (
    policy, spell_reference, node_order, node_kind, node_reference
)
SELECT d.policy, d.spell_reference, n.node_order, n.node->>0, (n.node->>1)::int
FROM declarations d
JOIN callbacks c USING (spell_reference)
CROSS JOIN LATERAL jsonb_array_elements(c.source_nodes)
    WITH ORDINALITY AS n(node, node_order);
