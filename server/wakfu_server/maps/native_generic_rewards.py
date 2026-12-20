"""Original free GenericActivable item effects with explicit lifecycle policy.

The native12870 action has no request nonce. Inventory guards are rechecked
under the owner lock on every action; only explicitly reconstructed once rules
use a permanent marker. A new action after consumption may reacquire an item.
"""

from dataclasses import dataclass
import hashlib
import json
import secrets
from types import SimpleNamespace
import struct
import uuid
import re
import math

from psycopg.types.json import Jsonb
from wakfu_server import (
    amakna_weeding_sources,
    frigost_rum,
    pandalucia_ghost_capture,
    pandalucia_library,
    pandalucia_plantala_trap,
)

_EARNED_ARTIFACT_REWARDS = {
    (325, 27553, 1146): (2795, 21598),
    (554, 27669, 1163): (2819, 21599),
}


def _reward_inventory_view(character, rule):
    """Use actually owned inventory when awarding these original artifacts."""
    expected = _EARNED_ARTIFACT_REWARDS.get(
        (rule["map_id"], rule["object_id"], rule.get("descriptor_id"))
    )
    projection = character.get("exploration_secrets")
    if expected is None or not projection:
        return character
    effect_id, item_id = expected
    if not any(
        effect["effect_reference"] == effect_id
        and effect["effect_type"] == 12
        and effect["item_reference"] == item_id
        for effect in rule["effects"]
    ):
        return character
    # The independent travel projection never satisfies this chest's quantity
    # guard. The normal evaluator still reads the persisted account quest bag.
    projected_items = tuple(
        reference
        for reference in projection["account_item_refs"]
        if reference != item_id
    )
    return dict(
        character,
        exploration_secrets=dict(projection, account_item_refs=projected_items),
    )


def _inventory_loot_leaf(db, effect):
    """Prove a single deterministic original leaf before permitting reacquisition."""
    row = db.execute(
        "SELECT payload,source_sha256 FROM native_random_item_tables WHERE reference=%s",
        (effect["loot_list_id"],),
    ).fetchone()
    if row is None or row["source_sha256"] != effect["loot_source_sha256"]:
        raise ValueError("Inventory-repeatable loot lacks its original table")
    table = row["payload"]
    entries = table.get("gBN")
    if (
        type(table.get("d")) is not int
        or table["d"] != effect["loot_list_id"]
        or type(table.get("czg")) is not int
        or table["czg"] != 1
        or not isinstance(entries, list)
        or len(entries) != 1
    ):
        raise ValueError("Inventory-repeatable loot requires one guaranteed leaf")
    leaf = entries[0]
    if (
        type(leaf.get("aAi")) is not int
        or leaf["aAi"] <= 0
        or leaf.get("cqA") is not False
        or type(leaf.get("cqy")) is not int
        or type(leaf.get("cqz")) is not int
        or not 1 <= leaf["cqy"] <= 32767
        or leaf.get("cqz") != leaf["cqy"]
        or (leaf.get("bfh"), leaf.get("czl"), leaf.get("csE")) != (1, 0, 1)
        or any(type(leaf.get(key)) is not int for key in ("bfh", "czl", "csE"))
        or leaf.get("gBO") != []
        or not isinstance(leaf.get("czk"), str)
        or leaf["czk"] != ""
        and not _positive_inventory_guard(leaf["czk"], leaf["aAi"])
        or type(leaf.get("cmY")) not in (int, float)
        or not math.isfinite(leaf["cmY"])
        or not (leaf["cmY"] == -1 or leaf["cmY"] > 0)
    ):
        raise ValueError("Inventory-repeatable loot is not a guaranteed native item")
    return leaf


def _inventory_loot_reference(db, effect):
    return _inventory_loot_leaf(db, effect)["aAi"]


def _inventory_loot_guard(db, effect):
    """The original quantity guard may be on the effect or its sole loot leaf."""
    leaf = _inventory_loot_leaf(db, effect)
    return _positive_inventory_guard(
        effect["criterion"], leaf["aAi"]
    ) or _positive_inventory_guard(leaf["czk"], leaf["aAi"])


def _positive_inventory_guard(criterion, reference):
    """Recognize an original positive conjunction, never an OR bypass."""
    terms = re.split(r"\s+and\s+|\s*&&\s*", criterion.strip())
    guard = re.compile(rf"GetItemQuantity\({reference}\)\s*(?:==|<=)\s*0")
    prerequisite = re.compile(
        r"(?:IsAchievementRunning|IsAchievementActive|IsAchievementComplete|IsAchievementObjectiveComplete)\([1-9][0-9]*\)"
    )
    level = re.compile(r"GetRealLevel\(\)\s*>=\s*[1-9][0-9]*")
    return any(guard.fullmatch(term.strip()) for term in terms) and all(
        guard.fullmatch(term.strip())
        or prerequisite.fullmatch(term.strip())
        or re.fullmatch(
            r"not\s+IsAchievementObjectiveComplete\([1-9][0-9]*\)", term.strip()
        )
        or level.fullmatch(term.strip())
        for term in terms
    )


def external_quest_scripts(db, rule, *, map_id, object_id):
    """Resolve absent client callbacks owned by guarded quest interactions."""
    rows = db.execute(
        "SELECT native_effect_reference,native_criterion FROM quest_interactive_bindings "
        "WHERE map_id=%s AND object_id=%s AND action_id=%s AND parameter=0 "
        "AND script_id=0 AND native_effect_reference>0",
        (map_id, object_id, rule["wire_action"]),
    ).fetchall()
    effects = {effect["effect_reference"]: effect for effect in rule["effects"]}
    result = set()
    for row in rows:
        reference = row["native_effect_reference"]
        effect = effects.get(reference)
        if (
            effect is None
            or effect["effect_type"] != 1
            or effect["criterion"] != row["native_criterion"]
        ):
            raise ValueError("External quest callback differs from its native effect")
        result.add(reference)
    return result


def weighted_snowdrift(map_id, object_id, descriptor_id):
    """The only supported paired native snow-search program."""
    return (map_id, object_id, descriptor_id) == (1124, 28532, 1279)


