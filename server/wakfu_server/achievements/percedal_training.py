"""Assign owned Percedal training and qualify public combat victories."""

from dataclasses import asdict, dataclass
from uuid import uuid4

from . import recurring_missions

GOULTARD_MAP = 527
MAPS = frozenset({GOULTARD_MAP, 546})
FIGHT_MODEL = 2
CATEGORY = 682
WHISTLE = 25012
COMPANION = 4691
WHISTLE_STATE = 5381
OPENING_EVENT = 1028
SUMMON_EFFECTS = frozenset({254537, 254598})
POLICY = "percedal_training_astrub_v1"
CYCLE_POLICY = "fixed_native_anchor_v1"
CYCLE_ANCHOR_MS = 86400000
CYCLE_PERIOD_SECONDS = 345600
GOULTARD_ACTION = 969
INITIAL_DIALOGUE = ((4149, 10352, 4151), (4151, 10353, 4152), (4152, 10354, 0))
RESET_DIALOGUE = ((4149, 10355, 4152), (4152, 10354, 0))
RECOVERY_DIALOGUE = ((4149, 10357, 4154), (4154, 10358, 0))
LOW_TIER = frozenset({4024, 4025, 4026})


@dataclass(frozen=True)
class Assignment:
    objective: int
    breed: int
    level: int
    habitats: frozenset
    item_reward: int
    xp_reward: int
    xp_first: bool = False

    def reward_signature(self):
        item = self.item_reward, 5, [14168, 1], False
        xp = self.xp_reward, 6, [8164 if self.level == 21 else 1364], False
        return [xp, item] if self.xp_first else [item, xp]


# Original objective names and public encounter habitats reviewed in line 37.
# Rows are quest, objective, breed, item reward, experience reward, XP first.
ASSIGNMENTS = {
    quest: Assignment(objective, breed, level, frozenset(habitats), item, xp, *order)
    for level, habitats, rows in (
        (
            9,
            (GOULTARD_MAP,),
            (
                (4024, 8509, 2616, 7149, 7150),
                (4025, 8510, 2598, 7151, 7152),
                (4026, 8511, 2617, 7153, 7154),
            ),
        ),
        (
            12,
            (527,),
            (
                (4018, 8503, 41, 7137, 7138),
                (4019, 8504, 39, 7139, 7140),
                (4020, 8505, 2, 7141, 7142),
                (4021, 8506, 1, 7143, 7144),
                (4023, 8508, 6, 7147, 7148),
                (4027, 8512, 3, 7155, 7156),
                (4045, 8530, 5, 7191, 7192),
                (4046, 8531, 4, 7193, 7194),
                (4047, 8532, 704, 7195, 7196),
            ),
        ),
        (
            12,
            (546,),
            (
                (4033, 8518, 735, 7167, 7168),
                (4034, 8519, 123, 7169, 7170),
                (4035, 8520, 124, 7171, 7172),
                (4036, 8521, 125, 7173, 7174),
                (4037, 8522, 785, 7175, 7176),
            ),
        ),
        (
            21,
            (527,),
            (
                (3969, 8460, 4077, 7043, 7044, True),
                (4015, 8500, 4076, 7131, 7132),
                (4016, 8501, 4079, 7133, 7134),
                (4017, 8502, 4078, 7135, 7136),
                (4022, 8507, 3214, 7145, 7146),
                (4028, 8513, 3215, 7158, 7157, True),
                (4038, 8523, 88, 7178, 7177, True),
                (4039, 8524, 87, 7180, 7179, True),
                (4040, 8525, 90, 7182, 7181, True),
                (4041, 8526, 271, 7184, 7183, True),
                (4042, 8527, 272, 7186, 7185, True),
                (4044, 8529, 3212, 7190, 7189, True),
            ),
        ),
    )
    for quest, objective, breed, item, xp, *order in rows
}


def eligible_assignments(level, scope):
    return {quest for quest in scope if ASSIGNMENTS[quest].level <= level}


@dataclass(frozen=True)
class ArmedWhistle:
    token: str
    character_id: int
    account_id: int
    generation: str
    item_uid: int
    cycle: int


