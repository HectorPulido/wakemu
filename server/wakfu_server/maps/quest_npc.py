"""Source-bound, explicitly reconstructed quest conversations.

Ordinary unqualified NPC dialogue remains disabled. Published native quest
markers may establish reconstructed placements, but never a client-authored
objective/completion endpoint or an inferred edge from numerical ordering.
"""

from copy import deepcopy
import struct
import ast
import hashlib
import json
from pathlib import Path
from functools import lru_cache
import logging

from wakfu_server.achievements import (
    brakmar_factory_daily,
    conversation,
    nation_renunciation,
    nyl_hidden_accolade,
    storage,
    wire,
    native_effective_eligibility,
)
from wakfu_server.achievements.service import _owner
from wakfu_server import dungeon_criteria, npc_dialogue, quest_dungeon_scope
from wakfu_server.dungeon_achievement_authority import (
    queries,
    queries_from_snapshot,
    queries_from_state,
)

PREFIX = "wakemu.qualified-quest-conversation.v1:"
SETTING = "native_quest_conversation_contracts"
_MISHELL_EARNED_ARTIFACT_CHOICES = {
    (-2251799934993220, 834, 3802, 9683): 21598,
    (-2251799934993220, 834, 3825, 9684): 21598,
    (-2251799934994305, 848, 3845, 9723): 21599,
    (-2251799934994305, 848, 3846, 9724): 21599,
}
SOURCE_SHA256 = "ba7fc6a8027f8ead84244354190f8f06ce707819f5c3be9088b417d61333e323"
LOGGER = logging.getLogger(__name__)


class StaleConversationPublication(ValueError):
    """The database and running World have different conversation revisions."""


def scene_publication(db):
    """Keep the native scene and its base interactions available during revision drift."""
    try:
        return publication(db)
    except StaleConversationPublication as error:
        LOGGER.warning("%s", error)
        return None


@lru_cache(maxsize=1)
def _reviewed_source():
    raw = (
        Path(__file__)
        .with_name("native_quest_conversation_contracts.json")
        .read_bytes()
    )
    if hashlib.sha256(raw).hexdigest() != SOURCE_SHA256:
        raise ValueError("Quest conversation source attestation changed")
    return json.loads(raw)


@lru_cache(maxsize=1)
def source_contract_digest():
    return conversation._digest(_reviewed_source())


class ConditionalBindings(dict):
    """Keep ordinary lookup compatibility while publishing explicit alternatives."""

    def __init__(self, values):
        super().__init__(values)
        self.alternatives = {}


def select_binding(bindings, key, state, *, placement_sha256=None):
    binding = bindings.get(key)
    alternatives = getattr(bindings, "alternatives", {}).get(key)
    if alternatives is None:
        return binding
    authority = queries_from_state(state)
    active = [
        row
        for row in (binding, *alternatives)
        if (placement_sha256 is None or row.placement_sha256 == placement_sha256)
        and authority["IsAchievementRunning"](row.quest_id)
    ]
    if len(active) != 1:
        raise ValueError("Native dialogue requires exactly one running quest branch")
    return active[0]


def all_bindings(bindings):
    yield from bindings.values()
    for alternatives in getattr(bindings, "alternatives", {}).values():
        yield from alternatives


def _validate_choice_feedback(item, edges, bindings):
    replies = item.get("choice_feedback", [])
    if not isinstance(replies, list):
        raise ValueError("Invalid contextual NPC replies")
    row = item["row"]
    seen = set()
    for reply in replies:
        if (
            not isinstance(reply, dict)
            or not {"node_id", "choice_id", "text"} <= reply.keys()
            or reply.keys() - {"node_id", "choice_id", "text", "requires_settlement"}
            or type(reply["node_id"]) is not int
            or type(reply["choice_id"]) is not int
            or not isinstance(reply["text"], str)
            or not 0 < len(reply["text"].strip().encode()) <= 512
            or type(reply.get("requires_settlement", False)) is not bool
        ):
            raise ValueError("Invalid contextual NPC reply")
        edge = reply["node_id"], reply["choice_id"]
        if edge not in edges or edge in seen:
            raise ValueError("Contextual NPC reply requires one published choice")
        if reply.get("requires_settlement") and not any(
            (binding := bindings.get((row["reference_id"], action, *edge))) is not None
            and binding.placement_sha256 == conversation.placement_signature(row)
            for action in row["action_ids"]
        ):
            raise ValueError("Contextual NPC confirmation requires a quest binding")
        seen.add(edge)


# Correct directions in the existing handover reply. The client reads the
# 10402 marker from its own journal and points to the pirate camp on 1358.
_HANDOVER_DIRECTIONS = {
    (5048, 5409, 5563, 12960): (
        "Stay in these caverns. Ignore the journal marker at the pirate camp. "
        "Hunt ten Bitter-Hammers near (68, -137), then return to me."
    ),
}


def _choice_feedback(item, request, *, settled):
    for reply in item.get("choice_feedback", ()):
        if (
            reply["node_id"] == request["node_id"]
            and reply["choice_id"] == request["choice_id"]
            and (settled or not reply.get("requires_settlement"))
        ):
            from wakfu_server.ecology_feedback import information

            text = reply["text"]
            if reply.get("requires_settlement"):
                key = (
                    item.get("quest_id"),
                    item["row"]["reference_id"],
                    reply["node_id"],
                    reply["choice_id"],
                )
                text = _HANDOVER_DIRECTIONS.get(key, text)
            return information(text)
    return None


# One successful structural validation. Never cache sessions, player state,
# actor rows or a caller's mutable copy of the publication.
_validated_contract = None


def publication(db):
    global _validated_contract

    # Re-read the actual transaction's value, including changes before commit.
    # Comparing the complete JSONB text also distinguishes a rolled-back edit
    # or a different test schema without relying on timestamps or row IDs.
    row = db.execute(
        "SELECT value::text AS value FROM settings WHERE name=%s", (SETTING,)
    ).fetchone()
    if row is None:
        return None
    raw = row["value"]
    value = json.loads(raw) if type(raw) is str else deepcopy(raw)
    digest = source_contract_digest()
    cached = _validated_contract
    if (
        type(raw) is str
        and cached is not None
        and cached[0] == raw
        and cached[1] == digest
        and cached[2] is npc_dialogue.catalog()
    ):
        definitions = {item["d"]: item for item in value["definitions"]}
        return value, definitions, deepcopy(cached[3])
    if conversation._digest(value) != digest:
        raise StaleConversationPublication(
            "Published quest conversation differs from its reviewed source"
        )
    native = npc_dialogue.catalog()
    result = _validate_contract(value, native)
    if type(raw) is str:
        _validated_contract = (raw, digest, native, deepcopy(result[2]))
    return result