def despair_book_lane(map_id, object_id, descriptor_id):
    """The book is the crypt chest's second original action."""
    return (map_id, object_id, descriptor_id) == (1350, 33237, 1469)


def hot_machine(map_id, object_id):
    return (map_id, object_id) == (507, 18153)


def validate_hot_instructions(rule, effects, approaches):
    """Reserve the paid first action for interactive mission 1197."""
    if (
        (rule["descriptor_id"], rule["wire_action"], rule["mru"]) != (113, 1, 203)
        or (rule["group_id"], rule["native_action_id"]) != (153, 153)
        or (rule["group_cod"], rule["group_coe"], rule["group_cog"]) != (0, 0, 0)
        or rule["group_cof"] is not True
        or rule["action_criterion"] != ""
        or rule["lifecycle_mode"] != "ONCE_PER_CHARACTER_RECONSTRUCTED"
        or sorted(approaches) != [[-5, -56, -2], [-4, -57, -2]]
        or [
            (e["effect_reference"], e["effect_type"], e["criterion"], e["loot_list_id"])
            for e in effects
        ]
        != [(315, 4, "", 2298)]
    ):
        raise ValueError("H.O.T. instructions require the original free second action")


def _rule(db, map_id, object_id):
    row = db.execute(
        "SELECT p.*,l.* FROM native_generic_reward_locations l "
        "JOIN native_generic_reward_programs p USING(policy_id) "
        "WHERE l.map_id=%s AND l.object_id=%s",
        (map_id, object_id),
    ).fetchone()
    if row is None:
        return None
    rule = dict(row)
    rule["approaches"] = [
        [r[k] for k in ("x", "y", "z")]
        for r in db.execute(
            "SELECT x,y,z FROM native_generic_reward_approaches WHERE map_id=%s AND object_id=%s ORDER BY x,y,z",
            (map_id, object_id),
        ).fetchall()
    ]
    rule["effects"] = [
        dict(r)
        for r in db.execute(
            "SELECT * FROM native_generic_reward_effects WHERE policy_id=%s ORDER BY effect_order",
            (rule["policy_id"],),
        ).fetchall()
    ]
    snowdrift = weighted_snowdrift(map_id, object_id, rule["descriptor_id"])
    library = pandalucia_library.is_source(map_id, object_id, rule["descriptor_id"])
    expected_weight = (
        pandalucia_library.LANES[0][1] if library else (50 if snowdrift else 1)
    )
    if (
        rule["sealed"] is not True
        or not rule["authority"]
        or not rule["approaches"]
        or rule["lifecycle_mode"]
        not in ("NATIVE_INVENTORY_GUARD", "ONCE_PER_CHARACTER_RECONSTRUCTED")
        or rule["raw_cob"] != expected_weight
        or library
        and (
            rule["wire_action"] != 0
            or rule["group_cog"] != pandalucia_library.DURATION_MS
            or rule["action_criterion"]
            or any(effect["criterion"] for effect in rule["effects"])
        )
        or snowdrift
        and (
            rule["wire_action"] != 0
            or [
                (e["effect_reference"], e["effect_type"], e["parameters"])
                for e in rule["effects"]
            ]
            != [(2966, 12, ["22799", "1"])]
        )
        or rule["group_cnd"] != 0
        or any(
            type(rule[k]) is not int or rule[k] < 0 for k in ("group_cod", "group_coe")
        )
        or (rule["group_cod"] == 0) != (rule["group_coe"] == 0)
        or rule["group_coe"] > 32767
        or (rule["group_cod"] > 0 and rule["group_cof"] is not True)
        or rule["approach_policy"] != "wakemu.reconstructed-cardinal-native-walkable.v1"
        or not rule["effects"]
    ):
        raise ValueError("Unqualified native generic reward program")
    if hot_machine(map_id, object_id):
        validate_hot_instructions(rule, rule["effects"], rule["approaches"])
    if despair_book_lane(map_id, object_id, rule["descriptor_id"]) and (
        rule["wire_action"] != 1
        or rule["native_action_id"] != 1865
        or rule["group_id"] != 1814
        or rule["group_cog"] != 0
        or rule["action_criterion"] != ""
        or rule["lifecycle_mode"] != "ONCE_PER_CHARACTER_RECONSTRUCTED"
        or [
            (e["effect_reference"], e["effect_type"], e["criterion"], e["parameters"])
            for e in rule["effects"]
        ]
        != [
            (
                3330,
                12,
                "IsAchievementActive(4952)\r\nand IsAchievementObjectiveComplete(10197)",
                ["29436", "1"],
            )
        ]
    ):
        raise ValueError("Despair book lost its exact native post-victory lane")
    if map_id == 1309 and object_id in _VOID_PILLARS:
        pillar = void_pillar_action(map_id, object_id, rule["descriptor_id"])
        if pillar is None or (rule["group_id"], rule["native_action_id"]) != pillar[:2]:
            raise ValueError("Void Spiral pillar lost its original inspection lane")
    for effect in rule["effects"]:
        kind = effect["effect_type"]
        if (
            kind not in (1, 4, 12)
            or type(effect["effect_reference"]) is not int
            or effect["effect_reference"] <= 0
            or len(effect["source_sha256"]) != 64
        ):
            raise ValueError("Unsupported native generic effect")
        if kind == 12 and (
            effect["item_reference"] is None
            or effect["item_quantity"] is None
            or effect["parameters"]
            != [str(effect["item_reference"]), str(effect["item_quantity"])]
            or effect["item_reference"] <= 0
            or not 1 <= effect["item_quantity"] <= 32767
        ):
            raise ValueError("Native item reward differs from its original parameters")
        if kind == 4 and (
            effect["loot_list_id"] is None
            or effect["parameters"] != [str(effect["loot_list_id"])]
            or not effect["loot_source_sha256"]
        ):
            raise ValueError("Native loot reward differs from its original table")
        if kind != 1 and rule["lifecycle_mode"] == "NATIVE_INVENTORY_GUARD":
            qualified = kind == 12 and _positive_inventory_guard(
                effect["criterion"], effect["item_reference"]
            )
            if kind == 4:
                if sum(row["effect_type"] != 1 for row in rule["effects"]) != 1:
                    raise ValueError(
                        "Repeatable native loot requires one item-producing effect"
                    )
                qualified = _inventory_loot_guard(db, effect)
            if not qualified:
                raise ValueError(
                    "Inventory-repeatable reward lacks its native quantity guard"
                )
    return rule