@dataclass(frozen=True)
class Admission:
    whistle: ArmedWhistle
    quest_id: int
    group_id: int
    map_id: int
    roster: tuple
    party: tuple
    matching_quest_ids: tuple = ()

    @property
    def policy(self):
        return POLICY

    @property
    def qualified_quest_ids(self):
        return self.matching_quest_ids or (self.quest_id,)

    def record(self):
        record = {
            "whistle": asdict(self.whistle),
            "quest_id": self.quest_id,
            "group_id": self.group_id,
            "map_id": self.map_id,
            "roster": [list(row) for row in self.roster],
            "party": [list(row) for row in self.party],
        }
        if self.matching_quest_ids:
            record["matching_quest_ids"] = list(self.matching_quest_ids)
        return record

    @classmethod
    def from_record(cls, record):
        """Restore a server-owned binding from plain durable fight data."""
        if not isinstance(record, dict):
            raise ValueError("Missing durable Percedal admission")
        try:
            admission = cls(
                ArmedWhistle(**record["whistle"]),
                record["quest_id"],
                record["group_id"],
                record["map_id"],
                tuple(tuple(pair) for pair in record["roster"]),
                tuple(tuple(pair) for pair in record["party"]),
                tuple(record.get("matching_quest_ids", ())),
            )
        except (KeyError, TypeError) as error:
            raise ValueError("Malformed durable Percedal admission") from error
        quests = admission.qualified_quest_ids
        if (
            admission.record() != record
            or any(
                type(quest) is not int or quest not in ASSIGNMENTS for quest in quests
            )
            or quests != tuple(sorted(set(quests)))
            or admission.quest_id != quests[0]
            or any(
                admission.map_id not in ASSIGNMENTS[quest].habitats
                or all(
                    breed != ASSIGNMENTS[quest].breed for _, breed in admission.roster
                )
                for quest in quests
            )
            or admission.map_id not in MAPS
            or type(admission.group_id) is not int
            or admission.group_id <= 0
            or (admission.whistle.character_id, admission.whistle.account_id)
            not in admission.party
        ):
            raise ValueError("Invalid durable Percedal admission")
        return admission


@dataclass(frozen=True)
class OpeningSummon:
    fight_id: int
    owner_id: int
    actor_id: int
    event_id: int
    state_id: int
    effect_id: int

    def record(self):
        return asdict(self)


def _source(definition):
    assignment = ASSIGNMENTS[definition["d"]]
    if (
        definition.get("native_class") != "aJM"
        or definition.get("aqb") is not False
        or definition.get("cjG") != CATEGORY
        or definition.get("cjP") != assignment.level
        or definition.get("cjN") is not True
        or definition.get("cjT") != CYCLE_ANCHOR_MS
        or definition.get("cjU") != CYCLE_PERIOD_SECONDS
        or definition.get("cjI") != 'not GetBooleanSystemConfiguration("beta.mode")'
        or [row["d"] for row in definition["cjJ"]] != [assignment.objective]
        or any(row.get("ckf") for row in definition["cjJ"])
        or [(row["d"], row["aeV"], row["ckl"], row["ckk"]) for row in definition["cjK"]]
        != assignment.reward_signature()
    ):
        raise ValueError("Unexpected native Percedal training definition")
    return assignment.objective


def _public_owner(character):
    return (
        character.get("map_id") in MAPS
        and character.get("instance_id") == 0
        and type(character.get("id")) is int
        and character["id"] > 0
        and type(character.get("account_id")) is int
        and character["account_id"] > 0
        and type(character.get("level")) is int
        and character["level"] >= 9
    )


def enroll(
    character, state, definitions, previous, *, now_ms, beta_mode, add_only=False
):
    """Plan the offer selected at the actual terminal dialogue choice.

    The caller checks the signed dialogue and stores one acceptance per quest
    alongside the revised journal and single owned whistle grant.
    """
    if (
        not _public_owner(character)
        or character["map_id"] != GOULTARD_MAP
        or beta_mode is not False
    ):
        raise ValueError("Percedal training is unavailable")
    scope = set(definitions)
    if scope not in (LOW_TIER, ASSIGNMENTS.keys()) or not set(previous) <= scope:
        raise ValueError("Unexpected Percedal training scope")
    if (ASSIGNMENTS.keys() - scope) & set(state.get("active", state["running"])):
        raise ValueError("Another Percedal training tier is already active")
    accepted = {}
    updated = state
    existing = set(state["running"]) | set(state["completed"])
    for quest in sorted(eligible_assignments(character["level"], scope)):
        definition = definitions[quest]
        if definition.get("d") != quest:
            raise ValueError("Mismatched Percedal training definition")
        _source(definition)
        if add_only and (quest in previous or quest in existing):
            continue
        updated, cycle, changed = recurring_missions.begin(
            updated,
            definition,
            now_ms=now_ms,
            previous_cycle=previous.get(quest),
            policy=CYCLE_POLICY,
        )
        if changed:
            accepted[quest] = cycle
    return updated, accepted


def _owns_whistle(character, uid):
    return (
        type(uid) is int
        and uid > 0
        and any(
            item.get("uid") == uid
            and item.get("character_id") == character["id"]
            and item.get("reference") == WHISTLE
            and item.get("quantity") == 1
            and item.get("binding_type") == 4
            and item.get("bound") is True
            for item in character.get("inventory_items", ())
        )
    )


def arm(
    character,
    state,
    definition,
    active_cycles,
    *,
    generation,
    item_uid,
    now_ms,
    beta_mode,
    in_fight,
):
    """Prepare a token for the next qualifying group without consuming the item."""
    _source(definition)
    cycle = recurring_missions.cycle_index(definition, now_ms, policy=CYCLE_POLICY)
    if (
        not _public_owner(character)
        or beta_mode is not False
        or in_fight is not False
        or type(generation) is not str
        or len(generation) != 32
        or any(char not in "0123456789abcdef" for char in generation)
        or not any(
            active_cycles.get(quest) == cycle and quest in state["running"]
            for quest in eligible_assignments(character["level"], ASSIGNMENTS)
        )
        or not _owns_whistle(character, item_uid)
    ):
        raise ValueError("No active owned Percedal training whistle")
    return ArmedWhistle(
        uuid4().hex,
        character["id"],
        character["account_id"],
        generation,
        item_uid,
        cycle,
    )