def _validate_contract(value, native):
    from wakfu_server.combat_local_criteria import parse_local_criterion
    from wakfu_server.achievements import conversation_supplies

    definitions, bindings = conversation.validate_rules(value)
    conversation_supplies.validate(value, native)
    nodes = native["node_index"]
    speakers = {s["ref"]: s for s in native["speakers"]}
    if value.get("alternative_bindings"):
        from wakfu_server.achievements.conversation_authoring import (
            objective_predicates,
        )

        bindings = ConditionalBindings(bindings)
        for declaration in value["alternative_bindings"]:
            _, checked = conversation.validate_rules(
                dict(value, bindings=[declaration])
            )
            key, alternative = next(iter(checked.items()))
            base = bindings.get(key)
            if base is None:
                raise ValueError(
                    "Alternative dialogue binding lacks its canonical source"
                )
            branches = bindings.alternatives.setdefault(key, [])
            if (alternative.quest_id, alternative.placement_sha256) in {
                (row.quest_id, row.placement_sha256) for row in (base, *branches)
            }:
                raise ValueError("Duplicate conditional dialogue quest/source branch")
            if (
                alternative.quest_id == base.quest_id
                and alternative.objective_id != base.objective_id
            ):
                raise ValueError(
                    "A repeated NPC source cannot replace its native objective"
                )
            node = nodes[alternative.node_id]
            choice = next(
                c for c in node["choices"] if c["id"] == alternative.choice_id
            )
            payment = next(
                (
                    turnin
                    for turnin in value.get("turnins", [])
                    if tuple(
                        turnin[field]
                        for field in (
                            "reference_id",
                            "action_id",
                            "node_id",
                            "choice_id",
                        )
                    )
                    == key
                ),
                None,
            )
            for binding in (base, alternative):
                placements = [
                    p
                    for p in value["placements"]
                    if p["row"]["reference_id"] == binding.reference_id
                    and binding.action_id in p["row"]["action_ids"]
                    and conversation.placement_signature(p["row"])
                    == binding.placement_sha256
                ]
                if len(placements) != 1:
                    raise ValueError(
                        "Conditional binding lacks one exact published NPC source"
                    )
                guards = [
                    item["criterion"]
                    for item in placements[0].get("choice_criteria", [])
                    if (item["node_id"], item["choice_id"])
                    == (binding.node_id, binding.choice_id)
                ]
                expression = " && ".join(
                    f"({part})"
                    for part in (node["criteria"], choice["criteria"], *guards)
                    if part.strip()
                )
                objectives = {o["d"] for o in definitions[binding.quest_id]["cjJ"]}
                remaining = (
                    binding.objective_id if len(objectives) > 1 and guards else None
                )
                found, required_item = objective_predicates(
                    expression,
                    binding.quest_id,
                    objectives,
                    payment=payment is not None,
                    payment_basket=payment is not None and "items" in payment,
                    single_objective=len(objectives) == 1,
                    running_branch=binding.quest_id,
                    remaining_objective=remaining,
                    required_objectives=(
                        objectives - {binding.objective_id} if remaining else ()
                    ),
                )
                expected_payment = None
                if payment is not None:
                    expected_payment = (
                        tuple(
                            (item["item_reference"], item["quantity"])
                            for item in payment["items"]
                        )
                        if "items" in payment
                        else (payment["item_reference"], payment["quantity"])
                    )
                if (
                    found != binding.objective_id
                    or payment is not None
                    and required_item != expected_payment
                ):
                    raise ValueError(
                        "Conditional binding differs from exact native branch authority"
                    )
            branches.append(alternative)
    identities = set()
    for item in value["placements"]:
        row = item["row"]
        identity = row["actor_id"]
        if (
            identity in identities
            or item["quest_id"] not in definitions
            or not row["provenance"].startswith(PREFIX)
            or item["activation_policy"]
            not in (
                "qualified_native_availability",
                "already_running",
                "explicit_choice",
            )
            or row["reference_id"] not in speakers
        ):
            raise ValueError("Invalid reconstructed quest NPC publication")
        identities.add(identity)
        anchor = item.get("interaction_anchor")
        if anchor is not None and (
            type(anchor) is not dict
            or set(anchor) != {"x", "y", "z"}
            or any(type(anchor[key]) is not int for key in ("x", "y", "z"))
            or abs(anchor["x"] - row["x"]) + abs(anchor["y"] - row["y"])
            > row["interaction_range"]
        ):
            raise ValueError("Invalid quest NPC interaction anchor")
        actions = {a["id"]: a for a in speakers[row["reference_id"]]["actions"]}
        if not set(row["action_ids"]) <= actions.keys():
            raise ValueError("Quest NPC publication contains a nonnative action")
        territory = item.get("native_action_territory")
        territorial_actions = [
            actions[identity]["criteria"]
            for identity in row["action_ids"]
            if "GetTerritoryId(" in actions[identity].get("criteria", "")
        ]
        if territorial_actions or territory is not None:
            if (
                type(territory) is not int
                or territory <= 0
                or len(row["action_ids"]) != 1
                or territorial_actions != [f"GetTerritoryId() == {territory}"]
            ):
                raise ValueError("Quest NPC action differs from its native territory")
        edges = {}
        for node, choice, target in item["graph"]:
            if (
                node not in nodes
                or target != 0
                and target not in nodes
                or choice not in {c["id"] for c in nodes[node]["choices"]}
                or (node, choice) in edges
            ):
                raise ValueError("Invalid reconstructed native conversation edge")
            edges[node, choice] = target
        _validate_choice_feedback(item, edges, bindings)
        if "native_opening_roots" in item:
            from wakfu_server.native_npc_roots import validate as validate_roots

            validate_roots(item["native_opening_roots"], nodes)
            if (
                item["activation_policy"] != "already_running"
                or row["dialogue_root"] not in item["native_opening_roots"]
            ):
                raise ValueError("Invalid qualified native opening roots")
        if "personal_offer" in item:
            offer = item["personal_offer"]
            if (
                not isinstance(offer, dict)
                or not {"label", "criterion", "refresh_on", "evidence"} <= set(offer)
                or set(offer)
                - {
                    "label",
                    "criterion",
                    "refresh_on",
                    "evidence",
                    "additional_criteria",
                }
                or item["activation_policy"] != "already_running"
                or row["instance_id"] != 0
                or offer["label"] is not None
                and (
                    not isinstance(offer["label"], str)
                    or not 0 < len(offer["label"].encode()) <= 80
                )
                or not isinstance(offer["criterion"], str)
                or not offer["criterion"].strip()
                or not isinstance(offer["refresh_on"], list)
                or not offer["refresh_on"]
                or any(
                    type(identity) is not int or not 0 < identity < 2**31
                    for identity in offer["refresh_on"]
                )
                or not isinstance(offer["evidence"], str)
                or not offer["evidence"].strip()
            ):
                raise ValueError("Invalid personal quest conversation offer")
            parse_local_criterion(offer["criterion"])
            additional = offer.get("additional_criteria", [])
            if not isinstance(additional, list) or any(
                not isinstance(criterion, str) or not criterion.strip()
                for criterion in additional
            ):
                raise ValueError("Invalid additional personal quest offer criteria")
            for criterion in additional:
                parse_local_criterion(criterion)
        if "dungeon_scope" in item:
            quest_dungeon_scope.validate(item, parse_local_criterion)
        if "hidden_accolade_choice" in item:
            nyl_hidden_accolade.validate(item, definitions, nodes, edges, bindings)
        if "existing_native_actor" in item and "existing_dialogue_actor" in item:
            raise ValueError("Quest overlay has ambiguous physical providers")
        for provider_field in ("existing_native_actor", "existing_dialogue_actor"):
            if provider_field not in item:
                continue
            proof = item[provider_field]
            if provider_field == "existing_dialogue_actor" and (
                item["activation_policy"] != "already_running"
                or item.get("available_quests_on_open")
            ):
                raise ValueError(
                    "Captured dialogue overlay cannot activate quests on open"
                )
            if (
                not isinstance(proof, dict)
                or set(proof) != {"source_sha256", "quest_ids", "evidence"}
                or not isinstance(proof["source_sha256"], str)
                or len(proof["source_sha256"]) != 64
                or any(c not in "0123456789abcdef" for c in proof["source_sha256"])
                or not isinstance(proof["quest_ids"], list)
                or not proof["quest_ids"]
                or len(set(proof["quest_ids"])) != len(proof["quest_ids"])
                or any(
                    type(q) is not int or q not in definitions
                    for q in proof["quest_ids"]
                )
                or not isinstance(proof["evidence"], str)
                or not proof["evidence"].strip()
            ):
                raise ValueError("Invalid reviewed existing native actor overlay")
        if "provider_action_criterion" in item and (
            "existing_native_actor" not in item
            or len(row["action_ids"]) != 1
            or not item["provider_action_criterion"]
            or item["provider_action_criterion"]
            != actions[row["action_ids"][0]].get("criteria")
        ):
            raise ValueError(
                "Provider overlay differs from its native action criterion"
            )
        if "provider_overlay_criterion" in item or "provider_overlay_criteria" in item:
            by_quest = item.get("provider_overlay_criteria", {})
            provider = item.get("existing_dialogue_actor") or item.get(
                "existing_native_actor", {}
            )
            if not isinstance(by_quest, dict) or not set(by_quest) <= {
                str(identity) for identity in provider.get("quest_ids", ())
            }:
                raise ValueError("Invalid quest-specific provider overlay predicates")
            criteria = list(by_quest.values())
            if "provider_overlay_criterion" in item:
                criteria.append(item["provider_overlay_criterion"])
            native_criteria = {
                choice.get("criteria")
                for node_id, choice_id in edges
                for choice in nodes[node_id]["choices"]
                if choice["id"] == choice_id
            }
            if (
                not provider
                or (
                    "provider_overlay_criterion" in item
                    and "existing_dialogue_actor" not in item
                )
                or not criteria
                or any(
                    not isinstance(c, str) or not c or c not in native_criteria
                    for c in criteria
                )
            ):
                raise ValueError(
                    "Provider overlay lacks its exact native choice predicate"
                )
        arrival_keys = set()
        for arrival in item.get("choice_paired_arrivals", []):
            from wakfu_server.npc_paired_travel import validate_paired_arrival

            validate_paired_arrival(
                value["placements"], item, arrival, check_floor=True
            )
            pair = (arrival["node_id"], arrival["choice_id"])
            if pair in arrival_keys:
                raise ValueError("Duplicate native paired NPC destination")
            arrival_keys.add(pair)
        for arrival in item.get("choice_approach_arrivals", []):
            if (
                not isinstance(arrival, dict)
                or set(arrival)
                != {
                    "node_id",
                    "choice_id",
                    "source_map_id",
                    "source_object_id",
                    "approach",
                    "direction",
                    "evidence",
                }
                or any(
                    type(arrival[k]) is not int or arrival[k] <= 0
                    for k in (
                        "node_id",
                        "choice_id",
                        "source_map_id",
                        "source_object_id",
                    )
                )
                or (arrival["node_id"], arrival["choice_id"]) not in edges
                or not isinstance(arrival["approach"], dict)
                or set(arrival["approach"]) != {"x", "y", "z"}
                or any(type(arrival["approach"][k]) is not int for k in ("x", "y", "z"))
                or type(arrival["direction"]) is not int
                or not 0 <= arrival["direction"] < 8
                or not isinstance(arrival["evidence"], str)
                or not arrival["evidence"].strip()
                or (arrival["node_id"], arrival["choice_id"]) in arrival_keys
            ):
                raise ValueError("Invalid reviewed NPC exterior approach")
            arrival_keys.add((arrival["node_id"], arrival["choice_id"]))
        route_keys = set()
        for destination in item.get("choice_routes", []):
            if (
                not isinstance(destination, dict)
                or set(destination) != {"node_id", "choice_id", "route", "evidence"}
                or type(destination["node_id"]) is not int
                or type(destination["choice_id"]) is not int
                or (destination["node_id"], destination["choice_id"]) not in edges
                or not isinstance(destination["route"], str)
                or not destination["route"].strip()
                or not isinstance(destination["evidence"], str)
                or not destination["evidence"].strip()
                or (destination["node_id"], destination["choice_id"]) in route_keys
            ):
                raise ValueError("Invalid reviewed native NPC choice destination")
            if (destination["node_id"], destination["choice_id"]) in arrival_keys:
                raise ValueError("Conflicting paired or native NPC destination")
            route_keys.add((destination["node_id"], destination["choice_id"]))
        spoken_keys = set()
        spoken_only = item.get("spoken_only", False)
        if type(spoken_only) is not bool or (
            spoken_only
            and (
                not (
                    item.get("personal_offer")
                    or item.get("dungeon_scope", {}).get("requires_completed_run")
                    is True
                )
                or not item.get("spoken_objectives")
                or edges
            )
        ):
            raise ValueError("Spoken-only NPC requires a scoped offer without choices")
        for spoken in item.get("spoken_objectives", []):
            required = {"quest_id", "objective_id", "action_ids", "evidence"}
            allowed = required | {"distinct_actor", "criterion", "text"}
            if (
                not isinstance(spoken, dict)
                or not required <= set(spoken) <= allowed
                or type(spoken["quest_id"]) is not int
                or spoken["quest_id"] not in definitions
                or type(spoken["objective_id"]) is not int
                or spoken["objective_id"]
                not in {o["d"] for o in definitions[spoken["quest_id"]]["cjJ"]}
                or not isinstance(spoken["action_ids"], list)
                or not spoken["action_ids"]
                or any(type(action) is not int for action in spoken["action_ids"])
                or len(set(spoken["action_ids"])) != len(spoken["action_ids"])
                or not set(spoken["action_ids"]) <= set(row["action_ids"])
                or not isinstance(spoken["evidence"], str)
                or not spoken["evidence"].strip()
                or type(spoken.get("distinct_actor", False)) is not bool
                or "criterion" in spoken
                and (
                    not isinstance(spoken["criterion"], str)
                    or not spoken["criterion"].strip()
                )
                or (spoken_only or "text" in spoken)
                and (
                    not isinstance(spoken.get("text"), str)
                    or not spoken["text"].strip()
                    or not 0 < len(spoken["text"].encode()) <= 512
                )
                or (spoken["quest_id"], spoken["objective_id"]) in spoken_keys
            ):
                raise ValueError("Invalid qualified NPC spoken objective")
            if "criterion" in spoken:
                parse_local_criterion(spoken["criterion"])
            spoken_keys.add((spoken["quest_id"], spoken["objective_id"]))
        running_roots = item.get("running_roots", {})
        if type(running_roots) is not dict or any(
            not str(identity).isdigit()
            or int(identity) not in definitions
            or root not in nodes
            for identity, root in running_roots.items()
        ):
            raise ValueError("Invalid quest NPC running roots")
        starts = item.get("available_quests_on_open", [])
        if (
            not isinstance(starts, list)
            or len(set(starts)) != len(starts)
            or any(
                type(identity) is not int
                or identity not in definitions
                or definitions[identity].get("aqb") is not False
                or any(
                    definitions[identity].get(field) != 0
                    for field in ("cjU", "cjL", "getDuration")
                )
                for identity in starts
            )
        ):
            raise ValueError("Invalid quest NPC opening activation")
        opening_criteria = item.get("opening_quest_criteria", {})
        if type(opening_criteria) is not dict or any(
            key not in {str(identity) for identity in starts}
            or type(criterion) is not str
            or not criterion.strip()
            for key, criterion in opening_criteria.items()
        ):
            raise ValueError("Invalid reviewed opening quest criterion")
        choice_starts = item.get("choice_starts", [])
        choice_criteria = item.get("choice_criteria", [])
        if type(choice_starts) is not list or type(choice_criteria) is not list:
            raise ValueError("Invalid reviewed choice declarations")
        declared_starts = set()
        for declaration in choice_starts + choice_criteria:
            key = declaration.get("node_id"), declaration.get("choice_id")
            if (
                any(type(value) is not int or value <= 0 for value in key)
                or key not in edges
                or type(declaration.get("criterion")) is not str
                or not declaration["criterion"].strip()
                or type(declaration.get("evidence")) is not str
                or not declaration["evidence"].strip()
                or (
                    "settle_parent_first" in declaration
                    and (
                        declaration not in choice_starts
                        or declaration["settle_parent_first"] is not True
                    )
                )
            ):
                raise ValueError("Invalid reviewed choice criterion")
            if declaration in choice_starts:
                quest_id = declaration.get("quest_id")
                if (
                    type(quest_id) is not int
                    or quest_id not in definitions
                    or key in declared_starts
                ):
                    raise ValueError("Ambiguous reviewed quest start choice")
                declared_starts.add(key)
                definition = definitions[quest_id]
                if definition.get("aqb") is not False or any(
                    definition.get(field) != 0
                    for field in ("cjU", "cjL", "getDuration")
                ):
                    raise ValueError(
                        "Reviewed choice start requires a nonrecurring quest"
                    )
        from wakfu_server.combat_local_criteria import parse_local_criterion

        for criterion in list(opening_criteria.values()) + [
            declaration["criterion"] for declaration in choice_starts + choice_criteria
        ]:
            parse_local_criterion(criterion)
        branches = item.get("running_root_branches", {})
        if type(branches) is not dict or any(
            identity not in running_roots for identity in branches
        ):
            raise ValueError("Invalid quest NPC stage roots")
        branch_roots = set()
        for cases in branches.values():
            if not isinstance(cases, list) or not cases:
                raise ValueError("Quest NPC stage roots require reviewed cases")
            for case in cases:
                if (
                    type(case) is not dict
                    or set(case) != {"root", "criterion"}
                    or type(case["root"]) is not int
                    or case["root"] not in nodes
                    or type(case["criterion"]) is not str
                    or not case["criterion"].strip()
                ):
                    raise ValueError("Invalid quest NPC stage root case")
                from wakfu_server.combat_local_criteria import parse_local_criterion

                parse_local_criterion(case["criterion"])
                branch_roots.add(case["root"])
        shared_menus = item.get("shared_running_menus", [])
        if not isinstance(shared_menus, list):
            raise ValueError("Invalid shared quest conversation menus")
        for menu in shared_menus:
            if (
                not isinstance(menu, dict)
                or set(menu) != {"root", "choices", "criterion", "evidence"}
                or type(menu["root"]) is not int
                or menu["root"] not in nodes
                or not isinstance(menu["choices"], dict)
                or len(menu["choices"]) < 2
                or not menu["choices"].keys() <= running_roots.keys()
                or any(type(choice) is not int for choice in menu["choices"].values())
                or len(set(menu["choices"].values())) != len(menu["choices"])
                or not isinstance(menu["criterion"], str)
                or not menu["criterion"].strip()
                or not isinstance(menu["evidence"], str)
                or not menu["evidence"].strip()
            ):
                raise ValueError("Invalid shared quest conversation menu")
            parse_local_criterion(menu["criterion"])
            native_choices = {
                choice["id"]: "".join(choice["criteria"].split())
                for choice in nodes[menu["root"]]["choices"]
            }
            for identity, choice in menu["choices"].items():
                if (menu["root"], choice) not in edges or not any(
                    f"{predicate}({identity})" in native_choices.get(choice, "")
                    for predicate in ("IsAchievementRunning", "IsAchievementActive")
                ):
                    raise ValueError(
                        "Shared quest menu lacks an independently gated native choice"
                    )
            branch_roots.add(menu["root"])
        opening_roots = (
            {row["dialogue_root"]}
            | set(running_roots.values())
            | set(item.get("native_opening_roots", []))
            | {menu["root"] for menu in shared_menus}
        )
        reached = opening_roots | branch_roots
        reply_criteria = item.get("node_criteria", [])
        if not isinstance(reply_criteria, list):
            raise ValueError("Invalid reviewed quest reply predicates")
        # A staged branch can also be an ordinary reply. An override is
        # limited to the reply context, preserving its native opening gate.
        qualified_replies = set(edges.values()) - opening_roots - {0}
        checked_replies = set()
        for reply in reply_criteria:
            if (
                type(reply) is not dict
                or set(reply) != {"node_id", "criterion", "evidence"}
                or type(reply["node_id"]) is not int
                or reply["node_id"] not in qualified_replies
                or reply["node_id"] in checked_replies
                or not nodes[reply["node_id"]]["criteria"]
                or not isinstance(reply["criterion"], str)
                or not reply["criterion"].strip()
                or not isinstance(reply["evidence"], str)
                or not reply["evidence"].strip()
            ):
                raise ValueError("Invalid reviewed quest reply predicate")
            parse_local_criterion(reply["criterion"])
            checked_replies.add(reply["node_id"])
        while True:
            following = {t for (n, _), t in edges.items() if n in reached and t}
            if following <= reached:
                break
            reached.update(following)
        if any(n not in reached for n, _ in edges):
            raise ValueError("Quest conversation contains a disconnected edge")
        bound_objective = any(
            b.reference_id == row["reference_id"]
            and b.quest_id == item["quest_id"]
            and b.placement_sha256 == conversation.placement_signature(row)
            for b in all_bindings(bindings)
        )
        spoken_objective = any(
            declaration["quest_id"] == item["quest_id"]
            for declaration in item.get("spoken_objectives", [])
        )
        # These declarations were independently validated above. An actual
        # opening can produce a reviewed spoken fact, and an accepted choice
        # can enter its reviewed route without inventing an objective edge.
        choice_encounter = item.get("choice_encounter")
        if choice_encounter is not None:
            from wakfu_server.achievements import (
                sadida_sylargh_encounter,
                srambad_eminence_encounter,
            )

            if choice_encounter == srambad_eminence_encounter.OFFER:
                srambad_eminence_encounter.validate_placement(item)
            else:
                sadida_sylargh_encounter.validate_placement(item)
        if not (
            bound_objective
            or spoken_objective
            or choice_encounter is not None
            or item.get("choice_routes")
            or item.get("choice_paired_arrivals")
            or any(
                start["quest_id"] == item["quest_id"]
                and edges[start["node_id"], start["choice_id"]] == 0
                and any(
                    choice["id"] == start["choice_id"]
                    and choice["type"] == 8
                    and choice["criteria"] == start["criterion"]
                    for choice in nodes[start["node_id"]]["choices"]
                )
                for start in choice_starts
            )
        ):
            raise ValueError(
                "Quest NPC has no qualified native objective or route source"
            )
    # Published periodic delivery edges are explicit local reconstructions.
    for config in value.get("recurring_deliveries", []):
        definition = definitions.get(config.get("quest_id"))
        matches = [
            p
            for p in value["placements"]
            if p["row"]["reference_id"] == config.get("reference_id")
            and config.get("action_id") in p["row"]["action_ids"]
        ]
        if (
            len(matches) != 1
            or definition is None
            or definition.get("cjU", 0) <= 0
            or config.get("cycle_policy") != "fixed_native_anchor_v1"
            or config.get("objective_id") not in {o["d"] for o in definition["cjJ"]}
            or type(config.get("item_reference")) is not int
            or config["item_reference"] <= 0
            or type(config.get("item_quantity")) is not int
            or config["item_quantity"] <= 0
            or not config.get("evidence")
        ):
            raise ValueError("Invalid reconstructed recurring delivery")
        graph = matches[0]["graph"]
        for edge in (
            [config["offer_node"], config["offer_choice"], config["accept_node"]],
            [config["accept_node"], config["accept_choice"], 0],
            [config["delivery_node"], config["delivery_choice"], 0],
        ):
            if edge not in graph:
                raise ValueError("Missing recurring dialogue edge")
        from wakfu_server.achievements.rewards import validate as validate_reward

        for reward in definition["cjK"]:
            validate_reward(reward)
    turnin_keys = set()
    for entry in value.get("turnins", []):
        from wakfu_server.achievements.conversation_turnin import requirement_from_entry

        requirement_from_entry(entry)
        key = tuple(
            entry[key] for key in ("reference_id", "action_id", "node_id", "choice_id")
        )
        if key not in bindings or key in turnin_keys:
            raise ValueError("Missing or duplicate item turn-in conversation binding")
        turnin_keys.add(key)
    for link in value.get("activation_links", []):
        source, target = link["after_quest"], link["start_quest"]
        if (
            source not in definitions
            or target not in definitions
            or (
                link.get("policy") == "reconstructed_narrative"
                and (
                    not isinstance(link.get("evidence"), str)
                    or not link["evidence"].strip()
                    or target == source
                )
            )
            or (
                link.get("policy") != "reconstructed_narrative"
                and definitions[target]["cjI"].replace(" ", "")
                != f"IsAchievementComplete({source})"
            )
        ):
            raise ValueError(
                "Quest activation link differs from its native prerequisite"
            )
    return value, definitions, bindings