def definition(store, map_id, object_id):
    with store.connection() as db:
        return _rule(db, map_id, object_id)


def _source(rule):
    from wakfu_server import native_catalog
    from wakfu_server.paths import DATA_ROOT

    from wakfu_server.native_catalog_compatibility import require_source_revision

    require_source_revision(
        rule["catalog_revision"],
        (
            "native-map-objects.json",
            "native-interactive-states.json",
            f"combat-maps/{rule['map_id']}.json",
        ),
    )
    current_revision = native_catalog.release()
    original = native_catalog.record(
        DATA_ROOT / "native-map-objects.json", "$", str(rule["object_id"])
    )
    state = native_catalog.record(
        DATA_ROOT / "native-interactive-states.json", "objects", str(rule["object_id"])
    )
    with native_catalog._database().connection() as db:
        terrain = db.execute(
            "SELECT sha256 FROM native_catalog_documents WHERE revision=%s AND path=%s",
            (current_revision, f"combat-maps/{rule['map_id']}.json"),
        ).fetchone()
    if (
        current_revision != native_catalog.release()
        or original is None
        or original.get("type") != "GenericActivableInteractiveElement"
        or original.get("map_id") != rule["map_id"]
        or [original.get(k) for k in ("x", "y", "z")]
        != [rule[k] for k in ("x", "y", "z")]
        or original.get("payload_hex") != rule["payload_hex"]
        or terrain is None
        or terrain["sha256"] != rule["geometry_sha256"]
    ):
        raise ValueError("Generic reward differs from its original world source")
    if rule["state_payload_hex"] is None:
        if state is not None:
            raise ValueError("Unexpected native generic state")
    elif (
        state is None
        or state.get("map_id") != rule["map_id"]
        or state.get("type") != "GenericActivableInteractiveElement"
        or state.get("payload_hex") != rule["state_payload_hex"]
    ):
        raise ValueError("Generic reward differs from its original state")


