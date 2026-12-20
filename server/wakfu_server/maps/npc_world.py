"""Server-configured conversational NPCs using native exploration appearance.

Positions and initial roots carry explicit SQL provenance. Captured identities
require an exact native contract and explicit local publication authorization.
Conversational actors are never registered as attackable monster groups.
"""

import struct

from .npc_dialogue import DialogueSession, catalog, interactions_enabled
from .npc_capture_contracts import authorized_identity
from .npc_interaction_anchors import physical_placement
from . import npc_objective_facts, npc_protectors, npc_observed_dialogue


def _qualified_quest(row):
    from wakfu_server.quest_npc import qualified_placement

    return qualified_placement(row, published=row.get("_quest_publication"))


def _qualified_owned_dialogue(row):
    if row.get("template_id") is None:
        return False
    from wakfu_server.owned_story_npcs import dialogue_placement

    return dialogue_placement(row)


def _qualified_neo_jonk(row):
    if row.get("provenance") != "local_neo_jonk_meeting_v1":
        return False
    from wakfu_server import neo_raid_dialogue

    return neo_raid_dialogue.placement(row)


INTERACTION_REQUEST = 13222
MIN_ID = -4503599627370495
MAX_ID = -2251799813685248

# These speaker models have only 1_AnimStatique in npcs.jar. Facing 3
# mirrors that pose. Other facings can leave a registered actor invisible.
_SINGLE_IDLE_VISUALS = frozenset(
    {
        1300045,
        1300059,
        1300079,
        1300104,
        1110805412,
        1115205622,
    }
)


def decode_interaction(body):
    if len(body) != 16:
        raise ValueError("NPC interaction must contain actor and action IDs")
    return struct.unpack(">qq", body)


def validate_placements(rows, native=None):
    native = catalog() if native is None else native
    speakers = {row["ref"]: row for row in native["speakers"]}
    nodes = {row["id"]: row for row in native["nodes"]}
    identities, positions = set(), set()
    for row in rows:
        identity = row["actor_id"]
        physical = physical_placement(row)
        position = tuple(
            physical[key] for key in ("map_id", "instance_id", "x", "y", "z")
        )
        if (
            type(identity) is not int
            or not (
                (MIN_ID <= identity <= MAX_ID and row.get("native_capture_id") is None)
                or authorized_identity(row)
            )
            or identity in identities
            or position in positions
        ):
            raise ValueError(
                "Invalid or duplicate conversational NPC identity/position"
            )
        if (
            any(type(value) is not int for value in position)
            or position[0] <= 0
            or position[1] < 0
            or not -(2**15) <= position[4] < 2**15
        ):
            raise ValueError("Invalid conversational NPC location")
        if not 0 <= row["direction"] <= 7 or not 1 <= row["interaction_range"] <= 12:
            raise ValueError("Invalid conversational NPC interaction policy")
        speaker = speakers.get(row["reference_id"])
        direct = False
        if row.get("controller_reference") is not None:
            from wakfu_server.owned_story_npcs import direct_action_placement

            direct = (
                direct_action_placement(row)
                and speaker is not None
                and all(
                    action["type"] == row.get("action_type", 4)
                    and action["type"] in (1, 4)
                    and action["criteria"] == row["action_criterion"]
                    for action in speaker["actions"]
                    if action["id"] in row["action_ids"]
                )
            )
        if row.get("_physical_offer") is not None:
            from wakfu_server import owned_physical_offers

            direct = (
                owned_physical_offers.placement(row)
                and speaker is not None
                and any(
                    action["id"] == row["action_ids"][0]
                    and action["type"] == 4
                    and action["criteria"] == ""
                    for action in speaker["actions"]
                )
            )
        if row.get("provenance") == "local_kwismas_father_meeting":
            from wakfu_server import kwismas_opening

            direct = (
                kwismas_opening.father_placement(row)
                and speaker is not None
                and speaker["actions"]
                == [{"id": kwismas_opening.FATHER_ACTION, "type": 4, "criteria": ""}]
            )
        if row.get("provenance") == "local_spring_temple_side_encounter_1657":
            from wakfu_server.achievements import spring_temple

            direct = spring_temple.qualified_placement(row)
        node = nodes.get(row.get("dialogue_root"))
        if (
            speaker is None
            or node is None
            and not direct
            or (
                node is not None
                and node.get("criteria")
                and not (
                    authorized_identity(row)
                    and npc_objective_facts.supported(node["criteria"])
                    or _qualified_quest(row)
                    or _qualified_owned_dialogue(row)
                    or _qualified_neo_jonk(row)
                )
            )
        ):
            raise ValueError("Unavailable native conversational NPC/root")
        # Explicit native portrait proves speaker compatibility when supplied.
        if node is not None and node.get("native_cmT") not in (
            "",
            f"npc{row['reference_id']}",
        ):
            raise ValueError("Native dialogue portrait differs from NPC reference")
        allowed = {action["id"] for action in speaker["actions"]}
        if (
            not row["action_ids"]
            or len(set(row["action_ids"])) != len(row["action_ids"])
            or not set(row["action_ids"]) <= allowed
        ):
            raise ValueError("NPC action is not a native dialogue action")
        npc_protectors.speaker(row)
        identities.add(identity)
        positions.add(position)
    return tuple(rows)