def _placement_matches(row, item):
    template = item["row"]
    if row["actor_id"] != template["actor_id"]:
        return False
    if "dungeon_scope" in item:
        row = dict(row, instance_id=0)
    return conversation.placement_signature(row) == conversation.placement_signature(
        template
    )


def qualified_placement(row, *, db=None, published=None):
    if row.get("enabled") is not True or not row.get("provenance", "").startswith(
        PREFIX
    ):
        return False
    if published is None:
        if db is None:
            return False
        published = publication(db)
    if published is None:
        return False
    return any(_placement_matches(row, item) for item in published[0]["placements"])


def personal_offer(row):
    publication = row.get("_quest_publication")
    if publication is None:
        return None
    return next(
        (
            item["personal_offer"]
            for item in publication[0]["placements"]
            if "personal_offer" in item and item["row"]["actor_id"] == row["actor_id"]
        ),
        None,
    )


def personal_offer_visible(db, store, character, offer):
    if character is None or store is None:
        return False
    owned = db.execute(
        "SELECT snapshot FROM character_achievement_authority WHERE character_id=%s",
        (character["id"],),
    ).fetchone()
    if owned is None:
        return False
    try:
        queries = queries_from_snapshot(owned["snapshot"])
        return any(
            _criterion(store, character, criterion, queries)
            for criterion in (offer["criterion"], *offer.get("additional_criteria", ()))
        )
    except (ValueError, NotImplementedError):
        return False


