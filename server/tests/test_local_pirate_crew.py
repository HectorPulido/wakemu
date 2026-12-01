from copy import deepcopy
import unittest
from unittest.mock import Mock, patch

from wakfu_server.achievements import source_quest_encounters
from wakfu_server.objectives import local_pirate_crew as pirate


def group(identity):
    return dict(
        key=(527, 0, identity),
        members=[
            dict(id=-identity - i, ref=ref, level=level, effective_level=level)
            for i, (ref, level) in enumerate(pirate.FORMATION)
        ],
    )


class LocalPirateCrewTests(unittest.TestCase):
    def test_pinned_archived_objective_keeps_exact_original_payout(self):
        document = next(
            document
            for document in source_quest_encounters.registered_documents()
            if document["definitions"][0]["d"] == pirate.DEFINITION
        )
        binding, definition = document["bindings"][0], document["definitions"][0]
        pirate.validate_binding(binding, definition)
        self.assertEqual(binding["objective_id"], 8652)
        self.assertEqual(
            [(row["d"], row["ckl"]) for row in definition["cjK"]],
            [(7793, [21001, 20]), (7794, [732590])],
        )
        self.assertIsNone(binding["scenario"])
        for rejected in (
            dict(binding, approaches=[[93, 2, 6]]),
            dict(binding, roster=binding["roster"][1:]),
        ):
            with self.assertRaises(ValueError):
                pirate.validate_binding(rejected, definition)

    def test_current_scope_requires_exact_owner_period_and_real_level_receipt(self):
        character = {"id": 7, "account_id": 8, "level": 52}
        db = Mock()
        moment = pirate.ANCHOR_MS + pirate.DAY_MS * 10 + 123
        receipt = pirate.receipt_fact(character, 10)
        stored = dict(payload=receipt, accepted_at_ms=moment - 1, real_level=52)
        with (
            patch.object(pirate, "enabled", return_value=True),
            patch(
                "wakfu_server.objectives.environmental_recurring_storage._now",
                return_value=moment,
            ),
        ):
            db.execute.return_value.fetchone.return_value = stored
            self.assertEqual(
                pirate.current_scope(db, character),
                {
                    "period": 10,
                    "accepted_at_ms": moment - 1,
                    "receipt_key": pirate.receipt_key(10),
                },
            )
            for changed in (
                dict(stored, payload=dict(receipt, account_id=9)),
                dict(stored, payload=dict(receipt, period_index=9)),
                dict(stored, real_level=50),
                dict(stored, accepted_at_ms=moment + 1),
            ):
                db.execute.return_value.fetchone.return_value = changed
                self.assertIsNone(pirate.current_scope(db, character))

    def test_compiled_personal_group_scope_requires_all_three_at_original_levels(self):
        members = group(300)["members"]
        self.assertTrue(pirate.valid_formation(members))
        self.assertFalse(pirate.valid_formation(members[1:]))
        wrong_grade = deepcopy(members)
        wrong_grade[0]["effective_level"] = 64
        self.assertFalse(pirate.valid_formation(wrong_grade))

    def test_expiry_hides_only_its_own_pirate_receipts(self):
        current, expired, ordinary = group(300), group(400), group(500)
        db = Mock()
        db.execute.return_value = [
            dict(
                event_key=f"quest-source-actor:{identity}",
                payload=dict(
                    group_key=list(source["key"]),
                    members=source["members"],
                    pirate_acceptance={"period": period},
                ),
            )
            for identity, source, period in ((300, current, 10), (400, expired, 9))
        ]
        current = dict(current, members=tuple(current["members"]))
        expired = dict(expired, members=tuple(expired["members"]))
        with (
            patch.object(pirate, "enabled", return_value=True) as feature,
            patch(
                "wakfu_server.objectives.environmental_recurring_storage._now",
                return_value=pirate.ANCHOR_MS + pirate.DAY_MS * 10,
            ),
        ):
            self.assertEqual(
                pirate.active_groups(db, [current, expired, ordinary]),
                [current, ordinary],
            )
            feature.return_value = False
            self.assertEqual(pirate.active_groups(db, [current, ordinary]), [ordinary])