def load_scene(
    db, map_id, instance_id, *, character=None, store=None, continuing_actor=None
):
    project_templates = instance_id > 0 and character is not None and store is not None
    rows = db.execute(
        "SELECT npc.*,row_to_json(contract) AS native_capture_contract, "
        "row_to_json(protector) AS native_protector_contract "
        "FROM world_dialogue_npcs npc LEFT JOIN native_captured_npc_contracts contract "
        "ON contract.actor_id=npc.native_capture_id "
        "LEFT JOIN native_captured_npc_protectors protector ON protector.actor_id=npc.native_capture_id "
        "WHERE npc.enabled AND npc.map_id=%s "
        "AND (npc.instance_id=%s OR (%s AND npc.instance_id=0)) ORDER BY npc.actor_id",
        (map_id, instance_id, project_templates),
    ).fetchall()
    from wakfu_server import quest_dungeon_scope, quest_npc

    def is_quest_actor(row):
        return row.get("provenance", "").startswith(quest_npc.PREFIX)

    published = (
        quest_npc.scene_publication(db) if any(map(is_quest_actor, rows)) else None
    )
    if published is not None:
        rows = [
            (dict(row, _quest_publication=published) if is_quest_actor(row) else row)
            for row in rows
        ]
        rows = [
            row
            for row in quest_dungeon_scope.placements(
                rows, published, db, store, character, instance_id
            )
            if (offer := quest_npc.personal_offer(row)) is None
            or row["actor_id"] == continuing_actor
            or quest_npc.personal_offer_visible(db, store, character, offer)
        ]
    else:
        rows = [
            row
            for row in rows
            if row["instance_id"] == instance_id and not is_quest_actor(row)
        ]
    if (map_id, instance_id) == (527, 0):
        from wakfu_server import (
            bestial_dialogue,
            halouine_dialogue,
            seasonal_stuffing,
            spring_dialogue,
        )
        from wakfu_server.achievements import local_etnop_daily, madrague_dialogue

        etnop = local_etnop_daily.for_owner(db, store, character)
        if etnop is not None:
            rows = [*rows, etnop]
        rows = [*rows, *halouine_dialogue.for_owner(db, store, character)]
        spring = spring_dialogue.for_owner(db, store, character)
        if spring is not None:
            rows = [*rows, spring]
        gnat = madrague_dialogue.for_owner(db, store, character)
        if gnat is not None:
            rows = [*rows, gnat]
        rows = [*rows, *bestial_dialogue.for_owner(db, store, character)]
        chef = seasonal_stuffing.for_owner(db, store, character)
        if chef is not None:
            rows = [*rows, chef]
    if (map_id, instance_id) == (472, 0):
        from wakfu_server import kwismas_opening

        father = kwismas_opening.father_for_owner(db, store, character)
        if father is not None:
            rows = [*rows, father]
    if (map_id, instance_id) == (1464, 0):
        from wakfu_server import neo_raid_dialogue

        jonk = neo_raid_dialogue.for_owner(db, character)
        if jonk is not None:
            rows = [*rows, jonk]
    if map_id == 747 and instance_id > 0:
        from wakfu_server.achievements import spring_temple

        temple_actor = spring_temple.for_owner(db, store, character)
        if temple_actor is not None:
            rows = [*rows, temple_actor]
    return validate_placements(rows)


def nearby(character, row):
    """Check the actor's configured range and its reachable interaction floor."""
    from .npc_interaction_anchors import interaction_anchor

    row = physical_placement(row)
    anchor = interaction_anchor(row)
    return (
        (character["map_id"], character["instance_id"])
        == (row["map_id"], row["instance_id"])
        and (
            abs(character["z"] - row["z"]) <= 1
            or anchor is not None
            and abs(character["z"] - anchor["z"]) <= 1
            and abs(character["x"] - anchor["x"]) + abs(character["y"] - anchor["y"])
            <= row["interaction_range"]
        )
        and abs(character["x"] - row["x"]) + abs(character["y"] - row["y"])
        <= row["interaction_range"]
    )