@lru_cache(maxsize=32)
def _audience_objectives(criterion):
    """Index only explicit journal dependencies. Scene loading authorizes the NPC."""
    from wakfu_server.combat_local_criteria import parse_local_criterion

    return frozenset(
        node.args[0].value
        for node in ast.walk(parse_local_criterion(criterion))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "IsAchievementObjectiveComplete"
        and len(node.args) == 1
        and isinstance(node.args[0], ast.Constant)
        and type(node.args[0].value) is int
    )


def changed_personal_offers(character, packets):
    private = character["instance_id"] != 0
    changed = {
        struct.unpack_from(">i", payload, 8)[0]
        for opcode, payload in packets
        if opcode in (13312, 13422, 13832)
        and (not private or opcode == 13832 and len(payload) == 12)
        and len(payload) >= 12
        and struct.unpack_from(">q", payload)[0] == character["id"]
    }
    if not changed:
        return set()
    if private:
        return {
            item["row"]["actor_id"]
            for item in _reviewed_source()["placements"]
            if item["row"]["map_id"] == character["map_id"]
            and item.get("dungeon_scope", {}).get("requires_completed_run")
            and changed.intersection(
                _audience_objectives(item["dungeon_scope"]["criterion"])
            )
        }
    return {
        item["row"]["actor_id"]
        for item in _reviewed_source()["placements"]
        if "personal_offer" in item
        and item["row"]["map_id"] == character["map_id"]
        and changed.intersection(item["personal_offer"]["refresh_on"])
    }


def retiring_farewell(session, character, packets):
    """Keep a disappearing personal speaker only for its just-earned last line."""
    actor = session.speaker_id
    node_id = session.node_id
    if (
        actor != getattr(session, "quest_conversation_actor_id", None)
        or not node_id
        or (npc_dialogue.NODE_RESPONSE, struct.pack(">i", node_id)) not in packets
    ):
        return None
    choices = session.nodes[node_id]["choices"]
    if len(choices) != 1 or session.nodes[node_id].get("criteria"):
        return None
    choice = choices[0]
    if (
        choice["type"] not in (8, npc_dialogue.EXIT_CHOICE_TYPE)
        or choice.get("criteria")
        or session.graph.get((node_id, choice["id"])) != 0
    ):
        return None
    source = _reviewed_source()
    item = next(
        (i for i in source["placements"] if i["row"]["actor_id"] == actor), None
    )
    if (
        not item
        or "personal_offer" not in item
        or not _nearby_placement(character, item["row"], item)
        or item["activation_policy"] != "already_running"
        or "choice_encounter" in item
        or any(
            not isinstance(entry, dict) or entry.get("node_id") == node_id
            for field, entries in item.items()
            if field.startswith("choice_")
            for entry in entries
        )
    ):
        return None
    row = item["row"]
    bindings = [
        b
        for b in source["bindings"] + source.get("alternative_bindings", [])
        if b["reference_id"] == row["reference_id"]
        and b["action_id"] in row["action_ids"]
    ]
    if any((b["node_id"], b["choice_id"]) == (node_id, choice["id"]) for b in bindings):
        return None
    if any(
        b["choice_id"] == session.previous_choice_id
        and session.graph.get((b["node_id"], b["choice_id"])) == node_id
        and any(
            op == 13832
            and body.startswith(struct.pack(">qi", character["id"], b["objective_id"]))
            for op, body in packets
        )
        for b in bindings
    ):
        return actor, node_id, choice["id"]
    return None


def continuing_speaker(session, opcode, body):
    """Only a matching reply may include the held actor in its live scene check."""
    held = getattr(session, "quest_held_farewell", None)
    if held and opcode == npc_dialogue.CHOICE_REQUEST:
        actor, node, choice = held
        if (session.speaker_id, session.node_id) == (
            actor,
            node,
        ) and body == struct.pack(">ii", node, choice):
            return actor
    return None


def _row(db, actor_id, published):
    item = next(
        (
            item
            for item in published[0]["placements"]
            if item["row"]["actor_id"] == actor_id
        ),
        None,
    )
    if item is not None and any(
        field in item for field in ("existing_native_actor", "existing_dialogue_actor")
    ):
        # This is a conversation overlay, not a second physical actor. The
        # original provider continues to publish its accredited native model.
        _existing_actor(db, item)
        return dict(item["row"], _quest_publication=published), item
    row = db.execute(
        "SELECT * FROM world_dialogue_npcs WHERE actor_id=%s AND enabled FOR SHARE",
        (actor_id,),
    ).fetchone()
    if (
        row is None
        or item is None
        or "dungeon_scope" in item
        and row["instance_id"] != 0
        or not qualified_placement(row, published=published)
    ):
        raise ValueError("Unavailable qualified quest NPC")
    return row, item


def _existing_actor(db, item):
    if "existing_dialogue_actor" in item:
        from wakfu_server.npc_dialogue_source_overlay import validate

        return validate(db, item)
    return _existing_native_actor(db, item)


def _existing_native_actor(db, item):
    """Check an overlay against the unchanged accredited physical actor."""
    from wakfu_server import npc_placements

    native = db.execute(
        "SELECT * FROM world_native_npc_placements WHERE actor_id=%s AND enabled FOR SHARE",
        (item["row"]["actor_id"],),
    ).fetchone()
    if native is None:
        raise ValueError("Existing native quest actor is unavailable")
    npc_placements.validate(native)
    if not npc_placements.matches_overlay(native, item):
        raise ValueError("Existing native quest actor source changed")
    return native


def try_native_overlay(
    store,
    account_id,
    generation,
    character,
    actor_id,
    action_id,
    *,
    character_provider,
    provider_field="existing_native_actor",
):
    """Prefer one published running story branch; otherwise leave its provider intact.

    The original physical actor remains accredited and keeps its actor ID.
    No quest is activated by this provider selector and no overlay is inferred
    from a translated name, an unoffered native root or a display level.
    """
    with store.connection() as db:
        published = scene_publication(db)
        if published is None:
            return None
        providers = (
            ("existing_native_actor", "existing_dialogue_actor")
            if provider_field is None
            else (provider_field,)
        )
        candidates = [
            (item, field)
            for item in published[0]["placements"]
            if item["row"]["actor_id"] == actor_id
            and action_id in item["row"]["action_ids"]
            for field in providers
            if field in item
        ]
        if not candidates:
            return None
        if len(candidates) != 1:
            raise ValueError("Ambiguous native quest actor overlay")
        item, provider_field = candidates[0]
        _existing_actor(db, item)
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character["id"], selected=True)
        actual = store.character(account_id, character["id"], db)
        _owner(db, actual)
        authority = queries_from_state(storage.load_locked(db, actual["id"]))
        running = []
        for identity in item[provider_field]["quest_ids"]:
            if authority["IsAchievementRunning"](identity):
                running.append(identity)
        if not running:
            return None
        if len(running) != 1:
            raise ValueError("Conflicting native quest actor overlay stages")
        criterion = item.get("provider_overlay_criteria", {}).get(
            str(running[0]), item.get("provider_overlay_criterion", "")
        )
        if any(
            predicate and not _criterion(store, actual, predicate, authority)
            for predicate in (criterion, item.get("provider_action_criterion"))
        ):
            return None

    def rows():
        with store.connection() as db:
            current_publication = publication(db)
            if current_publication is None:
                return []
            return [_row(db, actor_id, current_publication)[0]]

    return begin(
        store,
        account_id,
        generation,
        character,
        actor_id,
        action_id,
        character_provider=character_provider,
        rows_provider=rows,
    )


def recognizes(store, opcode, body, session=None):
    if (
        opcode == npc_dialogue.CHOICE_REQUEST
        and session is not None
        and getattr(session, "quest_conversation_actor_id", None) is not None
    ):
        return True
    if opcode == 13222 and len(body) == 16:
        actor_id = struct.unpack_from(">q", body)[0]
    elif opcode == npc_dialogue.OPEN_REQUEST and len(body) == 13:
        actor_id = npc_dialogue.decode_request(opcode, body)["speaker_id"]
    else:
        return False
    with store.connection() as db:
        row = db.execute(
            "SELECT * FROM world_dialogue_npcs WHERE actor_id=%s AND enabled",
            (actor_id,),
        ).fetchone()
        return row is not None and qualified_placement(row, db=db)


def _criterion(store, character, criterion, authority, *, reset_allowed=None):
    """Bind original exploration-only queries before the shared safe evaluator."""
    from wakfu_server.combat_local_criteria import parse_local_criterion

    profession_levels = {}

    class ExplorationQueries(ast.NodeTransformer):
        def visit_Call(self, node):
            node = self.generic_visit(node)
            if isinstance(node.func, ast.Name) and node.func.id == "IsBreed":
                from wakfu_server.combat_conditions import _NATIVE_BREED_NAMES

                if (
                    len(node.args) != 1
                    or node.keywords
                    or not isinstance(node.args[0], ast.Constant)
                    or type(node.args[0].value) is not str
                    or node.args[0].value.upper() not in _NATIVE_BREED_NAMES
                    or type(character.get("breed")) is not int
                ):
                    raise ValueError("Missing native dialogue breed authority")
                expected_breed = _NATIVE_BREED_NAMES[node.args[0].value.upper()]
                return ast.copy_location(
                    ast.Constant(character["breed"] == expected_breed), node
                )
            if (
                isinstance(node.func, ast.Name)
                and node.func.id == "CanResetAchievement"
            ):
                if (
                    len(node.args) != 1
                    or node.keywords
                    or not isinstance(node.args[0], ast.Constant)
                    or type(node.args[0].value) is not int
                    or reset_allowed is None
                ):
                    raise ValueError("Missing recurring mission reset authority")
                return ast.copy_location(
                    ast.Constant(bool(reset_allowed(node.args[0].value))), node
                )
            if isinstance(node.func, ast.Name) and node.func.id in (
                "HasCraft",
                "GetCraftLevel",
            ):
                if (
                    len(node.args) != 1
                    or node.keywords
                    or not isinstance(node.args[0], ast.Constant)
                    or type(node.args[0].value) is not int
                    or not -(1 << 31) <= node.args[0].value < (1 << 31)
                    or type(character.get("account_id")) is not int
                    or character["account_id"] <= 0
                ):
                    raise ValueError("Missing native dialogue profession authority")
                identity = node.args[0].value
                if identity > 0 and identity not in profession_levels:
                    from wakfu_server.profession_store import stored_level

                    with store.connection() as db:
                        profession_levels[identity] = stored_level(
                            db, character["account_id"], identity
                        )
                level = profession_levels.get(identity)
                value = (
                    identity == 0 or level is not None
                    if node.func.id == "HasCraft"
                    else level or 0
                )
                return ast.copy_location(ast.Constant(value), node)
            if isinstance(node.func, ast.Name) and node.func.id == "HasEquipmentId":
                if (
                    len(node.args) != 1
                    or node.keywords
                    or not isinstance(node.args[0], ast.Constant)
                    or type(node.args[0].value) is not int
                    or not 0 < node.args[0].value < 2**31
                    or type(character.get("active_build_index")) is not int
                    or not isinstance(character.get("builds"), dict)
                    or not isinstance(character.get("inventory_items"), (list, tuple))
                ):
                    raise ValueError("Missing native dialogue equipment authority")
                from wakfu_server.craft_planner import _equipped_uids

                selected = character["builds"].get(character["active_build_index"])
                equipped = (
                    _equipped_uids((selected,)) if selected is not None else set()
                )
                references = {
                    item["uid"]: item["reference"]
                    for item in character["inventory_items"]
                }
                if not equipped <= references.keys():
                    raise ValueError(
                        "Selected equipment is missing its owned inventory unit"
                    )
                present = any(references[uid] == node.args[0].value for uid in equipped)
                return ast.copy_location(ast.Constant(present), node)
            if isinstance(node.func, ast.Name) and node.func.id == "GetInstanceId":
                if (
                    node.args
                    or node.keywords
                    or type(character.get("map_id")) is not int
                ):
                    raise ValueError("Missing native exploration world identity")
                return ast.copy_location(ast.Constant(character["map_id"]), node)
            if isinstance(node.func, ast.Name) and node.func.id == "IsSex":
                if (
                    len(node.args) != 1
                    or node.keywords
                    or not isinstance(node.args[0], ast.Constant)
                    or node.args[0].value not in ("male", "female")
                    or type(character.get("sex")) is not int
                ):
                    raise ValueError("Missing native exploration sex authority")
                expected = 0 if node.args[0].value == "male" else 1
                return ast.copy_location(
                    ast.Constant(character["sex"] == expected), node
                )
            return node

    tree = ExplorationQueries().visit(parse_local_criterion(criterion or "True"))
    return dungeon_criteria.evaluate(
        store,
        ast.unparse(ast.fix_missing_locations(tree)),
        character=character,
        queries=authority,
    )