def _digest(rule):
    return hashlib.sha256(
        json.dumps(
            rule, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def _products(db, effect, *, allowed):
    if effect["effect_type"] == 12:
        return {effect["item_reference"]: effect["item_quantity"]}
    from wakfu_server.random_item_actions import draw_products

    def lookup(reference):
        row = db.execute(
            "SELECT payload,source_sha256 FROM native_random_item_tables WHERE reference=%s",
            (reference,),
        ).fetchone()
        if row is None or row["source_sha256"] != effect["loot_source_sha256"]:
            raise ValueError("Missing exact original generic loot table")
        return row["payload"]

    # Reuse the existing qualified table/quantity/weight resolver. No global
    # loot eligibility bypass, bag-opening item or guessed output is introduced.
    return draw_products(
        effect["loot_list_id"],
        lookup,
        SimpleNamespace(randbelow=secrets.randbelow),
        entry_allowed=allowed,
    )


def _payment(db, store, character, rule):
    """Reuse carried/QUEST/account-QUEST payment without projected substitutes."""
    if rule["group_cod"] == 0:
        return character, [], []
    from wakfu_server.dungeon_entry_payment import consume
    from wakfu_server.quest_inventory import changes
    from wakfu_server.characters.exploration_secrets import account_packet

    rows = consume(db, (character["id"],), rule["group_cod"], rule["group_coe"])
    after = store.character(character["account_id"], character["id"], db)
    packets = [
        (12470, struct.pack(">qh", row["uid"], -row["consumed"]))
        for row in rows
        if not row.get("quest_item") and not row.get("account_quest_item")
    ]
    if any(row.get("quest_item") for row in rows):
        packets.extend(changes(character, after))
    if any(row.get("account_quest_item") for row in rows):
        packets.append(account_packet(db, character["account_id"]))
    return after, packets, [dict(row) for row in rows]


OPERATION_SCHEMA = "native-generic-reward-operation-v1"
_TIMED_MEMORIALS = {27670: (2820, 6933), 27671: (2821, 6934), 27672: (2822, 6935)}


_TIMED_PRESENT_BEACONS = {
    24996: (2177, 4817),
    24997: (2178, 4818),
    24998: (2179, 4819),
}


@dataclass(frozen=True)
class _TimedQuestAction:
    effect_reference: int
    parameters: tuple[str, ...]
    quest_id: int
    objective_id: int
    prerequisite: int | None
    second_visual_reference: int | None = None
    wire_action: int = 0
    duration_ms: int = 5000

    @property
    def effects(self):
        effects = [(self.effect_reference, 1, list(self.parameters))]
        if self.second_visual_reference is not None:
            effects.append((self.second_visual_reference, 1, []))
        return effects

    @property
    def criterion(self):
        if self.prerequisite is None:
            return (
                f"IsAchievementRunning({self.quest_id}) "
                f"and !IsAchievementObjectiveComplete({self.objective_id})"
            )
        return (
            f"IsAchievementRunning({self.quest_id})\r\n"
            f"and IsAchievementObjectiveComplete({self.prerequisite})\r\n"
            f"and not IsAchievementObjectiveComplete({self.objective_id})"
        )


_TIMED_PANDALUCIA_ACTIONS = {
    32068: _TimedQuestAction(3207, (), 4663, 9601, 9600),
    32069: _TimedQuestAction(3208, (), 4663, 9602, 9600),
    32070: _TimedQuestAction(3209, (), 4663, 9603, 9600),
    32071: _TimedQuestAction(3210, (), 4663, 9604, 9600),
    32105: _TimedQuestAction(3212, ("false",), 4666, 9622, 9618),
    32106: _TimedQuestAction(3213, ("false",), 4666, 9623, 9622),
    32107: _TimedQuestAction(3214, ("false",), 4666, 9624, 9623),
    32109: _TimedQuestAction(3215, ("false",), 4669, 9644, 9643),
    32110: _TimedQuestAction(3216, ("false",), 4669, 9645, 9644),
    32111: _TimedQuestAction(3217, ("false",), 4669, 9646, 9645),
    32118: _TimedQuestAction(3222, (), 4673, 9664, 9663),
    32122: _TimedQuestAction(3223, ("true",), 4659, 9589, 9588),
}
_TIMED_CANYON_ACTIONS = {
    32112: _TimedQuestAction(3218, ("false",), 4671, 9656, 9651),
    32113: _TimedQuestAction(3219, ("false",), 4671, 9653, 9656),
    32114: _TimedQuestAction(3220, ("false",), 4671, 9654, 9653),
    32115: _TimedQuestAction(3221, ("false",), 4671, 9655, 9654),
}


_TIMED_PINGWIN_STELES = {
    32867: _TimedQuestAction(3290, ("false",), 4838, 10073, 10084),
    32868: _TimedQuestAction(3291, ("false",), 4838, 10074, 10084),
}


_TIMED_WILD_BEACH_ACTIONS = {
    27557: _TimedQuestAction(2798, ("true",), 3280, 6900, None, duration_ms=6000),
    27559: _TimedQuestAction(2799, ("true",), 3280, 6901, None, duration_ms=6000),
    27560: _TimedQuestAction(2800, ("true",), 3280, 6902, None, duration_ms=6000),
    27562: _TimedQuestAction(2801, ("true",), 3280, 6903, None, duration_ms=6000),
    27584: _TimedQuestAction(2802, ("true",), 3281, 6905, None, duration_ms=6000),
    27564: _TimedQuestAction(2803, ("true",), 3281, 6906, None, duration_ms=6000),
    27566: _TimedQuestAction(2804, ("true",), 3281, 6907, None, duration_ms=6000),
    27565: _TimedQuestAction(2805, ("true",), 3281, 6908, None, duration_ms=6000),
    27645: _TimedQuestAction(2806, ("true",), 3282, 6909, None, duration_ms=6000),
    27646: _TimedQuestAction(2807, ("true",), 3282, 6910, None, duration_ms=6000),
    27647: _TimedQuestAction(2808, ("true",), 3282, 6911, None, duration_ms=6000),
    27648: _TimedQuestAction(2809, ("true",), 3282, 6912, None, duration_ms=6000),
}


_TIMED_SCHNEK_CAVE_ACTIONS = {
    27824: _TimedQuestAction(2836, ("true",), 3318, 7015, None, duration_ms=6000),
    27826: _TimedQuestAction(2838, ("true",), 3318, 7016, None, duration_ms=6000),
    27829: _TimedQuestAction(2839, ("true",), 3318, 7017, None, duration_ms=6000),
    27828: _TimedQuestAction(2840, ("true",), 3318, 7018, None, duration_ms=6000),
    27834: _TimedQuestAction(2845, ("true",), 3320, 7022, None, duration_ms=6000),
    27835: _TimedQuestAction(2846, ("true",), 3320, 7023, None, duration_ms=6000),
    27836: _TimedQuestAction(2847, ("true",), 3320, 7024, None, duration_ms=6000),
    27838: _TimedQuestAction(2848, ("true",), 3320, 7025, None, duration_ms=6000),
}


_VOID_PILLARS = {
    33180: (
        1466,
        1810,
        1861,
        _TimedQuestAction(3325, ("false",), 4962, 10215, 10213, 3326, 1),
    ),
    33181: (
        1467,
        1809,
        1860,
        _TimedQuestAction(3323, ("false",), 4962, 10216, 10213, 3324, 1),
    ),
}


def void_pillar_action(map_id, object_id, descriptor_id):
    if map_id == 1309:
        pillar = _VOID_PILLARS.get(object_id)
        if pillar is not None and descriptor_id == pillar[0]:
            return pillar[1:]
    return None


def _timed_quest_action(map_id, object_id):
    if map_id == 943:
        from wakfu_server import kelba_mercenary_occupations

        return kelba_mercenary_occupations.occupation(map_id, object_id)
    if map_id == 1118:
        return _TIMED_WILD_BEACH_ACTIONS.get(object_id)
    if map_id == 1119:
        return _TIMED_SCHNEK_CAVE_ACTIONS.get(object_id)
    if map_id == 1309 and object_id in _VOID_PILLARS:
        return _VOID_PILLARS[object_id][3]
    if map_id == 1252:
        return _TIMED_PANDALUCIA_ACTIONS.get(object_id)
    if map_id == 1257:
        return _TIMED_CANYON_ACTIONS.get(object_id)
    if map_id == 1297:
        return _TIMED_PINGWIN_STELES.get(object_id)
    return None


@dataclass(frozen=True)
class _TimedFixedReward:
    duration_ms: int
    effect_reference: int
    item_reference: int
    quest_id: int
    objective_id: int
    requires_objectives: tuple[int, ...] = ()
    payment: tuple[int, int, bool] = (0, 0, False)
    script_reference: int | None = None
    parent_quest: int | None = None


_TIMED_STAGE_REWARDS = {
    (1154, 31365): _TimedFixedReward(
        1000, 3167, 26368, 4295, 8945, (8944,), script_reference=3166, parent_quest=4285
    ),
    (1154, 31688): _TimedFixedReward(
        1000, 3173, 26369, 4295, 8945, (8944, 9427), parent_quest=4285
    ),
    (1250, 31479): _TimedFixedReward(
        1000, 3171, 26583, 4509, 9255, (11681,), parent_quest=4285
    ),
    (1122, 28107): _TimedFixedReward(1000, 2948, 22130, 3614, 7552),
    (1122, 28108): _TimedFixedReward(1000, 2949, 22130, 3614, 7553),
    (1122, 28109): _TimedFixedReward(1000, 2950, 22130, 3614, 7554),
    (1122, 28110): _TimedFixedReward(1000, 2951, 22130, 3614, 7555),
    (1122, 28112): _TimedFixedReward(
        10000,
        2953,
        22129,
        3618,
        7433,
        requires_objectives=(7429, 7430, 7431, 7432),
        payment=(22131, 4, True),
    ),
    (1123, 28120): _TimedFixedReward(3000, 2958, 22132, 3619, 7437),
    (1123, 28121): _TimedFixedReward(3000, 2959, 22132, 3619, 7438),
}


_SADIDA_SKELETON = _TimedQuestAction(3230, (), 4722, 9819, 9818)


def _sadida_skeleton(map_id, object_id):
    return (map_id, object_id) == (826, 32292)


def silent_native_script(map_id, object_id, effect_reference, parameters):
    """These exact script references settle without a client Lua effect."""
    return (
        (map_id, object_id, effect_reference, parameters)
        == (926, 25007, 2580, ["false"])
        or (map_id, object_id, effect_reference, parameters) == (507, 18141, 284, [])
        or (
            _sadida_skeleton(map_id, object_id)
            and (effect_reference, parameters) == (3230, [])
        )
        or pandalucia_ghost_capture.is_callback(
            map_id, object_id, effect_reference, parameters
        )
    )


def timed_fixed_source(map_id, object_id, duration, effects, *, payment=(0, 0, False)):
    """Admit exact native occupations, including their deterministic payment."""
    sample = amakna_weeding_sources.source(map_id, object_id)
    if sample is not None:
        return sample.matches_timing(duration, effects, payment)
    if _sadida_skeleton(map_id, object_id):
        return (
            duration == 3000 and payment == (0, 0, True) and effects == [(3230, 1, [])]
        )
    if pandalucia_library.is_source(map_id, object_id):
        return (
            duration == pandalucia_library.DURATION_MS
            and payment == (0, 0, False)
            and effects == pandalucia_library.EFFECTS
        )
    if pandalucia_plantala_trap.is_source(map_id, object_id):
        return pandalucia_plantala_trap.matches_timing(duration, effects, payment)
    action = _timed_quest_action(map_id, object_id)
    if action is not None:
        return (
            duration == action.duration_ms
            and payment == (0, 0, False)
            and effects == action.effects
        )
    stage = _TIMED_STAGE_REWARDS.get((map_id, object_id))
    if stage is not None:
        expected = [(stage.effect_reference, 12, [str(stage.item_reference), "1"])]
        if stage.script_reference is not None:
            expected.insert(0, (stage.script_reference, 1, []))
        return (
            duration == stage.duration_ms
            and effects == expected
            and payment == stage.payment
        )
    if payment[:2] != (0, 0):
        return False
    if map_id == 924:
        beacon = _TIMED_PRESENT_BEACONS.get(object_id)
        return (
            beacon is not None and duration == 1000 and effects == [(beacon[0], 1, [])]
        )
    pair = _TIMED_MEMORIALS.get(object_id)
    return (
        map_id == 507
        and duration == 2000
        and pair is not None
        and effects == [(pair[0], 12, ["21602", "1"])]
    )


def _timed(rule):
    duration = rule.get("group_cog", 0)
    sample = amakna_weeding_sources.source(rule["map_id"], rule["object_id"])
    if sample is not None:
        sample.validate(rule)
        return duration
    if _sadida_skeleton(rule["map_id"], rule["object_id"]) and (
        duration != 3000
        or rule["descriptor_id"] != 1428
        or rule["wire_action"] != 0
        or rule["action_criterion"]
        or [effect["criterion"] for effect in rule["effects"]]
        != [_SADIDA_SKELETON.criterion]
    ):
        raise ValueError(
            "Sadida skeleton occupation differs from its native quest stage"
        )
    action = _timed_quest_action(rule["map_id"], rule["object_id"])
    if pandalucia_plantala_trap.is_source(rule["map_id"], rule["object_id"]):
        pandalucia_plantala_trap.validate_rule(rule)
    elif action is not None:
        if (
            duration != action.duration_ms
            or rule["wire_action"] != action.wire_action
            or rule["action_criterion"]
            or any(
                effect["criterion"] != action.criterion for effect in rule["effects"]
            )
        ):
            raise ValueError("Timed interaction differs from its native quest stage")
    if duration and not timed_fixed_source(
        rule["map_id"],
        rule["object_id"],
        duration,
        [
            (effect["effect_reference"], effect["effect_type"], effect["parameters"])
            for effect in rule["effects"]
        ],
        payment=(rule["group_cod"], rule["group_coe"], rule.get("group_cof", False)),
    ):
        raise ValueError("Unsupported native timed reward source")
    return duration


def _operation_identity(rule, character, account_id, generation, body):
    return dict(
        schema=OPERATION_SCHEMA,
        owner=character["id"],
        account=account_id,
        generation=str(generation),
        body_hex=body.hex(),
        rule_digest=_digest(rule),
        position=[character[key] for key in ("map_id", "instance_id", "x", "y", "z")],
    )


def _completed_room_member(db, character, generation, route):
    """Require the current lease and participation in this entry route's final win."""
    instance = character["instance_id"]
    if type(instance) is not int or instance <= 0:
        return False
    # The generic target already locks the selected lease, account and owner.
    # Match owned dialogue's non-blocking instance/member lock order.
    return (
        db.execute(
            "SELECT 1 FROM dungeon_instances i "
            "JOIN dungeon_instance_members m USING (instance_id,party_id) "
            "JOIN dungeon_room_runs r USING (instance_id,party_id) "
            "JOIN dungeon_room_encounters e ON e.instance_id=i.instance_id "
            "AND e.room_order=r.current_room AND e.result_revision=r.revision "
            "JOIN combat_fights f ON f.id=e.fight_id "
            "JOIN combat_fight_participants p ON p.fight_id=e.fight_id "
            "AND p.character_id=m.character_id AND p.team=e.player_team "
            "WHERE i.instance_id=%s AND m.character_id=%s AND p.account_id=%s "
            "AND m.session_generation=%s AND i.status='active' AND m.status='active' "
            "AND i.context_route_key=%s "
            "AND (i.definition_id,i.template_id,i.start_map_id)=(%s,%s,%s) "
            "AND (i.entry_map_id,i.entry_object_id,i.entry_destination_id)=(%s,%s,%s) "
            "AND r.status='completed' AND r.current_room=jsonb_array_length(r.rooms) "
            "AND e.encounter_scope='main' AND e.status='victory' AND f.status='finished' "
            'AND e.result @> \'{"victory":true,"completed":true}\'::jsonb '
            "FOR SHARE OF i,m NOWAIT",
            (instance, character["id"], character["account_id"], generation, *route),
        ).fetchone()
        is not None
    )


def _completed_canyon_member(db, character, generation):
    return _completed_room_member(
        db,
        character,
        generation,
        ("native_dungeon_156", 156, 159, 1257, 1252, 31867, 4035),
    )


def _timed_stage_ready(db, character, object_id, generation):
    from wakfu_server.achievements import storage

    state = storage.load_locked(db, character["id"])
    if _sadida_skeleton(character["map_id"], object_id):
        if (
            character["instance_id"] != 0
            or _SADIDA_SKELETON.quest_id not in state["running"]
            or _SADIDA_SKELETON.prerequisite not in state["objectives"]
            or _SADIDA_SKELETON.objective_id in state["objectives"]
        ):
            raise ValueError(
                "Skeleton inspection requires your own unfinished Sadida objective"
            )
        return
    sample = amakna_weeding_sources.source(character["map_id"], object_id)
    if sample is not None:
        sample.require_ready(character, state)
        return
    if pandalucia_library.is_source(character["map_id"], object_id):
        if not pandalucia_library.ready(
            state
        ) or not pandalucia_library.active_tower_member(db, character, generation):
            raise ValueError(
                "Library search requires your own unfinished tower objective"
            )
        return
    action = _timed_quest_action(character["map_id"], object_id)
    if action is not None:
        valid_scene = (
            _completed_canyon_member(db, character, generation)
            if character["map_id"] == 1257
            else character["instance_id"] == 0
        )
        if (
            not valid_scene
            or action.quest_id not in state["running"]
            or (
                action.prerequisite is not None
                and action.prerequisite not in state["objectives"]
            )
            or action.objective_id in state["objectives"]
        ):
            raise ValueError(
                "This interaction requires your own unfinished quest stage"
            )
        return
    stage = _TIMED_STAGE_REWARDS.get((character["map_id"], object_id))
    if stage is not None:
        objectives = set(state["objectives"])
        valid_scene = (
            _completed_room_member(
                db,
                character,
                generation,
                ("native_dungeon_144", 144, 147, 1250, 1208, 31685, 4021),
            )
            if (character["map_id"], object_id) == (1250, 31479)
            else character["instance_id"] == 0
        )
        if (
            not valid_scene
            or stage.parent_quest is not None
            and stage.parent_quest not in state["running"]
            or stage.quest_id not in state["running"]
            or not set(stage.requires_objectives) <= objectives
            or stage.objective_id in objectives
        ):
            raise ValueError("This occupation requires your own unfinished quest stage")
        reference, quantity, _consumes = stage.payment
        if reference:
            from wakfu_server.combat_inventory_date_conditions import (
                complete_owned_item_quantity,
            )

            if complete_owned_item_quantity(character, (reference,)) < quantity:
                raise ValueError("This operation requires its complete native payment")
        return
    if character["map_id"] == 924:
        objective = _TIMED_PRESENT_BEACONS[object_id][1]
        if (
            character["instance_id"] != 0
            or 2427 not in state["running"]
            or objective in state["objectives"]
        ):
            raise ValueError("The beacon requires your own unfinished quest")
        return
    objective = _TIMED_MEMORIALS[object_id][1]
    if (
        character["instance_id"] != 0
        or 3095 not in state["running"]
        or 6932 not in state["objectives"]
        or objective in state["objectives"]
    ):
        raise ValueError(
            "The memorial requires your own unfinished quest after village arrival"
        )


def begin_operation(store, account_id, generation, character, body, *, loaded, blocked):
    """Pin the authenticated source, pose, and original occupation deadline."""
    from wakfu_server.achievements import storage

    if not loaded or blocked:
        raise ValueError("Timed native reward requires a loaded idle session")
    with store.connection() as db:
        actual, rule, object_id = _target(
            store, db, account_id, generation, character, body
        )
        duration = _timed(rule)
        if not duration:
            raise ValueError("Native reward has no timed occupation")
        _timed_stage_ready(db, actual, object_id, generation)
        ticket = _operation_identity(rule, actual, account_id, generation, body)
        ticket.update(
            token=uuid.uuid4().hex,
            due_ms=int(store.now().timestamp() * 1000) + duration,
        )
        if not storage.record_event(
            db, actual["id"], "native-generic-reward-start:" + ticket["token"], ticket
        ):
            raise ValueError("Timed native reward reservation collided")
        return ticket


def _settle_operation(db, store, character, account_id, generation, body, rule, ticket):
    from wakfu_server.achievements import storage

    expected = _operation_identity(rule, character, account_id, generation, body)
    if (
        not isinstance(ticket, dict)
        or any(ticket.get(key) != value for key, value in expected.items())
        or type(ticket.get("token")) is not str
        or len(ticket["token"]) != 32
        or type(ticket.get("due_ms")) is not int
        or int(store.now().timestamp() * 1000) < ticket["due_ms"]
    ):
        raise ValueError("Native reward requires its own completed original occupation")
    saved = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
        (character["id"], "native-generic-reward-start:" + ticket["token"]),
    ).fetchone()
    if saved is None or saved["payload"] != ticket:
        raise ValueError("Native reward occupation receipt changed")
    _timed_stage_ready(db, character, rule["object_id"], generation)
    if not storage.record_event(
        db, character["id"], "native-generic-reward-finish:" + ticket["token"], expected
    ):
        raise ValueError("Native reward occupation was already completed")


def _reward_approach(actual, rule):
    """Keep published stances and recover a missing native stair approach."""
    position = tuple(actual[k] for k in "xyz")
    if list(position) in rule["approaches"]:
        return True
    # The reconstructed list can omit the only side selected by the client
    # when that tile is on a stair (e.g. the Despair crypt). Never substitute
    # another floor in a listed column or expand a private or multi-side rule.
    if (
        actual.get("instance_id", 0)
        or rule["approach_policy"] != "wakemu.reconstructed-cardinal-native-walkable.v1"
        or abs(actual["x"] - rule["x"]) + abs(actual["y"] - rule["y"]) != 1
        or actual["z"] == rule["z"]
        or any(tuple(cell[:2]) == position[:2] for cell in rule["approaches"])
    ):
        return False
    payload = bytes.fromhex(rule["payload_hex"])
    if len(payload) < 33:
        return False
    direction, mask = struct.unpack_from(">BH", payload, 30)
    if direction not in (1, 3, 5, 7) or mask not in (1, 2, 4, 8):
        return False
    from wakfu_server.combat_geometry import published_geometry
    from wakfu_server.combat_sn_path import NativeSnColumns
    from wakfu_server.native_interaction_approaches import native_interaction_approaches

    geometry = published_geometry(rule["map_id"])
    target = tuple(rule[k] for k in "xyz")
    if position not in geometry.incoming.get(
        target, ()
    ) or position not in geometry.outgoing.get(target, ()):
        return False
    return native_interaction_approaches(
        geometry,
        target,
        direction=direction,
        approach_mask=mask,
        physical_columns=NativeSnColumns.from_published(rule["map_id"]),
        center_allowed=False,
    ) == (position,)


def _target(store, db, account_id, generation, character, body):
    from wakfu_server.paid_containers import _leased_owner
    from wakfu_server.simple_item_actions import _idle

    if type(body) is not bytes or len(body) != 12:
        raise ValueError("Generic reward requires its authenticated loaded action")
    object_id, action, parameter = struct.unpack(">qHH", body)
    if parameter != 0:
        raise ValueError("Unsupported native generic action parameter")
    _leased_owner(store, db, account_id, generation, character)
    rule = _rule(db, character["map_id"], object_id)
    if rule is None or (
        action != rule["wire_action"]
        and not (
            action == 1
            and weighted_snowdrift(
                character["map_id"], object_id, rule["descriptor_id"]
            )
        )
        and not (
            action < len(pandalucia_library.LANES)
            and pandalucia_library.is_source(
                character["map_id"], object_id, rule["descriptor_id"]
            )
        )
    ):
        raise ValueError("Unknown native generic reward action")
    actual = store.character(account_id, character["id"], db)
    from wakfu_server import native_generic_reward_stages

    stage = native_generic_reward_stages.quest_for(actual["map_id"], object_id)
    if stage is not None and not native_generic_reward_stages.active(db, actual, stage):
        raise ValueError("This object is unavailable during your current quest")
    if (
        any(
            actual.get(k, 0) != character.get(k, 0)
            for k in ("map_id", "instance_id", "x", "y", "z")
        )
        or not _reward_approach(actual, rule)
        or (
            actual.get("instance_id", 0) != 0
            and hot_machine(actual["map_id"], object_id)
        )
    ):
        raise ValueError("Generic reward requires its owned current approach")
    _idle(db, actual["id"], store.now())
    if db.execute(
        "SELECT 1 FROM environment_interaction_tickets WHERE character_id=%s AND state='active'",
        (actual["id"],),
    ).fetchone():
        raise ValueError("Another native occupation is active")
    _source(rule)
    return actual, rule, object_id


def claim(
    store,
    account_id,
    generation,
    character,
    body,
    *,
    loaded=False,
    blocked=False,
    operation_ticket=None,
):
    from wakfu_server.dungeon_criteria import evaluate
    from wakfu_server.achievements import chest_scripts, rewards, storage

    if not loaded or blocked:
        raise ValueError("Generic reward requires its authenticated loaded action")
    with store.connection() as db:
        actual, rule, object_id = _target(
            store, db, account_id, generation, character, body
        )
        if _timed(rule):
            _settle_operation(
                db, store, actual, account_id, generation, body, rule, operation_ticket
            )
        elif amakna_weeding_sources.source(actual["map_id"], object_id) is not None:
            _timed_stage_ready(db, actual, object_id, generation)
        before = actual
        now_ms = int(store.now().timestamp() * 1000)
        queries = None

        def allowed(expression):
            nonlocal queries
            if queries is None and "IsAchievement" in expression:
                from wakfu_server.achievements import storage
                from wakfu_server.dungeon_achievement_authority import (
                    queries_from_state,
                )

                queries = queries_from_state(
                    storage.load_locked(db, actual["id"]), now_ms=now_ms
                )
            return evaluate(
                store,
                expression,
                character=_reward_inventory_view(actual, rule),
                now_ms=now_ms,
                queries=queries,
            )

        if not allowed(rule["action_criterion"]):
            raise ValueError("Native generic action criterion failed")
        if despair_book_lane(actual["map_id"], object_id, rule["descriptor_id"]) and (
            actual.get("instance_id", 0) != 0
            or not allowed(
                "IsAchievementRunning(4952) and not IsAchievementObjectiveComplete(10198)"
            )
        ):
            raise ValueError("Despair book requires its running unfinished objective")
        server_scripts = external_quest_scripts(
            db, rule, map_id=actual["map_id"], object_id=object_id
        )
        library = pandalucia_library.is_source(
            actual["map_id"], object_id, rule["descriptor_id"]
        )
        lane = struct.unpack(">qHH", body)[1] if library else None
        visual_effects = [rule["effects"][lane]] if library else rule["effects"]
        if pandalucia_plantala_trap.is_source(actual["map_id"], object_id):
            visual_effects = pandalucia_plantala_trap.placement_visual(rule)
        visual = chest_scripts.packets(
            dict(
                rule,
                scripts=[
                    dict(effect, effect_criterion=effect["criterion"])
                    for effect in visual_effects
                    if effect["effect_type"] == 1
                    and effect["effect_reference"] not in server_scripts
                    and not silent_native_script(
                        actual["map_id"],
                        object_id,
                        effect["effect_reference"],
                        effect["parameters"],
                    )
                ],
            ),
            actual["id"],
            evaluate=allowed,
        )
        token, packets, grants, consumed = uuid.uuid4(), [], [], []
        from wakfu_server.maps import frigost_nileza_vault

        nileza_chest = frigost_nileza_vault.is_chest(rule)
        nileza_chest_complete = nileza_chest and allowed("IsAchievementComplete(1190)")
        if nileza_chest and not nileza_chest_complete:
            actual, key_packets = frigost_nileza_vault.consume_chest_keys(
                db, store, actual
            )
            packets.extend(key_packets)
        paid = False
        digest = _digest(rule)
        from wakfu_server import dungeon_optional_votes

        ballot_scope = dungeon_optional_votes.reward_scope(
            db, actual, rule, generation=generation
        )
        capture = pandalucia_ghost_capture.is_source(actual["map_id"], object_id)
        capture_products = (
            pandalucia_ghost_capture.products(
                db, actual, rule, operation_ticket, generation=generation
            )
            if capture
            else None
        )
        for effect in rule["effects"]:
            if (
                effect["effect_type"] == 1
                and not capture
                or not allowed(effect["criterion"])
            ):
                continue
            if (
                weighted_snowdrift(actual["map_id"], object_id, rule["descriptor_id"])
                and secrets.randbelow(100) >= 50
            ):
                continue
            previous = None
            if ballot_scope is not None:
                previous = (
                    {"rule_digest": digest} if ballot_scope["granted_units"] else None
                )
            elif rule["lifecycle_mode"] == "ONCE_PER_CHARACTER_RECONSTRUCTED":
                previous = db.execute(
                    "SELECT rule_digest FROM native_generic_reward_claims "
                    "WHERE character_id=%s AND policy_id=%s AND object_id=%s AND effect_reference=%s",
                    (
                        actual["id"],
                        rule["policy_id"],
                        object_id,
                        effect["effect_reference"],
                    ),
                ).fetchone()
            if previous is not None:
                if previous["rule_digest"] != digest:
                    raise ValueError("Generic reward rule changed after its once claim")
                continue
            if not paid:
                actual, payment_packets, consumed = _payment(db, store, actual, rule)
                packets.extend(payment_packets)
                paid = True
            products = (
                capture_products if capture else _products(db, effect, allowed=allowed)
            )
            for reference, quantity in sorted(products.items()):
                packets.extend(rewards._item(db, store, actual, reference, quantity))
                grants.append(
                    dict(
                        effect_reference=effect["effect_reference"],
                        reference=reference,
                        quantity=quantity,
                    )
                )
                actual = store.character(account_id, actual["id"], db)
            if ballot_scope is not None:
                dungeon_optional_votes.claim_scope(db, ballot_scope, token, products)
            elif rule["lifecycle_mode"] == "ONCE_PER_CHARACTER_RECONSTRUCTED":
                db.execute(
                    "INSERT INTO native_generic_reward_claims "
                    "(character_id,policy_id,object_id,effect_reference,rule_digest,attempt_uuid) VALUES(%s,%s,%s,%s,%s,%s)",
                    (
                        actual["id"],
                        rule["policy_id"],
                        object_id,
                        effect["effect_reference"],
                        digest,
                        token,
                    ),
                )
        db.execute(
            "INSERT INTO native_generic_reward_attempts "
            "(token,account_id,character_id,generation,map_id,instance_id,object_id,policy_id,rule_digest,granted,consumed) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                token,
                account_id,
                actual["id"],
                generation,
                before["map_id"],
                before.get("instance_id", 0),
                object_id,
                rule["policy_id"],
                digest,
                Jsonb(grants),
                Jsonb(consumed),
            ),
        )
        if grants:
            from wakfu_server.achievements import mission_toolkit

            # The event reference is the exact physical source, rather than an
            # item ID that could also be produced by another unrelated object.
            # The attempt row above freezes the actual native products and is
            # committed atomically with their inventory/objective settlement.
            packets.extend(
                mission_toolkit.settle(
                    db,
                    store,
                    actual,
                    f"generic-item-acquired:{token}",
                    "generic_item_acquired",
                    object_id,
                    quantity=sum(grant["quantity"] for grant in grants),
                )
            )
        if capture:
            pandalucia_ghost_capture.confirm_credit(db, actual)
        completed_visual = (
            before["map_id"] == 924
            and object_id in _TIMED_PRESENT_BEACONS
            or _timed_quest_action(before["map_id"], object_id) is not None
            or library
            and lane == pandalucia_library.CORRECT_LANE
            or before["map_id"] == amakna_weeding_sources.MAP_ID
            and object_id == amakna_weeding_sources.GROUND_INSPECTION
            or frigost_rum.is_journal(rule)
            or nileza_chest
            and not nileza_chest_complete
        )
        completed_skeleton = (
            _sadida_skeleton(before["map_id"], object_id)
            and operation_ticket is not None
            and allowed(_SADIDA_SKELETON.criterion)
        )
        if (completed_visual and visual) or completed_skeleton:
            from wakfu_server.achievements import mission_toolkit

            packets.extend(
                mission_toolkit.settle(
                    db,
                    store,
                    actual,
                    f"generic-action-completed:{token}",
                    "generic_action_completed",
                    object_id,
                )
            )
            if nileza_chest and not nileza_chest_complete:
                # Script 534 reports a locked chest unconditionally. Its
                # pre-payment criterion still gates the action above.
                visual = [
                    (opcode, body)
                    for opcode, body in visual
                    if opcode != 13270 or struct.unpack_from(">i", body, 8)[0] != 534
                ]
        key = None
        if packets:
            key = f"generic-reward:{token}"
            storage.enqueue_notifications(
                db,
                actual["id"],
                key,
                [
                    dict(opcode=opcode, payload_hex=payload.hex())
                    for opcode, payload in packets
                ],
            )
        return dict(
            character=actual,
            packets=packets,
            visual_packets=visual,
            notification_key=key,
            attempt=token,
            replay=not grants,
            granted=grants,
        )
