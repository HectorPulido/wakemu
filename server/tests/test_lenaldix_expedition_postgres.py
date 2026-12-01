"""Positive PostgreSQL route through the authored public Lenaldix expedition.

The source action, harvest receipt, event, portal trip ledger, owned groups,
group leases and victory settlement are durable. World presence is mocked at
the narrow admission boundary; this test does not simulate a client session.
"""

import struct
from unittest.mock import patch

from psycopg.types.json import Jsonb
from postgres_case import PostgresCase
from wakfu_server import mining_veins, resource_collect
from wakfu_server.combat_group_store import PersistentGroups
from wakfu_server.objectives import lenaldix_expedition as expedition
from wakfu_server.wire import proto_field


class LenaldixExpeditionPostgresTests(PostgresCase):
    def test_expired_cycle_rejects_the_matching_return_portal(self):
        account_id, character_id, generation = self._character_at_harvest_site()
        self._enable_expedition()
        self._plant_harvest_resource()
        _, event_id = self._harvest_and_open_event(account_id, character_id, generation)
        with self.store.connection() as db:
            started_at = db.execute(
                "SELECT started_at_ms FROM environmental_event_instances "
                "WHERE instance_id=%s",
                (event_id,),
            ).fetchone()["started_at_ms"]

        source = dict(
            id=character_id,
            account_id=account_id,
            map_id=1384,
            instance_id=0,
            x=-113,
            y=-52,
            z=2,
        )
        outbound = dict(
            id=character_id,
            account_id=account_id,
            map_id=604,
            instance_id=0,
            x=0,
            y=0,
            z=7,
        )
        return_destination = dict(source)
        return_source = dict(source, map_id=604, x=0, y=1, z=8)
        with patch.object(expedition, "_now", return_value=started_at + 1):
            self._transport(
                source,
                outbound,
                dict(
                    source_map=1384,
                    interactive_element_id=34736,
                    destination_id=4647,
                ),
            )
        with patch.object(
            expedition,
            "_now",
            return_value=started_at + expedition.WINDOW_MS + 1,
        ):
            self._transport(
                return_source,
                return_destination,
                dict(
                    source_map=604,
                    interactive_element_id=34800,
                    destination_id=1292,
                ),
            )
        self.assertEqual(self._expedition(event_id), ("active", 0))

    def test_native_harvest_travel_two_owned_victories_complete_once(self):
        account_id, character_id, generation = self._character_at_harvest_site()
        self._enable_expedition()
        self._plant_harvest_resource()

        receipt, event_id = self._harvest_and_open_event(
            account_id, character_id, generation
        )
        self.assertEqual(receipt["action_id"], 941)
        self.assertEqual(receipt["result"]["item_reference"], 11472)
        self.assertEqual(self._expedition(event_id), ("active", 0))

        self._complete_portal_trip(account_id, character_id, event_id)
        self.assertEqual(self._expedition(event_id), ("active", 1))

        groups = PersistentGroups(self.store)
        location = dict(
            map_id=expedition.MAP, instance_id=0, region_id=expedition.REGION
        )
        for ordinal, (reference, level) in enumerate(
            (expedition.GUARDIAN, expedition.BOSS)
        ):
            generation, fight_id, members, lease = self._spawn_and_claim(
                groups,
                location,
                event_id,
                ordinal,
                account_id,
                character_id,
                generation,
            )
            self.assertEqual(
                [(member["ref"], member["level"]) for member in members],
                [(reference, level)],
            )
            scene = dict(map_id=expedition.MAP, instance_id=0, group_lease=lease)
            killed = [dict(id=members[0]["id"], ref=reference)]

            # A different actor identity cannot settle the leased victory.
            self._settle(
                fight_id,
                scene,
                [dict(id=members[0]["id"] - 1, ref=reference)],
                account_id,
                character_id,
            )
            self.assertEqual(self._stage(event_id), ordinal + 1)
            self.assertEqual(self._victory_count(event_id, ordinal), 0)

            self._settle(fight_id, scene, killed, account_id, character_id)
            self.assertEqual(self._stage(event_id), ordinal + 2)
            self.assertEqual(self._victory_count(event_id, ordinal), 1)
            if ordinal == 1:
                self.assertEqual(self._expedition(event_id), ("completed", 3))

            # Retrying the same terminal callback cannot duplicate a victory.
            self._settle(fight_id, scene, killed, account_id, character_id)
            self.assertEqual(self._victory_count(event_id, ordinal), 1)

    def test_glacier_mining_and_garden_harvest_use_disjoint_expedition_profiles(self):
        account_id = self.store.register("public-expeditions", "test-password")["id"]
        character = self.store.create_character(account_id, "Expedition Tester")
        character_id = character["id"]
        generation = self.store.begin_session(account_id)
        self.store.select_character(account_id, generation, character_id)
        self.assertTrue(self.store.heartbeat(account_id, generation, ttl=1800))
        self.store.clock = lambda: 1_700_000_000.0
        glacier = expedition.GLACIER
        garden = expedition.GARDEN
        self._enable_profile(glacier)
        self._enable_profile(garden)
        with self.store.connection() as db:
            self.assertFalse(expedition.enabled(db, expedition.LENALDIX))

        # Restore the exact public glacier vein through the ordinary fixed-slot
        # refill path, then harvest it using its native profession and action.
        glacier_uid = 5_985_419_939_809_031_720
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO account_professions(account_id,profession_id,xp) "
                "VALUES(%s,73,%s),(%s,72,%s)",
                (account_id, 75 * 85 * 85, account_id, 75 * 75 * 75),
            )
            db.execute(
                "INSERT INTO mining_vein_slots "
                "(resource_uid,map_id,instance_id,x,y,z,resource_reference,stage,"
                "respawn_seconds,enabled,active,available_at,provenance) "
                "VALUES(%s,1390,0,-84,-155,19,533,1,30,true,false,%s,%s)",
                (glacier_uid, self.store.now(), Jsonb({"source": "native fixture"})),
            )
            db.execute(
                "UPDATE characters SET map_id=1390,instance_id=0,x=-85,y=-155,z=16 "
                "WHERE id=%s",
                (character_id,),
            )
        self.assertEqual(mining_veins.refill(self.store, resource_uid=glacier_uid), 1)
        glacier_receipt, glacier_event = self._harvest_profile(
            account_id, character_id, generation, glacier, glacier_uid, 1303
        )
        self.assertEqual(
            (glacier_receipt["action_id"], glacier_receipt["result"]["item_reference"]),
            (1303, 17490),
        )

        # Garden is on the same public map as Lenaldix, but its exact region,
        # resource stage and portal pair must resolve only to its own profile.
        garden_uid = 990556
        with self.store.connection() as db:
            db.execute(
                "UPDATE characters SET map_id=1384,instance_id=0,x=-69,y=-213,z=-3 "
                "WHERE id=%s",
                (character_id,),
            )
            db.execute(
                "INSERT INTO planted_resources "
                "(resource_uid,map_id,instance_id,x,y,z,resource_reference,stage,creation_time) "
                "VALUES(%s,1384,0,-68,-213,-3,556,3,%s)",
                (garden_uid, int(self.store.now().timestamp() * 1000)),
            )
        garden_receipt, garden_event = self._harvest_profile(
            account_id, character_id, generation, garden, garden_uid, 1387
        )
        self.assertEqual(
            (garden_receipt["action_id"], garden_receipt["result"]["item_reference"]),
            (1387, 18121),
        )
        self.assertEqual(self._event_profile(glacier_event), glacier.key)
        self.assertEqual(self._event_profile(garden_event), garden.key)
        self.assertEqual(self._expedition(glacier_event), ("active", 0))
        self.assertEqual(self._expedition(garden_event), ("active", 0))

        self._complete_profile_trip(glacier, account_id, character_id)
        self._complete_profile_trip(garden, account_id, character_id)
        self.assertEqual(self._expedition(glacier_event), ("active", 1))
        self.assertEqual(self._expedition(garden_event), ("active", 1))

        groups = PersistentGroups(self.store)
        for profile, event_id in ((glacier, glacier_event), (garden, garden_event)):
            wrong_region = dict(
                map_id=profile.map_id,
                instance_id=0,
                region_id=(
                    garden.region_id if profile is glacier else glacier.region_id
                ),
            )
            self._poll_profile(groups, wrong_region)
            self.assertEqual(
                self._owned_group_count(event_id),
                0,
                "A different expedition region must not publish this profile's group.",
            )
            for ordinal, (reference, level) in enumerate(profile.opponents):
                group_id, fight_id, members, lease = self._spawn_profile_group(
                    profile,
                    groups,
                    event_id,
                    ordinal,
                    account_id,
                    character_id,
                    generation,
                )
                self.assertEqual(
                    [(member["ref"], member["level"]) for member in members],
                    [(reference, level)],
                )
                self.assertEqual(lease[0], (profile.map_id, 0, group_id))
                scene = dict(map_id=profile.map_id, instance_id=0, group_lease=lease)
                self._settle(
                    fight_id,
                    scene,
                    [dict(id=members[0]["id"], ref=reference)],
                    account_id,
                    character_id,
                )
            self.assertEqual(self._expedition(event_id), ("completed", 3))

    def _enable_profile(self, profile):
        with self.store.connection() as db:
            self.assertFalse(expedition.enabled(db, profile))
            db.execute(
                "INSERT INTO settings(name,value) VALUES(%s,'{\"enabled\":true}') "
                "ON CONFLICT(name) DO UPDATE SET value=EXCLUDED.value",
                (profile.key,),
            )

    def _harvest_profile(
        self, account_id, character_id, generation, profile, resource_uid, action_id
    ):
        with self.store.connection() as db:
            resource = db.execute(
                "SELECT * FROM planted_resources WHERE resource_uid=%s",
                (resource_uid,),
            ).fetchone()

        def unsigned(value):
            return value if value >= 0 else value + (1 << 64)

        request = (
            proto_field(8, action_id)
            + proto_field(16, unsigned(resource["x"]))
            + proto_field(24, unsigned(resource["y"]))
        )
        prepared = resource_collect.prepare(
            self.store,
            account_id,
            generation,
            character_id,
            request,
            reachable=lambda *_: True,
        )
        ticket = resource_collect.reserve(self.store, account_id, generation, prepared)
        self.store.clock = lambda: ticket["completes_at"].timestamp() + 1
        completed = resource_collect.complete(
            self.store, ticket, struct.pack(">Bh", 2, 3)
        )
        self.assertTrue(completed["applied"])
        with self.store.connection() as db:
            receipt = db.execute(
                "SELECT token,action_id,result FROM resource_harvest_receipts "
                "WHERE token=%s",
                (ticket["token"],),
            ).fetchone()
            event = db.execute(
                "SELECT e.instance_id FROM environmental_event_instances e "
                "JOIN lenaldix_expeditions l USING(instance_id) "
                "WHERE e.profile_key=%s AND l.harvest_token=%s",
                (profile.key, ticket["token"]),
            ).fetchone()
        self.assertIsNotNone(event)
        return dict(receipt), event["instance_id"]

    def _complete_profile_trip(self, profile, account_id, character_id):
        outbound = profile.outbound
        returning = profile.return_route
        source = dict(
            id=character_id,
            account_id=account_id,
            map_id=outbound[2],
            instance_id=0,
            x=outbound[4][0],
            y=outbound[4][1],
            z=outbound[4][2],
        )
        destination = dict(
            id=character_id,
            account_id=account_id,
            map_id=outbound[3],
            instance_id=0,
            x=outbound[4][0],
            y=outbound[4][1],
            z=outbound[4][2],
        )
        now_ms = int(self.store.now().timestamp() * 1000)
        with patch.object(expedition, "_now", return_value=now_ms + 1):
            self._transport(
                source,
                destination,
                dict(
                    source_map=outbound[2],
                    interactive_element_id=outbound[0],
                    destination_id=outbound[1],
                ),
            )
        return_source = dict(
            id=character_id,
            account_id=account_id,
            map_id=returning[2],
            instance_id=0,
            x=destination["x"],
            y=destination["y"],
            z=destination["z"],
        )
        return_destination = dict(
            id=character_id,
            account_id=account_id,
            map_id=returning[3],
            instance_id=0,
            x=returning[4][0],
            y=returning[4][1],
            z=returning[4][2],
        )
        with patch.object(expedition, "_now", return_value=now_ms + 2):
            self._transport(
                return_source,
                return_destination,
                dict(
                    source_map=returning[2],
                    interactive_element_id=returning[0],
                    destination_id=returning[1],
                ),
            )

    def _poll_profile(self, groups, location):
        with patch.object(
            expedition.presence, "capture", return_value=object()
        ), patch.object(
            expedition.presence, "current", return_value=True
        ), patch.object(
            expedition.presence, "try_positions", return_value=()
        ):
            expedition.poll(self.store, object(), groups, location)

    def _spawn_profile_group(
        self, profile, groups, event_id, ordinal, account_id, character_id, generation
    ):
        self._poll_profile(
            groups,
            dict(map_id=profile.map_id, instance_id=0, region_id=profile.region_id),
        )
        with self.store.connection() as db:
            group = db.execute(
                "SELECT group_id FROM environmental_owned_groups "
                "WHERE instance_id=%s AND group_ordinal=%s",
                (event_id, ordinal),
            ).fetchone()
            self.assertIsNotNone(group)
            fight_id = db.execute(
                "INSERT INTO combat_fights(status) VALUES('finished') RETURNING id"
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO combat_fight_participants "
                "(fight_id,character_id,account_id,team) VALUES(%s,%s,%s,0)",
                (fight_id, character_id, account_id),
            )
        lease, members = groups.claim(
            (profile.map_id, 0, group["group_id"]), generation, fight_id
        )
        self.assertTrue(groups.finish(lease, defeated=True))
        return group["group_id"], fight_id, members, lease

    def _character_at_harvest_site(self):
        account_id = self.store.register("lenaldix-positive", "test-password")["id"]
        character = self.store.create_character(account_id, "Lenaldix Tester")
        character_id = character["id"]
        generation = self.store.begin_session(account_id)
        self.store.select_character(account_id, generation, character_id)
        self.assertTrue(self.store.heartbeat(account_id, generation, ttl=1800))
        self.harvest_started_at_ms = int(self.store.clock() * 1000)
        with self.store.connection() as db:
            db.execute(
                "UPDATE characters SET map_id=1384,instance_id=0,x=-113,y=-52,z=2 "
                "WHERE id=%s",
                (character_id,),
            )
            # Profession 64 at level 50 is 75 * 50^2 cumulative XP.
            db.execute(
                "INSERT INTO account_professions(account_id,profession_id,xp) "
                "VALUES(%s,64,187500)",
                (account_id,),
            )
        return account_id, character_id, generation

    def _enable_expedition(self):
        # The feature is intentionally disabled by default; enable only this
        # disposable PostgresCase schema for the positive integration path.
        with self.store.connection() as db:
            self.assertFalse(expedition.enabled(db))
            db.execute(
                "INSERT INTO settings(name,value) VALUES(%s,'{\"enabled\":true}') "
                "ON CONFLICT(name) DO UPDATE SET value=EXCLUDED.value",
                (expedition.SETTING,),
            )

    def _plant_harvest_resource(self):
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO planted_resources "
                "(resource_uid,map_id,instance_id,x,y,z,resource_reference,stage,creation_time) "
                "VALUES(990381,1384,0,-112,-52,2,379,2,%s)",
                (self.harvest_started_at_ms,),
            )

    def _harvest_and_open_event(self, account_id, character_id, generation):
        def unsigned(value):
            return value if value >= 0 else value + (1 << 64)

        request = (
            proto_field(8, 941)
            + proto_field(16, unsigned(-112))
            + proto_field(24, unsigned(-52))
        )
        prepared = resource_collect.prepare(
            self.store,
            account_id,
            generation,
            character_id,
            request,
            reachable=lambda *_: True,
        )
        ticket = resource_collect.reserve(self.store, account_id, generation, prepared)
        self.store.clock = lambda: ticket["completes_at"].timestamp() + 1
        completed = resource_collect.complete(
            self.store, ticket, struct.pack(">Bh", 2, 3)
        )
        self.assertTrue(completed["applied"])

        with self.store.connection() as db:
            receipt = db.execute(
                "SELECT token,action_id,result FROM resource_harvest_receipts "
                "WHERE token=%s",
                (ticket["token"],),
            ).fetchone()
            event = db.execute(
                "SELECT e.instance_id FROM environmental_event_instances e "
                "JOIN lenaldix_expeditions l USING(instance_id) "
                "WHERE e.profile_key=%s AND l.harvest_token=%s",
                (expedition.SETTING, ticket["token"]),
            ).fetchone()
        self.assertIsNotNone(receipt)
        self.assertIsNotNone(event)
        return dict(receipt), event["instance_id"]

    def _complete_portal_trip(self, account_id, character_id, event_id):
        source = dict(
            id=character_id,
            account_id=account_id,
            map_id=1384,
            instance_id=0,
            x=-113,
            y=-52,
            z=2,
        )
        outbound = dict(
            id=character_id,
            account_id=account_id,
            map_id=604,
            instance_id=0,
            x=0,
            y=0,
            z=7,
        )
        with patch.object(
            expedition, "_now", return_value=self.harvest_started_at_ms + 6000
        ):
            self._transport(
                source,
                outbound,
                dict(
                    source_map=1384, interactive_element_id=34736, destination_id=4647
                ),
            )

        destination = dict(
            id=character_id,
            account_id=account_id,
            map_id=1384,
            instance_id=0,
            x=-113,
            y=-52,
            z=2,
        )
        wrong_owner = dict(
            id=character_id + 999,
            account_id=account_id + 999,
            map_id=604,
            instance_id=0,
            x=0,
            y=1,
            z=8,
        )
        return_route = dict(
            source_map=604, interactive_element_id=34800, destination_id=1292
        )
        with patch.object(
            expedition, "_now", return_value=self.harvest_started_at_ms + 7000
        ):
            self._transport(wrong_owner, destination, return_route)
            self.assertEqual(self._stage(event_id), 0)
            actual_owner_return = dict(source, map_id=604, x=0, y=1, z=8)
            self._transport(actual_owner_return, destination, return_route)

    def _transport(self, source, destination, route):
        with self.store.connection() as db:
            expedition.transported(db, self.store, source, destination, route)

    def _spawn_and_claim(
        self,
        groups,
        location,
        event_id,
        ordinal,
        account_id,
        character_id,
        generation,
    ):
        # Emulate World admission while using the real placement planner, actor
        # constructor, SQL ownership rows and PersistentGroups lease registry.
        with patch.object(
            expedition.presence, "capture", return_value=object()
        ), patch.object(
            expedition.presence, "current", return_value=True
        ), patch.object(
            expedition.presence, "try_positions", return_value=()
        ):
            expedition.poll(self.store, object(), groups, location)

        with self.store.connection() as db:
            group = db.execute(
                "SELECT group_id FROM environmental_owned_groups "
                "WHERE instance_id=%s AND group_ordinal=%s",
                (event_id, ordinal),
            ).fetchone()
        self.assertIsNotNone(group)
        with self.store.connection() as db:
            fight_id = db.execute(
                "INSERT INTO combat_fights(status) VALUES('finished') RETURNING id"
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO combat_fight_participants "
                "(fight_id,character_id,account_id,team) VALUES(%s,%s,%s,0)",
                (fight_id, character_id, account_id),
            )
        lease, members = groups.claim(
            (expedition.MAP, 0, group["group_id"]), generation, fight_id
        )
        self.assertTrue(groups.finish(lease, defeated=True))
        return generation, fight_id, members, lease

    def _settle(self, fight_id, scene, killed, account_id, character_id):
        with self.store.connection() as db:
            expedition.settle(
                db,
                self.store,
                fight_id=fight_id,
                scene=scene,
                killed=killed,
                eligible=[(account_id, character_id)],
            )

    def _expedition(self, event_id):
        with self.store.connection() as db:
            row = db.execute(
                "SELECT e.state,l.stage FROM environmental_event_instances e "
                "JOIN lenaldix_expeditions l USING(instance_id) "
                "WHERE e.instance_id=%s",
                (event_id,),
            ).fetchone()
        return row["state"], row["stage"]

    def _event_profile(self, event_id):
        with self.store.connection() as db:
            return db.execute(
                "SELECT profile_key FROM environmental_event_instances "
                "WHERE instance_id=%s",
                (event_id,),
            ).fetchone()["profile_key"]

    def _owned_group_count(self, event_id):
        with self.store.connection() as db:
            return db.execute(
                "SELECT count(*) AS n FROM environmental_owned_groups "
                "WHERE instance_id=%s",
                (event_id,),
            ).fetchone()["n"]

    def _stage(self, event_id):
        with self.store.connection() as db:
            return db.execute(
                "SELECT stage FROM lenaldix_expeditions WHERE instance_id=%s",
                (event_id,),
            ).fetchone()["stage"]

    def _victory_count(self, event_id, ordinal):
        with self.store.connection() as db:
            return db.execute(
                "SELECT count(*) AS n FROM lenaldix_expedition_victories "
                "WHERE instance_id=%s AND group_ordinal=%s",
                (event_id, ordinal),
            ).fetchone()["n"]
