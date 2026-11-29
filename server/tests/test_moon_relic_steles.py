from copy import deepcopy
from pathlib import Path
import json
import re
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from wakfu_server import dungeon_stele, dungeon_stele_states
from wakfu_server.achievements import moon_relic_steles as relic


class MoonRelicSteleTests(TestCase):
    @classmethod
    def setUpClass(cls):
        migration = (
            Path(__file__).resolve().parents[1]
            / "migrations/133_native_dungeon_steles.sql"
        ).read_text()
        cls.configs = {
            int(identity): json.loads(payload)
            for identity, payload in re.findall(
                r"^INSERT INTO dungeon_stele_definitions VALUES \((22|23|24|25),'([^']*)'::jsonb\);",
                migration,
                flags=re.MULTILINE,
            )
        }

    def setup_final(self, dungeon, pair=None):
        map_id, _, stele, breed, difficulties, _ = relic.FINALS[dungeon]
        config = self.configs[stele]
        selection = dungeon_stele.plan(
            config, pair if pair is not None else difficulties[:2], []
        )
        selection.update(stele_id=stele, eligible_rewards=True, revision=1)
        snapshot = dict(
            schema=1,
            fight_id=225,
            instance_id=123,
            player_team=0,
            selections=[selection],
        )
        row = dict(
            snapshot=snapshot, configuration=config, instance_id=123, player_team=0
        )
        receipt = dict(
            fight_id=225,
            policy=dungeon_stele_states.POLICY,
            snapshot_sha256=dungeon_stele_states._digest(snapshot),
            initialized=True,
            state_ids=sorted(selection["state_ids"]),
            actor_ids=[-9],
        )
        character = dict(id=10, account_id=20, map_id=map_id, instance_id=123)
        event = dict(
            fight_id=225, completed_dungeon_id=dungeon, original_monsters=[[-9, breed]]
        )
        fight = SimpleNamespace(
            id=225, phase="finished", winner=0, native_dungeon_stele_receipt=receipt
        )
        return character, fight, event, row

    def test_each_actual_pair_settles_its_exact_objective(self):
        expected = {
            104: ((69, 70, 5762), (70, 71, 5763), (69, 71, 5764)),
            106: ((75, 76, 5769), (76, 77, 5770), (75, 77, 5771)),
            109: ((78, 79, 5775), (79, 80, 5776), (78, 80, 5777)),
            110: ((72, 73, 5772), (73, 74, 5773), (72, 74, 5774)),
        }
        for dungeon, outcomes in expected.items():
            for first, second, objective in outcomes:
                with self.subTest(dungeon=dungeon, objective=objective):
                    character, fight, event, row = self.setup_final(
                        dungeon, [first, second]
                    )
                    db, store = Mock(), Mock()
                    db.execute.return_value.fetchone.return_value = row
                    with patch.object(
                        relic.mission_toolkit, "settle", return_value=["earned"]
                    ) as settle:
                        self.assertEqual(
                            relic.settle(db, store, character, fight, event), ["earned"]
                        )
                    settle.assert_called_once_with(
                        db,
                        store,
                        character,
                        token="fight:225",
                        kind=relic.EVENT_KIND,
                        reference=objective,
                    )
                    map_id, object_id, stele, _, _, _ = relic.FINALS[dungeon]
                    self.assertEqual(
                        db.execute.call_args.args[1][:3], (map_id, object_id, stele)
                    )

    def test_missing_terminal_authority_or_wrong_pair_cannot_earn(self):
        character, fight, event, row = self.setup_final(104)
        for issue in (
            "wrong_map",
            "no_final",
            "loss",
            "wrong_boss",
            "before_ready",
            "mismatched_receipt",
            "ineligible",
        ):
            with self.subTest(issue=issue):
                candidate, finished, proof, persisted = deepcopy(
                    (character, fight, event, row)
                )
                if issue == "wrong_map":
                    candidate["map_id"] = 1007
                elif issue == "no_final":
                    persisted = None
                elif issue == "loss":
                    finished.winner = 1
                elif issue == "wrong_boss":
                    proof["original_monsters"] = [[-9, 3864]]
                elif issue == "before_ready":
                    del finished.native_dungeon_stele_receipt
                elif issue == "mismatched_receipt":
                    finished.native_dungeon_stele_receipt["state_ids"] = [4031]
                else:
                    persisted["snapshot"]["selections"][0]["eligible_rewards"] = False
                    finished.native_dungeon_stele_receipt[
                        "snapshot_sha256"
                    ] = dungeon_stele_states._digest(persisted["snapshot"])
                db = Mock()
                db.execute.return_value.fetchone.return_value = persisted
                with patch.object(relic.mission_toolkit, "settle") as settle:
                    self.assertEqual(
                        relic.settle(db, None, candidate, finished, proof), []
                    )
                settle.assert_not_called()
        for pair in ([69], [69, 70, 71]):
            with self.subTest(difficulties=pair):
                character, fight, event, row = self.setup_final(104, pair)
                db = Mock()
                db.execute.return_value.fetchone.return_value = row
                with patch.object(relic.mission_toolkit, "settle") as settle:
                    self.assertEqual(
                        relic.settle(db, None, character, fight, event), []
                    )
                settle.assert_not_called()
