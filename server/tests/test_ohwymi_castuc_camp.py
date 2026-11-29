import json
from pathlib import Path
import struct
import unittest

from postgres_case import PostgresCase

from wakfu_server import owned_story_controller


PROFILES = (
    Path(__file__).resolve().parents[1] / "wakfu_server/maps/owned_story_profiles"
)


class OhwymiCastucCampTests(unittest.TestCase):
    def setUp(self):
        self.story = json.loads((PROFILES / "ohwymi-castuc-camp-800.json").read_text())
        self.receipts = set()

    def plan(self, kind, reference):
        return owned_story_controller.plan(
            self.story, self.receipts, kind=kind, reference=reference
        )

    def settle(self, kind, reference):
        step = self.plan(kind, reference)
        self.assertIsNotNone(step)
        self.receipts.add(step["id"])
        self.assertIsNone(self.plan(kind, reference))
        return step["effects"]

    def test_spokes_require_the_preceding_dispatch_signal_and_return(self):
        self.assertIsNone(self.plan("native_travel", 21715))
        self.settle("world_ready", 800)
        self.assertIsNone(self.plan("native_travel", 21715))
        self.settle("emote_performed", 20001)

        for departure, signal, returning, objective in (
            (21715, 20033, 21716, 3815),
            (21714, 20003, 21717, 3816),
            (21713, 20010, 21718, 3817),
        ):
            with self.subTest(objective=objective):
                self.assertIsNone(self.plan("emote_performed", signal))
                self.assertIsNone(self.plan("native_travel", returning))
                self.settle("native_travel", departure)
                self.assertIsNone(self.plan("native_travel", returning))
                self.settle("emote_performed", signal)
                self.assertEqual(
                    self.settle("native_travel", returning),
                    [
                        dict(
                            kind="quest_objective",
                            quest_id=1754,
                            objective_id=objective,
                        )
                    ],
                )

    def test_native_links_select_only_the_declared_endpoints(self):
        from wakfu_server import owned_story_native_links

        body = struct.pack(">qiBi", 21715, 1516, 0, 2)
        selected = owned_story_native_links.selected_link(self.story, body)
        self.assertEqual(selected["requires"], ["chief-greeting-sent"])
        wrong_destination = struct.pack(">qiBi", 21715, 1518, 0, 2)
        self.assertIsNone(
            owned_story_native_links.selected_link(self.story, wrong_destination)
        )


class OhwymiCampLessonPostgresTests(PostgresCase):
    def test_owned_camp_lesson_teaches_only_missing_default_gestures(self):
        filename = PROFILES / "ohwymi-castuc-camp-800.configuration.v2.json"
        configuration = json.loads(filename.read_text())
        story = owned_story_controller.policy(configuration)
        entry = configuration["route"]["native_generic_entry"]
        account = self.store.register("ohwymi-camp-lesson", "test-password")["id"]
        actor = self.store.create_character(account, "Ohwymi Relay")
        gesture_ids = (20001, 20003, 20010, 20025, 20033)

        with self.store.connection() as db:
            db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account,))

            def teach(running, route=entry):
                return owned_story_controller._teach_entry_emotes(
                    db, self.store, actor, story, route, {"running": running}
                )

            def known():
                return tuple(
                    row["emote_id"]
                    for row in db.execute(
                        "SELECT emote_id FROM account_emote_knowledge "
                        "WHERE account_id=%s ORDER BY emote_id",
                        (account,),
                    ).fetchall()
                )

            self.assertEqual(teach([1752]), [])
            self.assertEqual(known(), ())
            db.execute(
                "UPDATE settings SET value='{\"unlock_all\":false}'::jsonb "
                "WHERE name='emote_policy'"
            )
            self.assertEqual(teach([1759]), [])
            with self.assertRaisesRegex(ValueError, "authenticated phases"):
                teach([1752], {"phase_quests": [1752]})
            self.assertEqual(known(), ())
            db.execute(
                "INSERT INTO account_emote_knowledge(account_id,emote_id) VALUES(%s,%s)",
                (account, 20001),
            )

            packets = teach([1752])
            learned = [
                struct.unpack(">iB", body)[0] for op, body in packets if op == 12266
            ]
            self.assertEqual(learned, list(gesture_ids[1:]))
            self.assertEqual(known(), gesture_ids)
            self.assertEqual(teach([1754]), [])
