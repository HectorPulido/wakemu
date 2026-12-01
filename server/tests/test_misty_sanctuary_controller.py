from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from wakfu_server import misty_sanctuary_controller as sanctuary


class MistySanctuaryControllerTest(TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 29, tzinfo=timezone.utc)
        self.chamber = sanctuary.CHAMBERS[35125]
        self.store, self.db, self.groups = Mock(), Mock(), Mock()
        self.store.now.return_value = self.now
        self.store.connection.return_value = nullcontext(self.db)
        self.groups.lock = nullcontext()
        owner = self.location(self.chamber.stations[0])
        self.store.character.return_value = owner
        self.db.execute.side_effect = self.sql
        self.progress = None
        self.battle = None
        self.update, self.guard = Mock(), Mock()
        self.opening = {"opening_id": 7, "opened_at": self.now - timedelta(seconds=20)}
        self.effects = [
            patch("wakfu_server.paid_containers._leased_owner", self.guard),
            patch(
                "wakfu_server.achievements.storage.load_locked",
                return_value={"completed": [5332]},
            ),
            patch.object(sanctuary, "_spawn", return_value=("group", "members")),
        ]
        for effect in self.effects:
            effect.start()
            self.addCleanup(effect.stop)

    def location(self, cell):
        return dict(
            id=21,
            account_id=20,
            map_id=1409,
            instance_id=0,
            level=245,
            x=cell[0],
            y=cell[1],
            z=cell[2],
        )

    def sql(self, query, values):
        row = None
        if "select value" in query.lower():
            row = {"value": True}
        elif "select opening_id" in query.lower():
            self.assertIn("FOR UPDATE", query)
            row = self.opening
        elif query.startswith("SELECT b.group_id"):
            row = self.battle
        elif query.startswith("SELECT * FROM misty_sanctuary_alignments"):
            row = self.progress
        elif query.startswith(("INSERT", "DELETE", "UPDATE")):
            self.update(query, values)
        else:
            self.fail(f"Unexpected query {query}")
        return SimpleNamespace(fetchone=lambda: row)

    def tune(self, cell):
        location = self.location(cell)
        self.store.character.return_value = location
        return sanctuary.align(self.store, self.groups, 20, "lease", location, "tune")

    def test_exact_walkable_station_order_routes_only_last_tune_to_spawn(self):
        first, second, third = self.chamber.stations
        self.assertEqual(self.tune(second)[1], None)
        self.update.assert_not_called()
        self.assertIn("Next:", self.tune(first)[0])
        self.assertEqual(self.update.call_args.args[1], (35125, 21, 7, self.now, 1))
        self.progress = dict(opening_id=7, started_at=self.now, next_station=1)
        self.assertIn("Next:", self.tune(second)[0])
        self.assertEqual(self.update.call_args.args[1], (35125, 21, 7, self.now, 2))
        self.progress["next_station"] = 2
        self.assertEqual(self.tune(third)[1], ("group", "members"))
        sanctuary._spawn.assert_called_once()

    def test_late_tune_and_not_current_opening_cannot_skip_reset(self):
        third = self.chamber.stations[2]
        for serial, started in (
            (7, self.now - sanctuary.ALIGNMENT_DURATION),
            (6, self.now),
        ):
            self.progress = dict(opening_id=serial, started_at=started, next_station=2)
            self.assertIn("Station 1/3", self.tune(third)[0])
        sanctuary._spawn.assert_not_called()
        self.update.assert_not_called()

    def test_closed_window_and_foreign_scope_reject_before_spawn(self):
        self.opening["opened_at"] = self.now - timedelta(hours=1)
        with self.assertRaisesRegex(ValueError, "crucible"):
            self.tune(self.chamber.stations[0])
        for scope in ({"map_id": 1410}, {"instance_id": 9}, {"z": 53}):
            location = self.location(self.chamber.stations[0]) | scope
            self.assertFalse(sanctuary.chamber_at(location, 35125))
        sanctuary._spawn.assert_not_called()

    def test_damping_is_specific_to_one_authenticated_battle_actor(self):
        monster = {"id": -401, "ref": 5663, "map_id": 1409, "instance_id": 0}
        values = {
            key: {"current": value, "minimum": -5000, "maximum": 50000}
            for key, value in {
                20: 10000,
                21: 10000,
                22: 10000,
                23: 10000,
                24: 10000,
                28: 630,
            }.items()
        }
        fight = SimpleNamespace(id=119)
        sanctuary.dampen_mastery(fight, monster, values)
        self.assertEqual(values[21]["current"], 10000)
        fight.misty_sanctuary_alignment = dict(
            fight_id=119, actor_id=-401, object_id=35125
        )
        sanctuary.dampen_mastery(fight, monster | {"id": -402}, values)
        self.assertEqual(values[21]["current"], 10000)
        sanctuary.dampen_mastery(fight, monster, values)
        self.assertEqual(
            [values[key]["current"] for key in (20, 21, 22, 23, 24, 28)],
            [10000, 1500, 1500, 1500, 1500, 630],
        )
        with self.assertRaisesRegex(ValueError, "does not belong"):
            sanctuary.dampen_mastery(fight, monster | {"ref": 5753}, values)

    def test_attack_binding_checks_leader_roster_and_original_opening(self):
        owner = self.location(self.chamber.stations[2])
        roster = [{"id": -6754, "ref": 5663}]
        battle = {
            "group_id": 81,
            "object_id": 35125,
            "opening_id": 7,
            "leader_id": owner["id"],
            "actor_id": -6754,
            "roster": roster,
            "fight_id": None,
        }
        key = (1409, 0, 81)

        with (
            patch.object(sanctuary, "_binding", return_value=battle),
            patch.object(sanctuary, "enabled", return_value=True),
            patch.object(sanctuary, "_opening", return_value=self.opening),
            patch(
                "wakfu_server.achievements.misty_sanctuary_missions.admit",
                return_value=[(13312, b"quest")],
            ) as admit,
        ):
            for character, attempted_roster in (
                (owner | {"id": 99}, roster),
                (owner, [{"id": -6754, "ref": 5753}]),
            ):
                with self.assertRaisesRegex(ValueError, "another sanctuary"):
                    sanctuary.bind_fight(
                        self.db, self.store, character, 119, attempted_roster, key
                    )
            self.opening["opening_id"] = 8
            with self.assertRaisesRegex(ValueError, "expired"):
                sanctuary.bind_fight(self.db, self.store, owner, 119, roster, key)
            admit.assert_not_called()
            self.opening["opening_id"] = 7
            bound = sanctuary.bind_fight(self.db, self.store, owner, 119, roster, key)
            self.assertEqual(
                bound,
                {
                    "actor_id": -6754,
                    "fight_id": 119,
                    "object_id": 35125,
                    "packets": [(13312, b"quest")],
                },
            )
            admit.assert_called_once_with(self.db, self.store, owner, 35125, 7)
            self.assertEqual(self.update.call_args.args[1], (119, 81))

    def test_earned_alignment_releases_only_the_applied_native_shell(self):
        monster = {"id": -401, "ref": 5663, "map_id": 1409, "instance_id": 0}
        aura = SimpleNamespace(reference=8818)
        shell = SimpleNamespace(
            reference=8822,
            level=3,
            caster_id=-401,
            target_id=-401,
            uid=19,
        )
        actor = SimpleNamespace(
            controlled=False, state_ledger=SimpleNamespace(entries=[aura, shell])
        )
        fight = SimpleNamespace(
            id=119,
            phase="placement",
            actors={-401: actor},
            _event=Mock(),
            native_npc_initialization_receipts={
                -401: {
                    "ref": 5663,
                    "applications": [
                        {"state_id": 8822, "level": 3, "applied": True},
                    ],
                },
            },
        )
        carrier = SimpleNamespace(effect_class=310, target_id=-401, uid=19)
        retention = SimpleNamespace(
            fight=fight, view=lambda: SimpleNamespace(by_uid={19: carrier})
        )
        dispatcher = SimpleNamespace(native_retention=retention)
        with patch(
            "wakfu_server.combat_state_cleanup.RetainedCleanupAuthority"
        ) as cleanup:
            sanctuary.release_shell(fight, monster, dispatcher)
            cleanup.assert_not_called()
            fight.misty_sanctuary_alignment = {
                "fight_id": 119,
                "actor_id": -401,
                "object_id": 35125,
            }
            cleanup.return_value._remove_state.side_effect = (
                lambda *_args, **_kwargs: actor.state_ledger.entries.remove(shell)
            )
            sanctuary.release_shell(fight, monster, dispatcher)
            cleanup.assert_called_once_with(retention, -401)
            cleanup.return_value._remove_state.assert_called_once_with(
                carrier, forced=True
            )
            self.assertEqual(actor.state_ledger.entries, [aura])
            fight._event.assert_called_once_with(
                "misty_sanctuary_shell_released",
                actor_id=-401,
                object_id=35125,
                shell_uid=19,
            )
