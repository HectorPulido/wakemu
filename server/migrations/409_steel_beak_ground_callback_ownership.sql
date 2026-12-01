-- The grounded form queues its reinforcement wave through 3499/153179/153180.
-- Its other phase callbacks are owned by 3499 and 3505. The independent
-- ground fighter retains its three ordinary choices 4885, 4886 and 4889.
CREATE TABLE encounter_scripted_phase_spell_births (
    policy TEXT PRIMARY KEY CHECK (btrim(policy) <> ''),
    parent_reference INTEGER NOT NULL CHECK (parent_reference > 0),
    effect_reference INTEGER NOT NULL CHECK (effect_reference > 0)
);
INSERT INTO encounter_scripted_phase_spell_births
    (policy, parent_reference, effect_reference)
VALUES ('wakemu-steel-ground-callbacks-v1', 3582, 154460);

WITH callbacks(spell_reference, closure_digest, source_nodes) AS (
    VALUES
    (4888, '5677bd906c912863605870d74f72865c62681e3f7481072488d4e4e7e3e14f32',
     '[["state",3499],["effect",153262],["state",3505],["effect",153695],["effect",153801],["effect",153802],["spell",4888]]'::jsonb),
    (4899, 'd9d3b9a2b616d7e5c8272e119b7de94539dc3ae1e7ad0bccb4ccf9d3526a8c97',
     '[["state",3499],["effect",153262],["state",3505],["effect",153695],["effect",168805],["effect",168806],["spell",4899]]'::jsonb),
    (4900, '3855ec867d50195a06190bf03eade90048f6b5756e0d650943ff80befa582b4b',
     '[["state",3499],["effect",153262],["state",3505],["effect",153692],["effect",154459],["effect",153694],["effect",153705],["effect",153706],["spell",4900]]'::jsonb),
    (4901, 'ee00b3d96921fcfce5a19bb3d952b6d84b411c53c60e1e1a2e69ad2f080a78c9',
     '[["state",3499],["effect",153179],["effect",153180],["spell",4901]]'::jsonb),
    (4902, '9ac5625a7544f19951bfde32ca80c0fadd716a12eadb2c4b294e4c77aa696621',
     '[["state",3499],["effect",153824],["effect",153825],["effect",155147],["effect",153826],["spell",4902]]'::jsonb)
), declarations AS (
    INSERT INTO encounter_scripted_phase_spells (
        policy, map_id, layout_policy, layout_authority, actor_reference,
        initial_state, spell_reference, source_effect_path, native_revision,
        source_closure_sha256, authority
    )
    SELECT 'wakemu-steel-ground-callbacks-v1', 959,
           'wakemu.steel.observed_native_aerial_platforms.v1',
           'reconstructed_world_coordinates_from_observed_platform_layout',
           3605, 3499, spell_reference, NULL,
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