def spawn(row, native=None, language="es", *, enabled_actions=()):
    """Native eHj format11 carried by ctE12608, no player appearance patches.

    Uses the same verified exploration sections as combat_monster_world.world_actor;
    no combat stats or owned_instance are needed for a noncombat NPC.
    """
    native = catalog() if native is None else native
    validate_placements((row,), native)
    speaker = next(
        value for value in native["speakers"] if value["ref"] == row["reference_id"]
    )
    name = native["translations"][language][f"content.7.{row['reference_id']}"]
    from wakfu_server import quest_npc

    offer = quest_npc.personal_offer(row)
    # "Talk" describes the interaction. The native dialogue portrait also
    # reads this actor's name, so keep the localized speaker for that offer.
    if offer is not None and offer["label"] not in (None, "Talk"):
        name = offer["label"]
    if row.get("_physical_offer") is not None:
        # Only the source-attested entrance publisher may replace a model's
        # native name with the explicit physical-visit action label.
        from wakfu_server import owned_physical_offers

        if not owned_physical_offers.placement(row):
            raise ValueError("Physical entrance presentation is no longer qualified")
        name = row["_physical_offer_label"]
    name = name.encode("utf-8")
    if not name or len(name) > 65535:
        raise ValueError("Invalid native NPC name")
    level = max(1, speaker["min_level"])
    out = (
        b"\x0b"
        + struct.pack(">qBqH", row["actor_id"], 1, -1, len(name))
        + name
        + struct.pack(">h", row["reference_id"])
    )
    physical = physical_placement(row)
    direction = physical["direction"]
    if direction not in (1, 3) and speaker.get("visual_id") in _SINGLE_IDLE_VISUALS:
        direction = 1
    # Private Hadibal and Kabrok speakers only have 1_AnimStatique.
    # Kabrok's 5_AnimStatique-Nu belongs to the separate cinematic actor.
    # Keep the signed direction for action and quest validation.
    if row.get("template_id") is not None and speaker.get("visual_id") in (
        1030008,
        173603580,
    ):
        direction = 1
    # These models only have 1_AnimStatique. Even facings resolve to a
    # missing idle in both the cinematic and the subsequent conversations.
    if direction % 2 == 0:
        if speaker.get("visual_id") == 1300051:
            direction = 3
        elif speaker.get("visual_id") in (163503105, 163503106):
            direction = 1
    out += struct.pack(
        ">iihqBB",
        physical["x"],
        physical["y"],
        physical["z"],
        physical["map_id"],
        direction,
        0,
    )
    out += b"\x01" + struct.pack(">hH", level, 0)
    out += b"\x00" + struct.pack(">iBBBBbB", -1, 0, 0, 0, 0, -1, 0)
    out += b"\x00"  # no world property overrides
    out += struct.pack(">qHhh", -row["actor_id"], 1, row["reference_id"], level)
    if any(action not in row["action_ids"] for action in enabled_actions):
        raise ValueError("NPC action is not available on this placement")
    from wakfu_server import (
        bestial_dialogue,
        halouine_dialogue,
        rii_dialogue_gate,
        seasonal_stuffing,
        spring_dialogue,
    )
    from wakfu_server.achievements import (
        local_almanax_prayer,
        local_etnop_daily,
        madrague_dialogue,
        npc_dialogue_actions,
        spring_temple,
    )
    from wakfu_server import kwismas_opening

    disabled_actions = (
        ()
        if interactions_enabled()
        or _qualified_quest(row)
        or _qualified_neo_jonk(row)
        or rii_dialogue_gate.qualified_placement(row)
        or kwismas_opening.father_placement(row)
        or local_almanax_prayer.qualified_placement(row)
        or local_etnop_daily.qualified_placement(row)
        or madrague_dialogue.qualified_placement(row)
        or bestial_dialogue.placement(row)
        or seasonal_stuffing.qualified_placement(row)
        else tuple(
            action["id"]
            for action in speaker["actions"]
            if action["id"] not in enabled_actions
            and not (
                authorized_identity(row)
                and npc_dialogue_actions.resolve(row, action["id"]) is not None
            )
        )
    )
    if (
        halouine_dialogue.qualified_placement(row)
        or spring_dialogue.qualified_placement(row)
        or spring_temple.qualified_placement(row)
    ):
        disabled_actions = tuple(
            action["id"]
            for action in speaker["actions"]
            if action["id"] not in row["action_ids"]
        )
    out += struct.pack(">hhH", -1, -1, len(disabled_actions)) + b"".join(
        struct.pack(">i", action_id) for action_id in disabled_actions
    )
    out += bytes(2) + bytes(16) + bytes(3)  # movement, controller, scale, hero
    return 12608, b"\x00\x01" + struct.pack(">BqH", 1, row["actor_id"], len(out)) + out


