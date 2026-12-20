"""The public reunion consumes one authentic rescue from the chosen branch."""

from unittest.mock import patch

from postgres_case import PostgresCase
from wakfu_server.achievements import srambad_reunion as reunion, storage


class SrambadReunionTests(PostgresCase):
    def test_only_the_owners_original_rescue_unlocks_the_pending_reunion(self):
        account = self.store.register("reunion", "local-reunion-test")["id"]
        owner = self.store.create_character(account, "Reunion Test") | dict(
            map_id=848, instance_id=0
        )
        published = [({"id": "eliocalypse-chapter-two-srambad-reunion"}, ())]
        with (
            self.store.connection() as db,
            patch.object(
                reunion.mission_toolkit, "_event_profiles", return_value=published
            ) as profiles,
        ):
            for companion, branch, source, goal in (
                (2430, 4704, 20753, 9778),
                (2429, 4705, 20754, 9784),
            ):
                state = dict(
                    completed=[companion, branch], running=[4706], objectives=[goal]
                )
                key = f"quest-source-victory:srambad-chapter-two-rescue-{branch}"
                receipt = dict(
                    schema="owned-quest-source-encounters-v1",
                    owner=owner["id"],
                    kind="genuine_original_encounter_victory",
                    source_dialogue={"id": source},
                    group_key=[848, 0, 99],
                    fight_id=31,
                    original_actor_ids=[-21],
                )
                self.assertFalse(reunion.qualified(db, owner, state))
                other_branch, other_source = (
                    (4705, 20754) if branch == 4704 else (4704, 20753)
                )
                with db.transaction(force_rollback=True):
                    other_key = f"quest-source-victory:srambad-chapter-two-rescue-{other_branch}"
                    storage.record_event(db, owner["id"], other_key, receipt)
                    self.assertFalse(reunion.qualified(db, owner, state))
                for kind in (
                    "genuine_original_encounter_victory",
                    "administrative_original_encounter_victory",
                ):
                    with (
                        self.subTest(branch=branch, kind=kind),
                        db.transaction(force_rollback=True),
                    ):
                        storage.record_event(
                            db, owner["id"], key, receipt | {"kind": kind}
                        )
                        self.assertTrue(reunion.qualified(db, owner, state))
                        profiles.assert_called_with(
                            db,
                            dict(
                                kind="scenario_completed", reference=20761, quantity=1
                            ),
                            owner | dict(map_id=843),
                            (),
                        )
                        for change in (
                            dict(running=[]),
                            dict(completed=[branch]),
                            dict(completed=[companion]),
                            dict(objectives=[]),
                            dict(objectives=[goal, 9823]),
                        ):
                            self.assertFalse(
                                reunion.qualified(db, owner, state | change), change
                            )
                        with patch.object(
                            reunion.mission_toolkit, "_event_profiles", return_value=[]
                        ):
                            self.assertFalse(reunion.qualified(db, owner, state))

                for change in (
                    dict(schema="unknown"),
                    dict(kind="administrative_outcome"),
                    dict(owner=owner["id"] + 1),
                    dict(source_dialogue={"id": other_source}),
                    dict(group_key=[843, 0, 99]),
                    dict(group_key=[848, 1, 99]),
                    dict(fight_id=0),
                    dict(fight_id=-1),
                    dict(fight_id=True),
                    dict(fight_id="31"),
                    dict(original_actor_ids=None),
                    dict(original_actor_ids=[]),
                    dict(original_actor_ids=[-21, -21]),
                    dict(original_actor_ids=[0]),
                    dict(original_actor_ids=[True]),
                    dict(original_actor_ids=["-21"]),
                ):
                    with (
                        self.subTest(branch=branch, change=change),
                        db.transaction(force_rollback=True),
                    ):
                        storage.record_event(db, owner["id"], key, receipt | change)
                        self.assertFalse(reunion.qualified(db, owner, state))