def _activate(db, store, character, row, definition, *, defer_unavailable=False):
    """Reconstructed producer; the original native availability is preserved."""
    before = storage.load_locked(db, character["id"])
    identity = definition["d"]
    if identity in before["running"] or identity in before["completed"]:
        return []
    authority = queries_from_state(before)
    if not _criterion(
        store, character, native_effective_eligibility.criterion(definition), authority
    ):
        if defer_unavailable:
            return []
        raise ValueError("Native quest availability is not met")
    fact = dict(
        kind="qualified_native_conversation_activation_v1",
        quest_id=identity,
        speaker_id=row["actor_id"],
        native_definition_sha256=conversation._digest(definition),
    )
    if not storage.record_event(
        db, character["id"], f"native-quest-conversation-activation:{identity}", fact
    ):
        raise ValueError("Quest activation receipt lacks its running state")
    after = deepcopy(before)
    after["running"] = sorted(set(after["running"]) | {identity})
    from wakfu_server.achievements.mission_progress import auto_track, seed_counters

    auto_track(after, identity)
    seed_counters(after, definition)
    storage.store(db, character["id"], after)
    return wire.changes(
        character["id"], before, after, [], [], int(store.now().timestamp() * 1000)
    )


def _nearby_placement(character, row, item):
    """Use the published interaction approach while retaining the actor position."""
    from wakfu_server.npc_approach_target import quest_interaction_target
    from wakfu_server.npc_world import nearby

    if not nearby(character, quest_interaction_target(character, row, item)):
        return False
    territory = item.get("native_action_territory")
    if territory is None:
        return True
    from wakfu_server.territory_cells import region_at

    try:
        return (
            region_at(character["map_id"], character["x"], character["y"]) == territory
        )
    except ValueError:
        return False


def _followups(db, store, character, row, published, *, completed=None):
    """Retry earned native prerequisites without rolling back a finished quest.

    A later external prerequisite may unlock the next entry in a chain. Only
    the reviewed links belonging to this placed speaker can start that entry.
    """
    supported = set()
    for placement in published[0]["placements"]:
        if placement["row"]["actor_id"] == row["actor_id"]:
            supported.add(placement["quest_id"])
            supported.update(map(int, placement.get("running_roots", {})))
    opening = completed is None
    if opening:
        completed = storage.load_locked(db, character["id"])["completed"]
    packets = []
    for link in published[0].get("activation_links", []):
        if link["after_quest"] in completed and (
            not opening or link["start_quest"] in supported
        ):
            packets.extend(
                _activate(
                    db,
                    store,
                    character,
                    row,
                    published[1][link["start_quest"]],
                    defer_unavailable=True,
                )
            )
    return packets


def _running_root(store, character, item, state):
    """Select one reviewed quest stage using actual objective state."""
    roots = item.get("running_roots")
    if roots is None:
        roots = {str(item["quest_id"]): item["running_root"]}
    authority = queries_from_state(state)
    row = item["row"]
    summit_prophecy = (
        roots.get("4997") == 5454
        and row["actor_id"] == -2251799934993682
        and row["map_id"] == 1124
        and row["instance_id"] == 0
        and row["reference_id"] == 4273
        and row["action_ids"] == [851]
        and row["dialogue_root"] == 3966
    )
    # The pending prophecy audience precedes other active Summit conversations.
    # Once answered, the existing root selection resumes on the next interaction.
    if summit_prophecy and _criterion(
        store,
        character,
        "IsAchievementRunning(4997) and IsAchievementObjectiveComplete(10290) "
        "and not IsAchievementObjectiveComplete(10523)",
        authority,
    ):
        return 5454
    bossowl_level_audience = (
        roots.get("1676") == 4125
        and row["actor_id"] == -2251799934981709
        and row["map_id"] == 527
        and row["instance_id"] == 0
        and row["reference_id"] == 1709
        and row["action_ids"] == [149]
        and row["dialogue_root"] == 2437
    )
    # Leave the normal and Zinit greetings available after the port briefing.
    if bossowl_level_audience and _criterion(
        store,
        character,
        "IsAchievementRunning(1676) and GetRealLevel() >= 25 "
        "and not IsAchievementObjectiveComplete(3103)",
        authority,
    ):
        return 4125
    active = []
    for identity in roots:
        if (summit_prophecy and identity == "4997") or (
            bossowl_level_audience and identity == "1676"
        ):
            continue
        try:
            running = authority["IsAchievementRunning"](int(identity))
        except ValueError:
            # An absent native period clock cannot select a mission stage.
            # The NPC's separately qualified default greeting remains usable.
            continue
        if running:
            active.append(identity)
    if not active:
        return item["row"]["dialogue_root"]
    resolved = []
    for identity in active:
        branches = item.get("running_root_branches", {}).get(identity, [])
        if not branches:
            resolved.append(roots[identity])
            continue
        matches = [
            branch["root"]
            for branch in branches
            if _criterion(store, character, branch["criterion"], authority)
        ]
        if len(matches) != 1:
            raise ValueError("Quest stage requires one matching native dialogue root")
        resolved.append(matches[0])
    if len(set(resolved)) == 1:
        return resolved[0]
    menus = [
        menu["root"]
        for menu in item.get("shared_running_menus", [])
        if menu["choices"].keys() == set(active)
        and _criterion(store, character, menu["criterion"], authority)
    ]
    if len(menus) != 1:
        raise ValueError("Conflicting active quest chain")
    return menus[0]


def _native_opening_root(store, character, item, state):
    """Use the active reviewed stage before looking up native greeting variants."""
    from wakfu_server.native_npc_roots import select

    if item.get("running_roots"):
        return _running_root(store, character, item, state)

    authority = queries_from_state(state)
    return select(
        item["native_opening_roots"],
        npc_dialogue.catalog()["node_index"],
        available=lambda criterion: _criterion(store, character, criterion, authority),
    )


# Goomy's installed replies still require the report to be pending. Reuse the
# published spoken events on the terminal choices instead of on the greeting.
_GOOMY_REPORTS = {
    (5588, 13019): (5051, 10416),
    (5590, 13023): (5052, 10419),
}


def _goomy_reports(row, item):
    return (
        row.get("actor_id") == -2251799934995047
        and row["reference_id"] == 5408
        and row["action_ids"] == [1210]
        and row["dialogue_root"] == 5543
        and (row["map_id"], row["instance_id"]) == (1359, 0)
        and {
            (b["quest_id"], b["objective_id"])
            for b in item.get("spoken_objectives", ())
        }
        == set(_GOOMY_REPORTS.values())
    )


# The client checks the format-11 unavailable list only for collection
# (cXc). It offers both unconditional dialogues through cXb. For these
# two reviewed hunters only, let the speech bubble open the same published
# conversation as the quest paw. The client supplies no separate speech root.
_HUNTER_GREETINGS = {
    (-2251799934991267, 825): (
        325,
        "3c615b59495a0cc93cbf1bd742aa3a8150c1a207842c8e57ad7903d5df8f85bc",
    ),
    (-2251799934991224, 828): (
        277,
        "c8f7b6be28848cbea38a8476260f89615454eade5f2d5c6fd733d1937cfe5044",
    ),
}


def disciple_greeting_criterion(row, action_id, published):
    """Resolve the installed chapter-specific speech actions on the signed Disciple."""
    if (
        row["actor_id"] != -2251799934991695
        or action_id
        not in (
            472,
            473,
            474,
            475,
            484,
            485,
            738,
            739,
            740,
            741,
            742,
            743,
            744,
            745,
            746,
            1133,
        )
        or not qualified_placement(row, published=published)
        or conversation.placement_signature(row)
        != "23ef6f0d45b57658d1f22fa2b63add965e184f50aeb3daad19e1e7ddf0ddf8d8"
    ):
        return None
    for speaker in npc_dialogue.catalog()["speakers"]:
        if speaker["ref"] == row["reference_id"]:
            for action in speaker["actions"]:
                if action["id"] == action_id and action["type"] == 4:
                    return action["criteria"] or None
    return None


def hunter_greeting(row, action_id, published):
    from wakfu_server.achievements import npc_dialogue_actions

    pair = _HUNTER_GREETINGS.get((row["actor_id"], action_id))
    if pair is None:
        return None
    target, signature = pair
    if (
        not qualified_placement(row, published=published)
        or conversation.placement_signature(row) != signature
        or npc_dialogue_actions.resolve(row, action_id) is not None
    ):
        return None
    for speaker in npc_dialogue.catalog()["speakers"]:
        if speaker["ref"] == row["reference_id"]:
            available = {
                action["id"]
                for action in speaker["actions"]
                if action["type"] == 4 and action["criteria"] == ""
            }
            return target if {action_id, target} <= available else None
    return None


