-- Excarnus's 307 totems (333694/333696 and 333623/333625) explicitly join
-- team 0. His allied breed selectors retire and activate those totems.
INSERT INTO encounter_role_versions VALUES
('wakemu-excarnus-player1-npc0-v1','wakemu-reconstructed-excarnus-native-totem-team-contract',360,ARRAY[1986],1,0);
INSERT INTO encounter_role_active(map_id,monster_references,policy) VALUES
(360,ARRAY[1986],'wakemu-excarnus-player1-npc0-v1');
