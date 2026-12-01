"""Check the physical Forfut passage and the at-level Old Belt finals."""

from contextlib import nullcontext
from struct import pack
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from wakfu_server import forfut_evil_door
from wakfu_server.achievements import forfut_dungeon_wins


class EvilDoorTest(TestCase):
    def test_rejects_foreign_scene_action_and_parameter(self):
        character = {"map_id": 1232, "instance_id": 0}
        body = pack(">qHH", 30698, 0, 0)
        self.assertTrue(forfut_evil_door.request(character, body))
        self.assertFalse(forfut_evil_door.request(dict(character, instance_id=7), body))
        self.assertFalse(forfut_evil_door.request(dict(character, map_id=1233), body))
        self.assertFalse(forfut_evil_door.request(character, pack(">qHH", 30698, 1, 0)))
        self.assertFalse(forfut_evil_door.request(character, pack(">qHH", 30698, 0, 1)))

    def test_commits_after_entitlement_and_leaves_early_inspection_to_its_binding(self):
        character = dict(
            id=13, account_id=15, map_id=1232, instance_id=0, x=-3, y=-1, z=0
        )
        destination = dict(character, **forfut_evil_door.DESTINATION)
        body = pack(">qHH", 30698, 0, 0)
        source = dict(type="GenericActivableInteractiveElement", x=-3, y=-1, z=0)
        db = object()
        store = Mock()
        store.connection.return_value = nullcontext(db)

        def passage():
            return forfut_evil_door.transit(
                store, 15, "lease", character, body, loaded=True, blocked=False
            )

        with (
            patch("wakfu_server.paid_containers._leased_owner"),
            patch("wakfu_server.simple_item_actions._idle"),
            patch("wakfu_server.world_static.interaction", return_value=source),
            patch("wakfu_server.achievements.storage.load_locked", return_value={}),
            patch(
                "wakfu_server.dungeon_achievement_authority.queries_from_state"
            ) as authority,
            patch(
                "wakfu_server.mission_transport.public_transition_locked",
                side_effect=lambda *args: (destination, ["departure"]),
            ) as transfer,
            patch(
                "wakfu_server.achievements.mission_toolkit.settle",
                return_value=["journal"],
            ) as settle,
        ):
            store.character.return_value = character
            authority.return_value = {
                "IsAchievementRunning": lambda _: False,
                "IsAchievementComplete": lambda _: False,
            }
            self.assertIsNone(passage())
            transfer.assert_not_called()
            settle.assert_not_called()

            for flag in ("IsAchievementRunning", "IsAchievementComplete"):
                with self.subTest(entitlement=flag):
                    authority.return_value[flag] = lambda quest: quest == 4273
                    store.character.return_value = dict(character, y=1)
                    with self.assertRaisesRegex(ValueError, "Approach"):
                        passage()
                    store.character.side_effect = [character, destination]
                    self.assertEqual((destination, ["departure", "journal"]), passage())
                    transfer.assert_called_with(
                        db, store, 15, "lease", character, forfut_evil_door.DESTINATION
                    )
                    self.assertEqual(settle.call_args.args, (db, store, destination))
                    self.assertEqual(settle.call_args.kwargs["reference"], 3133)
                    authority.return_value[flag] = lambda _: False
                    store.character.side_effect = None


class OldBeltFinalsTest(TestCase):
    def test_stasis_and_each_exact_modulation_ceiling(self):
        for dungeon, map_id, boss, base_level, cap in (
            (49, 330, 1836, 81, 95),
            (82, 795, 2827, 111, 125),
            (85, 816, 3048, 126, 140),
        ):
            with self.subTest(dungeon=dungeon):
                character = dict(id=13, account_id=15, map_id=map_id, instance_id=18)
                actor = SimpleNamespace(
                    controlled=True, owner_id=15, team=0, effective_level=cap
                )
                fight = SimpleNamespace(
                    id=331, phase="finished", actors={13: actor}, winner=0
                )
                event = dict(
                    fight_id=331, completed_dungeon_id=dungeon, original_breeds=[boss]
                )
                before = dict(running=[4277], completed=[4262], objectives=[])
                snapshot = dict(
                    schema_version=1,
                    instance_id=18,
                    selection_revision=3,
                    profile_key="original",
                    stasis_level=5,
                )
                with (
                    patch.object(
                        forfut_dungeon_wins,
                        "_final",
                        return_value=dict(
                            instance_id=18, selection_revision=3, snapshot=snapshot
                        ),
                    ),
                    patch.object(
                        forfut_dungeon_wins.dungeon_difficulty,
                        "definition",
                        return_value=dict(
                            difficulty_available=True,
                            profile_key="original",
                            native_level=base_level,
                            minimum_stasis=1,
                        ),
                    ),
                    patch.object(
                        forfut_dungeon_wins.mission_toolkit,
                        "settle",
                        return_value=["journal"],
                    ),
                ):
                    db, store = object(), object()

                    def settle():
                        return forfut_dungeon_wins.settle(
                            db, store, character, fight, event, before
                        )

                    self.assertEqual(["journal"], settle())
                    snapshot["stasis_level"] = 4
                    self.assertEqual([], settle())
                    snapshot["stasis_level"] = 5
                    actor.effective_level = cap + 1
                    self.assertEqual([], settle())
                    actor.effective_level = cap
                    actor.owner_id = 99
                    self.assertEqual([], settle())
