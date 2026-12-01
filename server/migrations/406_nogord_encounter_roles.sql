-- Confluence glyph 1141 grants state 4522 only to team 1. Nogord's
-- damage listener 186456 requires that state on the fighter hitting him.
INSERT INTO encounter_role_versions VALUES
('wakemu-nogord-player1-npc0-v1','wakemu-reconstructed-nogord-elemental-confluence-team-contract',1092,ARRAY[3433],1,0);
INSERT INTO encounter_role_active(map_id,monster_references,policy) VALUES
(1092,ARRAY[3433],'wakemu-nogord-player1-npc0-v1');
