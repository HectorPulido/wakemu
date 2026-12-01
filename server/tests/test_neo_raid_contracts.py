"""Verify Neo gates and rewards against the installed read-only source catalog."""

from unittest import TestCase
from unittest.mock import MagicMock

from wakfu_server import native_catalog
from wakfu_server.achievements import neo_raid_contracts as neo
from wakfu_server.achievements import neo_raid_scope


class NeoRaidContractsTests(TestCase):
    def test_original_portals_and_native_rewards(self):
        with native_catalog._database().connection() as db:
            revision = db.execute(
                "SELECT revision FROM native_quest_metadata_releases "
                "ORDER BY imported_at DESC LIMIT 1"
            ).fetchone()["revision"]
            for raid in neo.RAIDS:
                with self.subTest(quest=raid.daily, dungeon=raid.dungeon):
                    source, destination = neo.native_entrance(raid)
                    self.assertEqual(source["id"], raid.entrance)
                    self.assertEqual(destination["map_id"], raid.map_id)
                    daily = neo.definition(db, raid.daily, revision)
                    self.assertEqual(
                        neo.recurring_index(daily, neo.DAILY_ANCHOR + 86400000), 1
                    )
            weekly = neo.definition(db, neo.WEEKLY, revision)
            self.assertEqual(
                neo.recurring_index(weekly, neo.WEEKLY_ANCHOR + 604800000), 1
            )
            self.assertEqual(
                [
                    row["d"]
                    for row in neo.definition(db, neo.MILESTONE, revision)["cjJ"]
                ],
                [11566, 11567],
            )
            neo.native_claim_dialogue()
            for claim in neo.CLAIMS:
                native = neo.definition(db, claim.quest, revision)
                self.assertEqual(native["cjJ"][0]["d"], claim.objective)

    def test_jonk_requires_distinct_wins_and_ordered_prior_claims(self):
        self.assertIsNone(neo.next_claim([], []))
        first, second, third = neo.CLAIMS[:3]
        self.assertEqual(neo.next_claim([207, 208], []), first)
        self.assertEqual(neo.next_claim([207, 208], [first.quest]), second)
        self.assertIsNone(neo.next_claim([207, 207, 208], [first.quest, second.quest]))
        self.assertEqual(
            neo.next_claim([207, 208, 209], [first.quest, second.quest]), third
        )
        with self.assertRaisesRegex(ValueError, "another dungeon"):
            neo.next_claim([199], [])

    def test_scope_pairs_do_not_change_the_realm_or_other_characters(self):
        db = MagicMock()
        publication = dict(
            version=1,
            revision="a" * 64,
            unlocked=2,
            owners=[[10, 20]],
            routes=[[208, "native_neo_raid_208", 1]],
        )
        db.execute.return_value.fetchone.return_value = dict(value=publication)
        self.assertIsNone(neo_raid_scope.for_owner(db, dict(account_id=10, id=21)))
        self.assertIsNone(neo_raid_scope.for_owner(db, dict(account_id=11, id=20)))
        scoped = neo_raid_scope.for_owner(db, dict(account_id=10, id=20))
        self.assertEqual(scoped.unlocked, 2)
        self.assertEqual(scoped.route_pins(), {208: ("native_neo_raid_208", 1)})
        self.assertTrue(
            all(
                call.args[1] == (neo_raid_scope.SETTING,)
                for call in db.execute.call_args_list
            )
        )

    def test_entrance_preserves_global_tier_and_original_live_quest_exclusions(self):
        raid = neo.BY_DUNGEON[216]
        owned = {"running": {5182}, "objectives": {10854}}
        queries = {
            "IsAchievementRunning": lambda q: q in owned["running"],
            "IsAchievementObjectiveComplete": lambda q: q in owned["objectives"],
        }
        self.assertFalse(
            neo.entrance_allowed(
                None, {}, raid, scoped_neo=False, unlocked=13, queries=queries
            )
        )
        self.assertFalse(
            neo.entrance_allowed(
                None, {}, raid, scoped_neo=True, unlocked=7, queries=queries
            )
        )
        self.assertFalse(
            neo.entrance_allowed(
                None, {}, raid, scoped_neo=True, unlocked=8, queries=queries
            )
        )
        owned["objectives"].add(10855)
        self.assertTrue(
            neo.entrance_allowed(
                None, {}, raid, scoped_neo=True, unlocked=8, queries=queries
            )
        )

    def test_only_full_frozen_neo_final_has_the_original_boss_occurrence(self):
        raid = neo.BY_DUNGEON[207]
        room = {
            "monsters": [
                {"ref_id": 5791, "role": "boss", "count": 1},
                {"ref_id": 1, "role": "add", "count": 2},
            ]
        }
        self.assertTrue(
            neo.qualifying_originals(raid, room, [(1, 5791), (2, 1), (3, 1)])
        )
        self.assertFalse(neo.qualifying_originals(raid, room, [(1, 5791), (2, 1)]))
        self.assertFalse(
            neo.qualifying_originals(raid, room, [(1, 5791), (2, 1), (2, 1)])
        )
        self.assertFalse(
            neo.qualifying_originals(raid, room, [(1, 5792), (2, 1), (3, 1)])
        )
