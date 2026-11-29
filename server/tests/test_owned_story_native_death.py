"""The owned guard objective requires an observed native death."""

from types import SimpleNamespace
import unittest

from wakfu_server import owned_story_victory_qualification


class OwnedStoryNativeDeathTests(unittest.TestCase):
    def setUp(self):
        self.story = {
            "steps": [{"kind": "room_victory", "reference": 1}],
            "victory_qualification": [
                {
                    "kind": "native_death",
                    "room_order": 1,
                    "original_monster_reference": 2647,
                    "evidence": "Actual settled guard death in the owned room.",
                }
            ],
        }
        self.fight = SimpleNamespace(
            actors={
                7: SimpleNamespace(hp=100, team=0, controlled=True, owner_id=17),
                8: SimpleNamespace(hp=0, team=1),
            },
            phase="finished",
            winner=0,
            events=[{"kind": "death", "actor_id": 8}],
        )

    def test_requires_original_guard_and_its_real_death(self):
        qualify = owned_story_victory_qualification.qualified
        guard = [{"id": 8, "ref": 2647}]
        self.assertTrue(qualify(self.story, self.fight, 7, guard, 1))
        self.assertFalse(qualify(self.story, self.fight, 7, [{"id": 8, "ref": 1}], 1))
        self.fight.events.clear()
        self.assertFalse(qualify(self.story, self.fight, 7, guard, 1))
        self.fight.events.extend(
            [
                {"kind": "death", "actor_id": 8},
                {
                    "kind": "administrative_outcome",
                    "command": "!winfight",
                    "account_id": 17,
                    "character_id": 7,
                    "winner": 0,
                },
            ]
        )
        self.assertFalse(qualify(self.story, self.fight, 7, guard, 1))