def begin(
    character_provider,
    rows_provider,
    actor_id,
    action_id,
    native=None,
    facts_provider=None,
):
    """Bind a native initial conversation to current authoritative scene state.

    Exact observed display transitions are imported without quest/reward writes.
    Unobserved unconditional initial choices retain the local close behavior.
    This is explicit local behavior, not an inferred official quest transition.
    """
    initial = character_provider()
    owner = (initial["id"], initial["account_id"])
    native = catalog() if native is None else native
    rows = validate_placements(rows_provider(), native)
    row = next((value for value in rows if value["actor_id"] == actor_id), None)
    from wakfu_server.achievements import npc_dialogue_actions

    action_contract = npc_dialogue_actions.resolve(
        row, action_id, facts=facts_provider() if facts_provider is not None else None
    )
    if (
        row is None
        or (action_id not in row["action_ids"] and not action_contract)
        or not nearby(initial, row)
    ):
        raise ValueError("Unavailable nearby NPC dialogue action")
    nodes = {value["id"]: value for value in native["nodes"]}
    root = action_contract["root"] if action_contract else row["dialogue_root"]
    if action_contract and action_contract.get("terminal_root"):
        # Reuse the native reminder text as a closeable terminal conversation.
        # Its original turn-in option no longer applies after completion.
        nodes[root] = dict(nodes[root], choices=[])
    speaker = next(
        value for value in native["speakers"] if value["ref"] == row["reference_id"]
    )
    action = next(value for value in speaker["actions"] if value["id"] == action_id)

    def available(criteria):
        character = character_provider()
        if (character.get("id"), character.get("account_id")) != owner:
            return False
        if not criteria:
            return True
        return (
            facts_provider is not None
            and authorized_identity(row)
            and npc_objective_facts.evaluate(criteria, character, facts_provider())
        )

    if not available(action.get("criteria")):
        raise ValueError("Unavailable native NPC action criteria")
    graph = {
        (root, choice["id"]): None
        for choice in nodes[root]["choices"]
        if not choice.get("criteria")
    }
    if not action_contract:
        graph.update(npc_observed_dialogue.graph(row, nodes))
    else:
        graph.update(action_contract["edges"])
    # Otomai's lore branch is reconstructed from native dialogue text; unlike
    # the preceding nodes, these transitions were not captured from a server.
    if (
        row["reference_id"] == 5459
        and row["map_id"] == 1385
        and root in (5772, 5763)
        and npc_protectors.speaker(row)[1] == 424
        and authorized_identity(row)
    ):
        from .rii_otomai_fresco import lore_graph

        graph.update(lore_graph(nodes))
    allowed_nodes = {root} | {
        target for target in graph.values() if target is not None and target != 0
    }
    session = DialogueSession(
        nodes,
        graph,
        authorize_node=lambda node: available(node.get("criteria")),
        authorize_choice=lambda choice: available(choice.get("criteria")),
    )

    speaker_type, speaker_identity = npc_protectors.speaker(row)

    def authorize(speaker_id, node_id):
        character = character_provider()
        if (character.get("id"), character.get("account_id")) != owner:
            return False
        current = next(
            (value for value in rows_provider() if value["actor_id"] == actor_id), None
        )
        # Entry eligibility can change when an offered choice advances a
        # quest. It controls opening the root, not its already offered
        # continuations. DialogueSession still checks each node and choice
        # against current facts; identity, placement and range remain live.
        entry_allowed = node_id != root or (
            available(action.get("criteria")) and available(nodes[root].get("criteria"))
        )
        return (
            current is not None
            and current == row
            and speaker_id == speaker_identity
            and node_id in allowed_nodes
            and nearby(character, current)
            and entry_allowed
        )

    return session, session.open(
        root, speaker_identity, authorize, speaker_type=speaker_type
    )


def protector_records(db, map_id, instance_id):
    """Publish only protectors from the same validated authoritative NPC scene."""
    return npc_protectors.records(load_scene(db, map_id, instance_id))


def matches_open_request(row, request):
    """Resolve either native speaker kind without equating protector and actor IDs."""
    kind, identity = npc_protectors.speaker(row)
    if (request["speaker_type"], request["speaker_id"]) != (kind, identity):
        return False
    if request["node_id"] == row["dialogue_root"]:
        return True
    # Alternative native greetings are permitted only by this actor's already
    # validated quest publication. The owner predicate still selects the root.
    published = row.get("_quest_publication")
    if published is None:
        return False
    from .quest_npc import qualified_placement

    if not qualified_placement(row, published=published):
        return False
    return any(
        item["row"]["actor_id"] == row["actor_id"]
        and request["node_id"]
        in (
            set(item.get("native_opening_roots", []))
            | set(item.get("running_roots", {}).values())
            | {menu["root"] for menu in item.get("shared_running_menus", [])}
            | {
                case["root"]
                for cases in item.get("running_root_branches", {}).values()
                for case in cases
            }
        )
        for item in published[0]["placements"]
    )
