-- The weapon-phase controller owns Time Control at the end of Nox's turn.
-- Its zero-AP cast must not be selected by ordinary AI during the Prelude.
WITH declaration AS (
    INSERT INTO encounter_scripted_phase_spells (
        policy, map_id, layout_policy, layout_authority, actor_reference,
        initial_state, spell_reference, source_effect_path, native_revision,
        source_closure_sha256, authority
    ) VALUES (
        'wakemu-nox-time-control-callback-v1', 1435,
        'wakemu.nox.initial-artifacts.native-floor-reconstruction.v1',
        'authorized_wakemu_initial_artifact_placement_reconstruction',
        5664, 8969, 8443, NULL,
        '42c92df22787c4dab5af8641708df41f6f7ef5c93a713541ce047776b87492d4',
        'beec198c5af5e01d75d1412093c7a40e182ebb37c3d66dacfeb2c129b8f7d10f',
        'authorized_wakemu_native_content_reconstruction'
    ) RETURNING policy, spell_reference
)
INSERT INTO encounter_scripted_phase_spell_nodes (
    policy, spell_reference, node_order, node_kind, node_reference
)
SELECT declaration.policy, declaration.spell_reference,
       source.node_order, source.node->>0, (source.node->>1)::int
FROM declaration
CROSS JOIN LATERAL jsonb_array_elements(
    '[["state",8969],["effect",401534],["effect",401768],["effect",401535],
      ["state",8977],["effect",401540],["effect",401542],["state",8978],
      ["effect",401610],["effect",401611],["effect",401667],["spell",8443]]'::jsonb
) WITH ORDINALITY AS source(node, node_order);