def begin(
    store,
    account_id,
    generation,
    character,
    actor_id,
    action_id,
    *,
    character_provider,
    rows_provider,
):
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character["id"], selected=True)
        _owner(db, character)
        current = store.character(account_id, character["id"], db)
        published = publication(db)
        if published is None:
            raise ValueError("No qualified quest NPC publication")
        row, item = _row(db, actor_id, published)
        dungeon_instance = None
        if "dungeon_scope" in item:
            dungeon_instance = quest_dungeon_scope.qualified_instance(
                db, store, current, item, lock=True
            )
            if dungeon_instance is None:
                raise ValueError("Unavailable owned dungeon quest NPC")
        if "personal_offer" in item and not personal_offer_visible(
            db, store, current, item["personal_offer"]
        ):
            raise ValueError("Personal quest offer is unavailable")
        scene_row = (
            row if dungeon_instance is None else dict(row, instance_id=dungeon_instance)
        )
        if action_id not in row["action_ids"]:
            guard = disciple_greeting_criterion(scene_row, action_id, published)
            if guard is not None:
                # Check the client's chapter before recovery can change the journal.
                # The reviewed conversation and spoken bindings use the base greeting.
                authority = queries_from_state(storage.load_locked(db, current["id"]))
                if not _criterion(store, current, guard, authority):
                    raise ValueError("Native quest NPC action is unavailable")
                greeting = 466
            else:
                greeting = hunter_greeting(scene_row, action_id, published)
            if greeting is None:
                if (actor_id, action_id) in {
                    (-2251799934852999, 520),
                    (-2251799934852999, 830),
                    (-2251799934991224, 826),
                }:
                    raise ValueError("Choose the speech bubble to talk to this hunter.")
                raise ValueError(
                    "This interaction is unavailable. Choose another action."
                )
            action_id = greeting
        if not _nearby_placement(current, scene_row, item):
            raise ValueError(
                "Acércate al personaje y comprueba que estés a su misma altura."
            )
        action_criterion = item.get("provider_action_criterion")
        if action_criterion and not _criterion(
            store,
            current,
            action_criterion,
            queries_from_state(storage.load_locked(db, current["id"])),
        ):
            raise ValueError("Native quest NPC action is unavailable")
        root = row["dialogue_root"]
        packets = []
        for identity in item.get("available_quests_on_open", []):
            guard = item.get("opening_quest_criteria", {}).get(str(identity), "True")
            if guard != "True":
                opening_state = storage.load_locked(db, current["id"])
                if not _criterion(
                    store,
                    current,
                    guard,
                    queries_from_state(opening_state),
                ):
                    continue
            packets.extend(
                _activate(
                    db,
                    store,
                    current,
                    row,
                    published[1][identity],
                    defer_unavailable=True,
                )
            )
        if item["activation_policy"] == "explicit_choice":
            from wakfu_server.achievements import completed_achievement_sets

            packets.extend(completed_achievement_sets.recover(db, store, current))
            packets.extend(_followups(db, store, current, row, published))
            before = storage.load_locked(db, current["id"])
            root = _running_root(store, current, item, before)
        elif item["activation_policy"] == "already_running":
            # This policy controls quest activation, not access to the NPC's
            # native greeting. Choice criteria and completion authorization
            # continue to require the player's real mission state.
            if item.get("running_roots") and "native_opening_roots" not in item:
                root = _running_root(
                    store, current, item, storage.load_locked(db, current["id"])
                )
        else:
            packets.extend(
                _activate(
                    db,
                    store,
                    current,
                    row,
                    published[1][item["quest_id"]],
                    defer_unavailable=True,
                )
            )
        if "native_opening_roots" in item:
            from wakfu_server.achievements import srambad_eminence_encounter

            rescue_root = (
                srambad_eminence_encounter.opening_root(db, store, current)
                if item.get("choice_encounter") == srambad_eminence_encounter.OFFER
                else None
            )
            root = rescue_root or _native_opening_root(
                store, current, item, storage.load_locked(db, current["id"])
            )
        if root == 4207 and actor_id == -2251799934994746 and action_id == 986:
            from wakfu_server.achievements.national_mine_contracts import report_root

            root = report_root(db, current, item) or root
        migrant_song = (
            nation_renunciation.definition(db)
            if root == 2437 and nation_renunciation.matches(row)
            else None
        )
        factory_daily = (
            brakmar_factory_daily.definition(db)
            if brakmar_factory_daily.matches(row)
            else None
        )
    native = npc_dialogue.catalog()
    graph = {(n, c): t for n, c, t in item["graph"]}
    goomy = _goomy_reports(row, item)
    if goomy:
        graph.update(
            {
                (5543, 13018): 5588,
                (5588, 13019): 0,
                (5543, 13021): 5589,
                (5589, 13022): 5590,
                (5590, 13023): 0,
            }
        )
    if migrant_song is not None:
        nation_renunciation.add_graph(graph, native["node_index"])
    allowed = (
        {row["dialogue_root"]}
        | {t for t in graph.values() if t}
        | set(item.get("running_roots", {}).values())
        | set(item.get("native_opening_roots", []))
        | {menu["root"] for menu in item.get("shared_running_menus", [])}
        | {
            case["root"]
            for cases in item.get("running_root_branches", {}).values()
            for case in cases
        }
    )
    declared_edges = frozenset(graph)
    npc_dialogue.add_native_exits(graph, native["node_index"], allowed)
    owner = current["id"], current["account_id"]
    digest = conversation._digest(published[0])
    reply_criteria = {
        reply["node_id"]: reply["criterion"] for reply in item.get("node_criteria", [])
    }
    if goomy:
        # Recheck the original stage guard even on the two unconditional
        # notebook replies if the journal changes during this conversation.
        opening = {
            c["id"]: c["criteria"] for c in native["node_index"][5543]["choices"]
        }
        reply_criteria.update(
            {5588: opening[13018], 5589: opening[13021], 5590: opening[13021]}
        )

    def available(criterion, *, earned_artifact=None):
        value = character_provider()
        if (value["id"], value["account_id"]) != owner:
            return False
        if earned_artifact is not None:
            from wakfu_server.combat_inventory_date_conditions import (
                complete_owned_item_quantity,
            )

            if complete_owned_item_quantity(value, (earned_artifact,)) < 1:
                return False

        # Resolve only explicitly published recurring definitions; transform
        # their reset predicate without bypassing the rest of a compound rule.
        def reset_allowed(identity):
            from wakfu_server.achievements import recurring_turnin

            config = next(
                (
                    c
                    for c in published[0].get("recurring_deliveries", [])
                    if c["quest_id"] == identity
                ),
                None,
            )
            if config is None:
                return False
            with store.connection() as db:
                return recurring_turnin.can_offer(
                    db,
                    value,
                    published[1][identity],
                    config,
                    now_ms=int(store.now().timestamp() * 1000),
                )

        authority = queries(store, value["id"])
        if "IsHero" in (criterion or ""):
            from wakfu_server.achievements.source_quest_encounters import _hero

            def is_hero():
                with store.connection() as db:
                    return _hero(db, value)

            authority["IsHero"] = is_hero
        return _criterion(
            store,
            value,
            criterion or "",
            authority,
            reset_allowed=reset_allowed,
        )

    def authorize(speaker_id, node_id):
        value = character_provider()
        actual = next((r for r in rows_provider() if r["actor_id"] == actor_id), None)
        return (
            actual is not None
            and qualified_placement(actual, published=actual.get("_quest_publication"))
            and _placement_matches(actual, item)
            and speaker_id == actor_id
            and node_id in allowed
            and (dungeon_instance is None or actual["instance_id"] == dungeon_instance)
            and _nearby_placement(value, actual, item)
            and (value["id"], value["account_id"]) == owner
        )

    def authorize_choice(choice):
        if factory_daily is not None and choice["id"] in brakmar_factory_daily.CHOICES:
            value = character_provider()
            if (value["id"], value["account_id"]) != owner:
                return False
            with store.connection() as db:
                return brakmar_factory_daily.authorize(
                    db, store, value, factory_daily, choice["id"]
                )
        if (
            migrant_song is not None
            and choice["id"] in nation_renunciation.OWNED_CRITERIA
        ):
            value = character_provider()
            if (value["id"], value["account_id"]) != owner:
                return False
            with store.connection() as db:
                return nation_renunciation.authorize(
                    db, store, value, migrant_song, choice["id"]
                )
        return any(identity == choice["id"] for _, identity in graph) and visible(
            choice
        )

    def visible(choice):
        artifact = _MISHELL_EARNED_ARTIFACT_CHOICES.get(
            (actor_id, action_id, session.node_id, choice["id"])
        )
        return (
            (not action_criterion or available(action_criterion))
            and available(choice.get("criteria"), earned_artifact=artifact)
            and all(
                available(declaration["criterion"])
                for declaration in item.get("choice_starts", [])
                + item.get("choice_criteria", [])
                if declaration["choice_id"] == choice["id"]
            )
        )

    session = npc_dialogue.DialogueSession(
        native["node_index"],
        graph,
        authorize_node=lambda node: available(
            node.get("criteria")
            if node["id"] == root
            else reply_criteria.get(node["id"], node.get("criteria"))
        ),
        authorize_choice=authorize_choice,
    )
    packet = session.open(root, actor_id, authorize)
    session.quest_nearby = lambda character, actual: (
        conversation.placement_signature(actual)
        == conversation.placement_signature(row)
        and _nearby_placement(character, scene_row, item)
    )
    session.quest_conversation_actor_id = actor_id
    session.quest_native_exits = graph.keys() - declared_edges
    session.quest_choice_visible = visible
    session.migrant_song = migrant_song is not None
    session.quest_publication_sha256 = digest
    session.quest_dungeon_instance = dungeon_instance
    if item.get("spoken_objectives") and not goomy:
        from wakfu_server.achievements import npc_spoken_missions

        spoken_packets = npc_spoken_missions.on_open(
            store, account_id, generation, current, row, action_id, session, digest
        )
        if item.get("spoken_only"):
            session.close()
            return session, packets + spoken_packets
        # The client filters replies when 12969 opens the node. A spoken
        # objective can unlock its next choice in this same conversation.
        return session, packets + spoken_packets + [packet]
    return session, packets + [packet]


def _free_quest_arrival(source, destination_id):
    """Qualify an earned script arrival without bypassing a native toll.

    The NPC scene is not a physical activation of the remote teleporter. Only
    its original unconditional, free public arrival may be reused here.
    """
    destinations = (
        []
        if source is None
        else [
            row
            for row in source["destinations"]
            if row["destination_id"] == destination_id
        ]
    )
    if len(destinations) != 1:
        raise ValueError("Missing or ambiguous native quest boat arrival")
    destination = destinations[0]
    if (
        destination.get("cyZ") != -1
        or destination.get("native_altitude_walkable") is not True
        or type(destination.get("criterion")) is not str
        or destination["criterion"].strip()
        or destination.get("cyW") != 0
        or destination.get("cyX") != 0
        or destination.get("item_reference") != 0
        or destination.get("cof") is not False
    ):
        raise ValueError("Quest boat arrival is not a free native public route")
    return destination