def admit(
    whistle,
    character,
    state,
    active_cycles,
    *,
    generation,
    group_id,
    fight_model,
    members,
    party,
    now_ms,
):
    """Qualify a leased original public group; consume the token on commit only.

    Party is the durable set of (character, account) pairs for the fight.
    A miss leaves the whistle prepared and leaves this ordinary fight alone.
    """
    if (
        type(whistle) is not ArmedWhistle
        or not _public_owner(character)
        or (character["id"], character["account_id"], generation)
        != (whistle.character_id, whistle.account_id, whistle.generation)
        or type(group_id) is not int
        or group_id <= 0
        or fight_model != FIGHT_MODEL
        or not _owns_whistle(character, whistle.item_uid)
        or type(now_ms) is not int
        or now_ms < CYCLE_ANCHOR_MS
        or (now_ms - CYCLE_ANCHOR_MS) // (CYCLE_PERIOD_SECONDS * 1000) != whistle.cycle
    ):
        return None
    members = tuple(members)
    roster = tuple(sorted((m["id"], m["ref"]) for m in members))
    party = tuple(sorted(party))
    if (
        not roster
        or len({identity for identity, _ in roster}) != len(roster)
        or any(type(identity) is not int or identity >= 0 for identity, _ in roster)
        or any(type(ref) is not int or ref <= 0 for _, ref in roster)
        or len(set(party)) != len(party)
        or not (whistle.character_id, whistle.account_id) in party
        or any(
            m["map_id"] != character["map_id"] or m["instance_id"] != 0 for m in members
        )
    ):
        return None
    breeds = set(ref for _, ref in roster)
    quests = tuple(
        quest
        for quest in sorted(eligible_assignments(character["level"], ASSIGNMENTS))
        if ASSIGNMENTS[quest].breed in breeds
        and character["map_id"] in ASSIGNMENTS[quest].habitats
        and quest in state["running"]
        and active_cycles.get(quest) == whistle.cycle
    )
    if not quests:
        return None
    return Admission(
        whistle,
        quests[0],
        group_id,
        character["map_id"],
        roster,
        party,
        quests if len(quests) > 1 else (),
    )


def finish(
    admission,
    stored_admission,
    character,
    state,
    definition,
    *,
    fight,
    event,
    party,
    opening_summon,
    now_ms,
):
    """Qualify an actual 1028 summon and the original finished PvE roster.

    Stored admission comes from the committed fight binding. The event comes
    from the shared durable PvE winner producer. The opening witness comes
    from the state5381 family307 registration, not from an input packet.
    """
    objective = _source(definition)
    if type(admission) is not Admission or admission.record() != stored_admission:
        return state, [], False
    whistle = admission.whistle
    quest = definition["d"]
    killed = tuple(tuple(row) for row in event.get("original_monsters", ()))
    if (
        (character["id"], character["account_id"])
        != (whistle.character_id, whistle.account_id)
        or not set(admission.party).issubset(party)
        or quest not in admission.qualified_quest_ids
        or event.get("fight_id") != fight.id
        or fight.phase != "finished"
        or len({identity for identity, _ in killed}) != len(killed)
        or not set(killed).issubset(admission.roster)
        or not any(breed == ASSIGNMENTS[quest].breed for _, breed in killed)
        or fight.winner not in (0, 1)
        or recurring_missions.cycle_index(definition, now_ms, policy=CYCLE_POLICY)
        != whistle.cycle
    ):
        return state, [], False
    if (
        type(opening_summon) is not OpeningSummon
        or opening_summon.fight_id != fight.id
        or opening_summon.owner_id != whistle.character_id
        or opening_summon.event_id != OPENING_EVENT
        or opening_summon.state_id != WHISTLE_STATE
        or opening_summon.effect_id not in SUMMON_EFFECTS
    ):
        return state, [], False
    actor_id = opening_summon.actor_id
    actor = fight.actors.get(actor_id)
    registration = getattr(fight, "native_summon_registrations", {}).get(actor_id, {})
    origin = getattr(actor, "native_summon_source", None) or {}
    if (
        type(actor_id) is not int
        or actor_id <= 0
        or actor is None
        or actor.team != fight.winner
        or registration.get("actor_id") != actor_id
        or registration.get("caster_id") != whistle.character_id
        or registration.get("authority", {}).get("breed_id") != COMPANION
        or origin.get("ref") != COMPANION
        or origin.get("caster_id") != whistle.character_id
    ):
        return state, [], False
    return recurring_missions.finish(
        state,
        definition,
        objective,
        now_ms=now_ms,
        accepted_cycle=whistle.cycle,
        policy=CYCLE_POLICY,
    )
