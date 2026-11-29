"""Antidote presentations after the owner's actual paid Otomai reply."""

import struct
import time
from dataclasses import dataclass

from wakfu_server.achievements import conversation_supplies, mission_toolkit, storage
from wakfu_server.npc_world import nearby

QUEST = 3095
TALK = 6937
DRINK = 6938
TEARS = 21602
ANTIDOTE = 21603
ACTOR = -2251799934994433
SOURCE = dict(
    quest_id=QUEST,
    objective_id=TALK,
    speaker_id=ACTOR,
    reference_id=4273,
    action_id=851,
    node_id=3850,
    choice_id=9731,
    item_reference=TEARS,
    item_quantity=4,
)
MAP = dict(map_id=1120, instance_id=0)
ANCHOR = dict(**MAP, x=5, y=4, z=4, interaction_range=1)
SCENARIO = 2243
START = 18385
FINISH = 18386
DURATION_SECONDS = 84
SETTLEMENT_TOKEN = "zinit:3095:drank-first-antidote"


@dataclass(frozen=True)
class AntidoteStage:
    quest: int
    paid_objective: int
    drink_objective: int
    item: int
    node: int
    choice: int
    start: int
    finish: int
    duration: int
    token: str

    @property
    def source(self):
        return dict(
            SOURCE,
            quest_id=self.quest,
            objective_id=self.paid_objective,
            node_id=self.node,
            choice_id=self.choice,
        )

    @property
    def receipt(self):
        return f"native-quest-delivery:{self.quest}:{self.paid_objective}"


FIRST = AntidoteStage(
    QUEST,
    TALK,
    DRINK,
    ANTIDOTE,
    SOURCE["node_id"],
    SOURCE["choice_id"],
    START,
    FINISH,
    DURATION_SECONDS,
    SETTLEMENT_TOKEN,
)
SECOND = AntidoteStage(
    3235,
    6767,
    6768,
    21695,
    3856,
    9740,
    18396,
    18397,
    61,
    "zinit:3235:drank-second-antidote",
)
STAGES = (FIRST, SECOND)
FINISH_EVENTS = frozenset(stage.finish for stage in STAGES)


@dataclass(frozen=True)
class Offer:
    account_id: int
    actor_id: int
    generation: str
    deadline: float
    stage: AntidoteStage = FIRST


def placement_allowed(character):
    return nearby(character, ANCHOR)


def _eligible(db, character, stage):
    if not placement_allowed(character):
        return False
    state = storage.load_locked(db, character["id"])
    if (
        stage.quest not in state["running"]
        or stage.paid_objective not in state["objectives"]
        or stage.drink_objective in state["objectives"]
        or conversation_supplies.quantity(character, stage.item) < 1
    ):
        return False
    row = db.execute(
        "SELECT payload FROM character_achievement_events "
        "WHERE character_id=%s AND event_key=%s",
        (character["id"], stage.receipt),
    ).fetchone()
    proof = {} if row is None else row["payload"]
    return all(
        proof.get(key) == value
        for key, value in dict(
            stage.source,
            character_id=character["id"],
            account_id=character["account_id"],
            kind="qualified_native_quest_conversation_v1",
        ).items()
    )


def presentation_packet(stage=FIRST):
    return 13411, struct.pack(">BiiBq", 0, stage.start, SCENARIO, 1, ACTOR)


def offer(
    store, account_id, generation, character, *, stage=FIRST, clock=time.monotonic
):
    """Offer only after an actual paid story reply, including on later reopen."""
    if account_id != character.get("account_id") or not placement_allowed(character):
        return None
    with store.connection() as db:
        if not _eligible(db, character, stage):
            return None
    return Offer(
        account_id, character["id"], generation, clock() + stage.duration, stage
    )


def finish(
    store,
    account_id,
    generation,
    character,
    offered,
    *,
    callback=None,
    clock=time.monotonic,
):
    """Debit real quest inventory and settle the pending final objective once."""
    if (
        type(offered) is not Offer
        or (offered.account_id, offered.actor_id, offered.generation)
        != (account_id, character["id"], generation)
        or not placement_allowed(character)
        or (callback is not None and callback != offered.stage.finish)
        or clock() < offered.deadline
    ):
        return None
    stage = offered.stage
    from wakfu_server.native_generic_rewards import _payment
    from wakfu_server.simple_item_actions import _idle

    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character["id"], selected=True)
        actual = store.character(account_id, character["id"], db)
        if not _eligible(db, actual, stage):
            return []
        _idle(db, actual["id"], store.now())
        paid, packets, consumed = _payment(
            db, store, actual, dict(group_cod=stage.item, group_coe=1)
        )
        if (
            len(consumed) != 1
            or consumed[0].get("quest_item") is not True
            or consumed[0].get("reference") != stage.item
            or consumed[0].get("consumed") != 1
            or consumed[0].get("character_id") != actual["id"]
        ):
            raise ValueError("Original selected owner's antidote debit did not settle")
        objective_packets = mission_toolkit.settle(
            db, store, paid, stage.token, "scenario_completed", stage.finish
        )
        if (
            stage.drink_objective
            not in storage.load_locked(db, paid["id"])["objectives"]
        ):
            raise ValueError("Antidote stage lacks its published final objective")
    closing = 13411, struct.pack(">BiiB", 0, stage.finish, SCENARIO, 0)
    return [closing, *packets, *objective_packets]