def qualify_approach_arrival(source, declaration):
    """A reviewed script may approach a native entrance, never activate it."""
    if (
        source is None
        or source.get("id") != declaration.get("source_object_id")
        or source.get("map_id") != declaration.get("source_map_id")
        or type(declaration.get("direction")) is not int
        or not 0 <= declaration["direction"] < 8
        or declaration.get("approach") not in source.get("approach_positions", [])
    ):
        raise ValueError("NPC arrival differs from the actual native exterior approach")
    point = declaration["approach"]
    if any(type(point.get(k)) is not int for k in ("x", "y", "z")):
        raise ValueError("NPC exterior approach lacks native coordinates")
    return dict(map_id=source["map_id"], instance_id=0, **point)


def _offered_mutation_choice(session, request):
    """Freeze approval before a payment/start changes its own native criterion."""
    if session.node_id != request["node_id"]:
        raise ValueError("Stale or unsolicited dialogue choice")
    node = session._node(request["node_id"])
    choice = next(
        (row for row in node["choices"] if row["id"] == request["choice_id"]), None
    )
    if (
        choice is None
        or not session.authorize_choice(choice)
        or not session.authorize_speaker(session.speaker_id, request["node_id"])
    ):
        raise ValueError("Quest conversation choice was not offered")
    return choice


def _choose_after_mutation(session, request, offered):
    if offered is None:
        return session.choose(**request)
    authorize = session.authorize_choice
    authorize_node = session.authorize_node
    source_pending = True

    def current_then_live(node):
        nonlocal source_pending
        if source_pending and node is session.nodes.get(request["node_id"]):
            source_pending = False
            return True
        return authorize_node(node)

    # Both the current node and exact choice were approved before this same
    # transaction changed their native predicates. Freeze only that first
    # source-node check; destination nodes (including a loopback) remain live.
    # Speaker ownership/range is never bypassed.
    session.authorize_choice = lambda choice: choice == offered
    session.authorize_node = current_then_live
    try:
        return session.choose(**request)
    finally:
        session.authorize_choice = authorize
        session.authorize_node = authorize_node


def selected_choice_journey(store, session, body):
    """Read public/owned routing once; real choose still owns authorization."""
    if session is None or getattr(session, "quest_conversation_actor_id", None) is None:
        return None, None
    request = npc_dialogue.decode_request(npc_dialogue.CHOICE_REQUEST, body)
    with store.connection() as db:
        published = publication(db)
        if (
            published is None
            or conversation._digest(published[0]) != session.quest_publication_sha256
        ):
            raise ValueError("NPC choice destination publication changed")
        _, item = _row(db, session.quest_conversation_actor_id, published)

        def selected(field):
            return next(
                (
                    entry
                    for entry in item.get(field, ())
                    if (entry["node_id"], entry["choice_id"])
                    == (request["node_id"], request["choice_id"])
                ),
                None,
            )

        return selected("choice_routes"), selected("choice_paired_arrivals")


def selected_choice_route(store, session, body):
    """Read one declared route; authorization still belongs to real choose()."""
    return selected_choice_journey(store, session, body)[0]


def selected_paired_arrival(store, session, body):
    """Route only; the accepted choice transaction owns actual authorization."""
    return selected_choice_journey(store, session, body)[1]


def _expired_farewell(session, row, key, bindings):
    """A bound reply may finish the quest required by its own closing page."""
    reference, action, node_id, choice_id = key
    if (
        key in bindings
        or getattr(session, "previous_choice_id", None) is None
        or session.node_id != node_id
        or session.speaker_id != row["actor_id"]
        or session.graph.get((node_id, choice_id)) != 0
    ):
        return False
    node = session.nodes[node_id]
    if not node.get("criteria") or len(node["choices"]) != 1:
        return False
    choice = node["choices"][0]
    if (
        choice["id"] != choice_id
        or choice["type"] != npc_dialogue.EXIT_CHOICE_TYPE
        or choice.get("criteria")
        or not any(
            target == node_id
            and previous == session.previous_choice_id
            and (reference, action, source, previous) in bindings
            for (source, previous), target in session.graph.items()
        )
        or session.authorize_node(node)
    ):
        return False
    if not session.authorize_speaker(session.speaker_id, node_id):
        raise npc_dialogue.DialogueSpeakerUnavailable(
            "NPC is no longer available or in interaction range"
        )
    if not session.authorize_choice(choice):
        raise ValueError("Dialogue choice was not offered")
    return True


