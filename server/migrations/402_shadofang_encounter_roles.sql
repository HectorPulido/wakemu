-- Native Sun 1349/266880 and Shadow 1357/267285/269277 select
-- participants on team 1. Restore those affiliations for the exact encounter.
INSERT INTO encounter_role_versions VALUES
('wakemu-shadofang-player1-npc0-v1','wakemu-reconstructed-shadofang-sun-and-shadow-role-contract',1229,ARRAY[4770],1,0);

INSERT INTO encounter_role_active(map_id,monster_references,policy) VALUES
(1229,ARRAY[4770],'wakemu-shadofang-player1-npc0-v1');
