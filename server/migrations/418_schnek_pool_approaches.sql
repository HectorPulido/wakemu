-- Inspecting the pool from the north shore can walk the player to the
-- eastern shore before the client sends the same eye action.
UPDATE quest_interactive_bindings
SET approach_cells = ARRAY[-74, 2, 3, -73, 3, 4]
WHERE (map_id, object_id, action_id, parameter) = (1119, 27579, 0, 0)
  AND (quest_id, objective_id, native_effect_reference) = (3093, 6924, 2814)
  AND (x, y, z) = (-74, 3, 3)
  AND object_type = 'GenericActivableInteractiveElement'
  AND max_distance = 1
  AND revision = '3d1e48353eef085e9d2159340ea170ac51d6a878093e90f1214a60ab2eed4a06'
  AND native_criterion = 'IsAchievementRunning(3093) and IsAchievementObjectiveComplete(6923) and not IsAchievementObjectiveComplete(6924)'
  AND approach_cells = ARRAY[-74, 2, 3];