def choose(
    store,
    account_id,
    generation,
    character,
    session,
    body,
    *,
    choice_entry=None,
    paired_position_accounts=None,
):
    request = npc_dialogue.decode_request(npc_dialogue.CHOICE_REQUEST, body)
    previous = (
        session.node_id,
        session.speaker_id,
        session.authorize_speaker,
        session.previous_choice_id,
    )
    try:
        with store.connection() as db:
            db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
            store.lock_character(
                db, account_id, generation, character["id"], selected=True
            )
            _owner(db, character)
            current = store.character(account_id, character["id"], db)
            published = publication(db)
            if (
                published is None
                or conversation._digest(published[0])
                != session.quest_publication_sha256
            ):
                raise ValueError("Quest conversation publication changed")
            row, item = _row(db, session.quest_conversation_actor_id, published)
            dungeon_instance = None
            if "dungeon_scope" in item:
                dungeon_instance = quest_dungeon_scope.qualified_instance(
                    db, store, current, item, lock=True
                )
                if (
                    dungeon_instance is None
                    or dungeon_instance != session.quest_dungeon_instance
                ):
                    raise ValueError("Unavailable owned dungeon quest conversation")
            key = (
                row["reference_id"],
                row["action_ids"][0],
                request["node_id"],
                request["choice_id"],
            )
            edge = key[2:]
            if (
                continuing_speaker(session, npc_dialogue.CHOICE_REQUEST, body)
                == row["actor_id"]
            ):
                if key in published[2] or not _nearby_placement(current, row, item):
                    raise npc_dialogue.DialogueSpeakerUnavailable(
                        "NPC is no longer available or in interaction range"
                    )
                # Revalidate the original speaker, page and answer. The held
                # farewell is terminal and must never issue progress or travel.
                return dict(applied=False, packets=[session.choose(**request)])
            if _expired_farewell(session, row, key, published[2]):
                # Dismiss only. Never replay the preceding binding or run
                # activations, rewards, follow-ups or travel on an expired page.
                return dict(
                    applied=False, packets=[npc_dialogue.disabled_response(session)]
                )
            if (
                edge in getattr(session, "quest_native_exits", ())
                and key in published[2]
            ):
                # The same native farewell can carry an objective at another
                # placement. Here only the implicit, unconditional exit was
                # offered. Revalidate the speaker and choice without settling.
                packet = session.choose(**request)
                return dict(applied=False, packets=[] if packet is None else [packet])
            if edge in _GOOMY_REPORTS and _goomy_reports(row, item):
                from wakfu_server.achievements import npc_spoken_missions

                if not _nearby_placement(current, row, item):
                    raise ValueError("Goomy is no longer in range")
                packet = session.choose(**request)
                if packet is None:
                    return dict(applied=False, packets=[])
                packets = npc_spoken_missions.settle_locked(
                    db, store, current, row, item, key[1], report=_GOOMY_REPORTS[edge]
                )
                if not packets:
                    raise ValueError("This report is no longer pending")
                packets.append(packet)
                return dict(applied=True, packets=packets)
            if brakmar_factory_daily.matches(row) and edge == (
                brakmar_factory_daily.NODE,
                brakmar_factory_daily.CHOICE,
            ):
                if not _nearby_placement(current, row, item):
                    raise ValueError("Unavailable Brakmar factory audience")
                packet = session.choose(**request)
                packets = brakmar_factory_daily.accept(
                    db, store, current, brakmar_factory_daily.definition(db)
                )
                if packet is not None:
                    packets.append(packet)
                return dict(applied=True, packets=packets)
            if (
                getattr(session, "migrant_song", False)
                and nation_renunciation.matches(row)
                and edge in (nation_renunciation.ACCEPT, nation_renunciation.RENOUNCE)
            ):
                native = nation_renunciation.definition(db)
                if native is None:
                    raise ValueError("Migrant Song definition is unavailable")
                packet = session.choose(**request)
                if edge == nation_renunciation.ACCEPT:
                    outcome = dict(
                        applied=True,
                        packets=nation_renunciation.accept(db, store, current, native),
                    )
                else:
                    outcome = nation_renunciation.renounce(db, store, current)
                if packet is not None:
                    outcome["packets"].append(packet)
                return outcome
            # The client can display native replies from other quest lines
            # at a shared node. An unbound reply can dismiss that menu, never
            # infer a destination, activate a quest or settle the signed edge.
            if (
                key not in published[2]
                and hasattr(session, "quest_choice_visible")
                and edge not in session.graph
                and session.node_id == request["node_id"]
                and session.speaker_id == row["actor_id"]
                and request["choice_id"] > 0
            ):
                choices = session._node(session.node_id)["choices"]
                choice = next(
                    (c for c in choices if c["id"] == request["choice_id"]), None
                )
                if choice is not None and session.quest_choice_visible(choice):
                    if not session.authorize_speaker(
                        session.speaker_id, session.node_id
                    ):
                        raise npc_dialogue.DialogueSpeakerUnavailable(
                            "NPC is no longer available or in interaction range"
                        )
                    from wakfu_server.ecology_feedback import information

                    return dict(
                        applied=False,
                        packets=[
                            npc_dialogue.disabled_response(session),
                            information(
                                "This reply is unavailable here. Talk to the character "
                                "again to choose another reply."
                            ),
                        ],
                    )
            if key in getattr(published[2], "alternatives", {}):
                binding = select_binding(
                    published[2],
                    key,
                    storage.load_locked(db, current["id"]),
                    placement_sha256=conversation.placement_signature(row),
                )
            else:
                binding = published[2].get(key)
            hidden_accolade = item.get("hidden_accolade_choice")
            earns_accolade = hidden_accolade is not None and (
                request["node_id"],
                request["choice_id"],
            ) == (hidden_accolade["node_id"], hidden_accolade["choice_id"])
            outcome = dict(applied=False, packets=[])
            recurring = next(
                (
                    c
                    for c in published[0].get("recurring_deliveries", [])
                    if c["reference_id"] == row["reference_id"]
                    and c["action_id"] in row["action_ids"]
                    and (request["node_id"], request["choice_id"])
                    in (
                        (c["accept_node"], c["accept_choice"]),
                        (c["delivery_node"], c["delivery_choice"]),
                    )
                ),
                None,
            )
            # Validate and advance the native session before any payment/state
            # changes; exception handling restores it if the transaction fails.
            if recurring is not None:
                packet = session.choose(**request)
                from wakfu_server.achievements import recurring_turnin

                definition = published[1][recurring["quest_id"]]
                if request["choice_id"] == recurring["accept_choice"]:
                    outcome["packets"].extend(
                        recurring_turnin.accept(
                            db, store, current, definition, recurring
                        )
                    )
                else:
                    outcome = recurring_turnin.deliver(
                        db, store, current, definition, recurring
                    )
                if packet is not None:
                    outcome["packets"].append(packet)
                return outcome
            choices_to_start = [
                declaration
                for declaration in item.get("choice_starts", [])
                if (declaration["node_id"], declaration["choice_id"])
                == (request["node_id"], request["choice_id"])
            ]
            start_quests = [declaration["quest_id"] for declaration in choices_to_start]
            if item["activation_policy"] == "explicit_choice" and (
                request["node_id"],
                request["choice_id"],
            ) == tuple(item.get("start_on_choice", ())):
                start_quests.append(item["quest_id"])
            if len(start_quests) > 1:
                raise ValueError("Ambiguous offered quest start")
            starts = bool(start_quests)
            settle_parent_first = bool(
                choices_to_start and choices_to_start[0].get("settle_parent_first")
            )
            if settle_parent_first and (
                binding is None or binding.quest_id == start_quests[0]
            ):
                raise ValueError("Child admission requires its bound parent objective")
            routes = [
                declaration
                for declaration in item.get("choice_routes", [])
                if (declaration["node_id"], declaration["choice_id"])
                == (request["node_id"], request["choice_id"])
            ]
            if len(routes) > 1:
                raise ValueError("Ambiguous actual NPC choice destination")
            selected_route = routes[0] if routes else None
            pairs = [
                declaration
                for declaration in item.get("choice_paired_arrivals", ())
                if (declaration["node_id"], declaration["choice_id"])
                == (request["node_id"], request["choice_id"])
            ]
            if len(pairs) > 1 or pairs and selected_route is not None:
                raise ValueError("Conflicting actual NPC journey destinations")
            paired_target = None
            if pairs:
                from wakfu_server import npc_paired_travel

                if (
                    paired_position_accounts is None
                    or account_id not in paired_position_accounts
                ):
                    raise ValueError(
                        "Paired NPC journey requires its normal position fence"
                    )
                paired_target = npc_paired_travel.qualify(
                    db, store, current, published, row, item, pairs[0], action_id=key[1]
                )
            if selected_route is not None and not callable(choice_entry):
                raise ValueError(
                    "NPC choice destination requires the normal owned entry handler"
                )
            offered = (
                _offered_mutation_choice(session, request)
                if (
                    starts
                    or binding is not None
                    or selected_route is not None
                    or pairs
                    or earns_accolade
                )
                else None
            )
            entry_proof = None
            if selected_route is not None:
                entry_proof = dict(
                    route_key=selected_route["route"],
                    actor_id=row["actor_id"],
                    reference_id=row["reference_id"],
                    action_id=key[1],
                    node_id=request["node_id"],
                    choice_id=request["choice_id"],
                    publication_sha256=session.quest_publication_sha256,
                    placement_sha256=conversation.placement_signature(row),
                    account_id=account_id,
                    char_id=current["id"],
                    generation=generation,
                    source_position={
                        field: current[field]
                        for field in ("map_id", "instance_id", "x", "y", "z")
                    },
                )
            if starts:
                # Only an offered native choice may activate this quest.
                node = session._node(request["node_id"])
                choice = next(
                    (c for c in node["choices"] if c["id"] == request["choice_id"]),
                    None,
                )
                if (
                    choice is None
                    or not session.authorize_choice(choice)
                    or not session.authorize_speaker(
                        row["actor_id"], request["node_id"]
                    )
                ):
                    raise ValueError("Quest start choice was not offered")
                if not settle_parent_first:
                    outcome["packets"].extend(
                        _activate(
                            db, store, current, row, published[1][start_quests[0]]
                        )
                    )
            if earns_accolade:
                outcome = nyl_hidden_accolade.settle(
                    db,
                    store,
                    current,
                    session,
                    published[1][hidden_accolade["quest_id"]],
                    row,
                    **request,
                )
                outcome["applied"] = True
            elif binding is not None:
                activation_packets = outcome["packets"]
                delivery = next(
                    (
                        entry
                        for entry in published[0].get("turnins", [])
                        if (
                            entry["reference_id"],
                            entry["action_id"],
                            entry["node_id"],
                            entry["choice_id"],
                        )
                        == key
                    ),
                    None,
                )
                if delivery is None:
                    outcome = conversation.settle(
                        db,
                        store,
                        current,
                        session,
                        binding,
                        published[1][binding.quest_id],
                        speaker_row=row,
                        **request,
                    )
                else:
                    from wakfu_server.achievements import conversation_turnin

                    requirement = conversation_turnin.requirement_from_entry(delivery)
                    outcome = conversation_turnin.settle(
                        db,
                        store,
                        current,
                        session,
                        binding,
                        published[1][binding.quest_id],
                        requirement,
                        speaker_row=row,
                        **request,
                    )
                outcome["packets"][:0] = activation_packets
                if settle_parent_first and outcome["applied"]:
                    # A parent reply can require its child to still be inactive.
                    # Both changes commit with this authenticated choice.
                    outcome["packets"].extend(
                        _activate(
                            db, store, current, row, published[1][start_quests[0]]
                        )
                    )
                if (
                    outcome["applied"]
                    and (binding.quest_id, binding.objective_id) == (4771, 9895)
                    and key == (5211, 1142, 4869, 11874)
                ):
                    from wakfu_server.achievements import mission_toolkit

                    outcome["packets"].extend(
                        mission_toolkit.settle(
                            db,
                            store,
                            current,
                            token="osamosa-pandora-assignment",
                            kind="dialogue",
                            reference=11874,
                        )
                    )
            outcome["packets"].extend(
                _followups(
                    db,
                    store,
                    current,
                    row,
                    published,
                    completed=outcome.get("completed", []),
                )
            )
            packet = _choose_after_mutation(session, request, offered)
            if packet is not None:
                outcome["packets"].append(packet)
                feedback = _choice_feedback(item, request, settled=outcome["applied"])
                if feedback is not None:
                    outcome["packets"].append(feedback)
            from wakfu_server.achievements import conversation_supplies

            outcome["packets"].extend(
                conversation_supplies.settle_otomai_gear_recovery(
                    db, store, current, item, **request
                )
            )
            outcome["packets"].extend(
                conversation_supplies.settle(
                    db,
                    store,
                    current,
                    published[0],
                    row,
                    instance_id=dungeon_instance or 0,
                    **request,
                )
            )
            arrivals = [
                arrival
                for arrival in item.get("choice_approach_arrivals", [])
                if (arrival["node_id"], arrival["choice_id"])
                == (request["node_id"], request["choice_id"])
            ]
            if len(arrivals) > 1 or (arrivals and (entry_proof is not None or pairs)):
                raise ValueError("Conflicting native NPC destinations")
            if arrivals:
                from wakfu_server import generic_transports, mission_transport

                arrival = arrivals[0]
                target = qualify_approach_arrival(
                    generic_transports.source(
                        arrival["source_map_id"], arrival["source_object_id"]
                    ),
                    arrival,
                )
                (
                    outcome["saved"],
                    journey_packets,
                ) = mission_transport.public_transition_locked(
                    db, store, account_id, generation, current, target
                )
                outcome["packets"].extend(journey_packets)
                outcome["transport"] = dict(
                    direction=arrival["direction"], destination=target
                )
            if paired_target is not None:
                from wakfu_server import mission_transport

                (
                    outcome["saved"],
                    journey_packets,
                ) = mission_transport.public_transition_locked(
                    db, store, account_id, generation, current, paired_target
                )
                outcome["packets"].extend(journey_packets)
                outcome["transport"] = dict(
                    direction=pairs[0]["direction"], destination=paired_target
                )
            if entry_proof is not None:
                # This same transaction already accepted the real native
                # session choice. The normal owned-entry service rechecks its
                # source and queues durable movement/outbox delivery.
                outcome["owned_entry"] = choice_entry(db, store, current, entry_proof)
                if outcome["owned_entry"].get("public_arrival") is not None:
                    outcome["packets"].extend(outcome["owned_entry"].get("packets", ()))
            if outcome["applied"] and item.get("on_completion_transport") is not None:
                from wakfu_server import generic_transports, mission_transport

                if "saved" in outcome or "owned_entry" in outcome:
                    raise ValueError("Conflicting completion and accepted NPC journeys")

                source_map, source_id, destination_id = item["on_completion_transport"]
                source = generic_transports.source(source_map, source_id)
                destination = _free_quest_arrival(source, destination_id)
                target = {k: destination[k] for k in ("map_id", "x", "y", "z")}
                target["instance_id"] = 0
                (
                    outcome["saved"],
                    journey_packets,
                ) = mission_transport.public_transition_locked(
                    db, store, account_id, generation, current, target
                )
                outcome["packets"].extend(journey_packets)
                outcome["transport"] = dict(
                    direction=destination["direction"], destination=target
                )
            return outcome
    except BaseException:
        (
            session.node_id,
            session.speaker_id,
            session.authorize_speaker,
            session.previous_choice_id,
        ) = previous
        raise


def install(db, document, *, actor_ids=None):
    """Publish reviewed data and nonoverlapping reconstructed NPC rows atomically.

    This is an operator/fixture installer, never an automatic startup seed.
    It does not mutate player progress, quests, inventory, instances or routes.
    """
    from psycopg.pq import TransactionStatus
    from psycopg.types.json import Jsonb

    if db.info.transaction_status != TransactionStatus.INTRANS:
        raise ValueError("Quest publication requires an active transaction")
    if conversation._digest(document) != source_contract_digest():
        raise ValueError("Quest installation differs from its reviewed source")
    conversation.validate_rules(document)
    previous = db.execute(
        "SELECT value FROM settings WHERE name=%s FOR UPDATE", (SETTING,)
    ).fetchone()
    if previous is not None and previous["value"] != document:
        raise ValueError("Quest publication already has a different reviewed contract")
    db.execute(
        "INSERT INTO settings(name,value) VALUES(%s,%s) ON CONFLICT(name) DO NOTHING",
        (SETTING, Jsonb(document)),
    )
    for item in document["placements"]:
        row = item["row"]
        if actor_ids is not None and row["actor_id"] not in actor_ids:
            continue
        if any(
            field in item
            for field in ("existing_native_actor", "existing_dialogue_actor")
        ):
            _existing_actor(db, item)
            continue
        existing = db.execute(
            "SELECT * FROM world_dialogue_npcs WHERE actor_id=%s FOR UPDATE",
            (row["actor_id"],),
        ).fetchone()
        if existing is not None:
            if (
                conversation.placement_signature(existing)
                != conversation.placement_signature(row)
                or existing["enabled"] != row["enabled"]
                or existing["provenance"] != row["provenance"]
            ):
                raise ValueError("Reconstructed quest NPC identity is already occupied")
            continue
        fields = (
            "actor_id",
            "reference_id",
            "map_id",
            "instance_id",
            "x",
            "y",
            "z",
            "direction",
            "dialogue_root",
            "action_ids",
            "interaction_range",
            "enabled",
            "provenance",
        )
        values = [Jsonb(row[k]) if k == "action_ids" else row[k] for k in fields]
        db.execute(
            "INSERT INTO world_dialogue_npcs("
            + ",".join(fields)
            + ") VALUES("
            + ",".join(["%s"] * len(fields))
            + ")",
            values,
        )
    # Validate all native action/node identities before the caller commits.
    publication(db)
