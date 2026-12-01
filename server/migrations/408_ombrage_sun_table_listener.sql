-- Admit the retained Phase II pattern on the same owned table boundary as the
-- native damage timer. Existing fights keep their frozen v1 policy.
INSERT INTO encounter_table_listener_versions (
    policy,authority,map_id,monster_references,catalog_revision,boss_reference,
    boss_constructor_state,owner_reference,owner_constructor_state,effect_reference,
    event_id,channel,timing
)
SELECT 'wakemu-ombrage-owned-boundaries-v2',
       'wakemu-reconstructed-owned-ombrage-deadline-and-sun-table-publication',
       map_id,monster_references,catalog_revision,boss_reference,boss_constructor_state,
       owner_reference,owner_constructor_state,effect_reference,event_id,channel,timing
  FROM encounter_table_listener_versions
 WHERE policy='wakemu-ombrage-damage-deadline-table-listener-v1';

UPDATE encounter_table_listener_active
   SET policy='wakemu-ombrage-owned-boundaries-v2'
 WHERE map_id=1229 AND monster_references=ARRAY[4770]
   AND policy='wakemu-ombrage-damage-deadline-table-listener-v1';
