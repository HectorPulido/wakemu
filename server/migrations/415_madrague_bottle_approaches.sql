-- The first bottle sits at z=-2. Its native orientation 1 and QV mask 6
-- select the north and west player floors at z=0 on map 1134.
UPDATE quest_interactive_bindings
SET approach_cells = ARRAY[124, 16, 0, 123, 17, 0]
WHERE (map_id, object_id, action_id, parameter) = (1134, 26699, 0, 0)
  AND (quest_id, objective_id, native_effect_reference) = (2913, 5984, 2600)
  AND (x, y, z) = (124, 17, -2)
  AND object_type = 'GenericActivableInteractiveElement'
  AND cardinality(approach_cells) = 0;
