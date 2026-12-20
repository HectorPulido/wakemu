"""Only active, relevant sources belong on a player's current Adventures cards."""

import unittest

from wakfu_server.objectives.adventure_sources import annotate_cards


class AdventureSourceTest(unittest.TestCase):
    def test_published_routes_match_only_unfinished_goals_and_never_replace_progress(
        self,
    ):
        rules = {
            "content-v1.dungeon.1": dict(enabled=False, title="Hidden"),
            "content-v1.dungeon.2": dict(enabled=True, title="Dungeon: Pastures"),
            "content-v1.dungeon.3": dict(enabled=True, title="Dungeon: Tofuhouse"),
            "hunt": dict(
                objectives=[
                    dict(
                        key="tofu",
                        event="original_monster_killed",
                        filters={"references": [4]},
                    ),
                    dict(
                        key="gobball",
                        event="original_monster_killed",
                        filters={"references": [1, 41]},
                    ),
                ]
            ),
            "plant": dict(
                objectives=[
                    dict(
                        key="seed",
                        event="monster_seed_planted",
                        filters=dict(
                            family_id=68, seed_reference=7361, resource_reference=192
                        ),
                    ),
                ]
            ),
        }
        dungeons = [
            dict(dungeon_id=1, level=1, breeds=(1, 4)),
            dict(dungeon_id=2, level=20, breeds=(41,)),
            dict(dungeon_id=3, level=30, breeds=(1, 4)),
        ]
        progress = [
            dict(key="tofu", current=2, target=2),
            dict(key="gobball", current=1, target=20),
        ]
        hunt = dict(key="hunt", state="in_progress", objectives=progress)
        plant = dict(
            key="plant",
            state="available",
            objectives=[dict(key="seed", current=0, target=20)],
        )
        sections = {
            "board": [plant, dict(hunt)],
            "daily": [dict(hunt), dict(hunt, state="completed")],
            "weekly": [dict(hunt), dict(hunt, state="locked")],
            "first_steps": [
                dict(hunt, objectives=[dict(item, current=0) for item in progress])
            ],
        }
        rows = [dict(key=k, definition=v) for k, v in rules.items()]
        annotate_cards(sections, rows, dungeons)
        self.assertIn("live Gobball", plant["source_hint"])
        self.assertEqual(
            sections["first_steps"][0]["source_hint"], "Dungeons · Tofuhouse, Pastures"
        )
        for card in (sections["board"][1], sections["daily"][0], sections["weekly"][0]):
            self.assertEqual(card["source_hint"], "Dungeon · Pastures")
            self.assertEqual(card["source_achievement_key"], "content-v1.dungeon.2")
            self.assertEqual(card["objectives"][1]["current"], 1)
        self.assertNotIn("source_hint", sections["daily"][1])
        self.assertNotIn("source_hint", sections["weekly"][1])
        annotate_cards({"daily": [hunt]}, rows, dungeons[:1])
        self.assertNotIn("source_hint", hunt)
