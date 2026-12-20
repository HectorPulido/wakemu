"""Reviewed physical visits offered beside actual owned-story entrances.

Native client teleport menus can omit quest-gated destinations completely. These
separate, explicitly labelled native actors offer the same installed route. They
never assign a quest or replace an entrance price or its source authority.
"""

from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import json
import struct

from wakfu_server import dungeon_instances, dungeon_transport, generic_transports
from wakfu_server import (
    desolation_factory_trial,
    neo_raid_route,
    owned_physical_entry,
    owned_story_controller,
    protozetime_daily_trial,
)
from wakfu_server.achievements.neo_raid_contracts import RAIDS

_BASE = -4400000000000000
_SPAN = 1 << 32
SOURCE_SHA256 = "f843d8a1560ee707b212a72c2ccb7db95e49c7ddb1c685b4c1efe52991920e78"
SOURCE_FILES = (
    ("astrub-cemetery-nest.json", SOURCE_SHA256),
    (
        "bovis-lair-1002.json",
        "21c6c17e93db5097071e59d9f84a52549c37a8408f3bf92488663be97c4bd581",
    ),
    (
        "archaeology-2698.json",
        "8150f2e6eceae762edb87055066cdcb0c12b16ff9d4b6893598e4b9f4a35457d",
    ),
    (
        "kelba-lair-951.json",
        "4ce6aa1726f8a3da59196bfed48ac8a4dd40f730d74a4e14e95608398863d555",
    ),
    (
        "desolation-factory-5348.json",
        "a1027e221f22416fd9febd81a0f67f5863e45304e15724d8be7871acf39fada4",
    ),
    (
        "protozetime-daily-5399.json",
        "8531f4318bc2b14ef05ec40f92865406a1d54ebe8bc48d93a18b31ab39570073",
    ),
)

_FACTORY_OFFERS = {
    declaration.ROUTE: declaration
    for declaration in (desolation_factory_trial, protozetime_daily_trial)
}


def _neo_raid(route_key, source=None):
    if isinstance(route_key, str) and route_key.startswith("native_neo_raid_"):
        return neo_raid_route.offer_raid(route_key, source)
    return None


def _digest(value):
    return sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


@lru_cache(maxsize=1)
def policy():
    """Finite, reviewed capabilities; no visible-quest or route-name inference."""
    from wakfu_server import npc_dialogue

    document = None
    for filename, expected in SOURCE_FILES:
        raw = (
            Path(__file__)
            .with_name("owned_physical_offer_profiles")
            .joinpath(filename)
            .read_bytes()
        )
        if sha256(raw).hexdigest() != expected:
            raise ValueError("Physical entrance offer source has not been reviewed")
        current = json.loads(raw)
        if (
            set(current) != {"schema", "version", "appearance", "offers"}
            or current["schema"] != "owned-physical-offers-v1"
            or current["version"] != 1
        ):
            raise ValueError("Unsupported physical entrance capability")
        if document is None:
            document = current
        else:
            if current["appearance"] != document["appearance"]:
                raise ValueError(
                    "Physical entrance sources disagree on native presentation"
                )
            document["offers"].extend(current["offers"])
    appearance = document["appearance"]
    if set(appearance) != {
        "reference_id",
        "action_id",
        "speaker_sha256",
        "action_sha256",
    }:
        raise ValueError("Physical entrance has malformed native presentation")
    native = npc_dialogue.catalog()
    speaker = next(
        (r for r in native["speakers"] if r["ref"] == appearance["reference_id"]), None
    )
    action = next(
        (
            r
            for r in (speaker or {}).get("actions", ())
            if r["id"] == appearance["action_id"]
        ),
        None,
    )
    if (
        speaker is None
        or action is None
        or action["type"] != 4
        or action["criteria"]
        or _digest(speaker) != appearance["speaker_sha256"]
        or _digest(action) != appearance["action_sha256"]
    ):
        raise ValueError(
            "Physical entrance model/action differs from its original native source"
        )
    identities, sources, bindings = set(), {}, {}
    for offer in document["offers"]:
        if (
            set(offer)
            != {
                "route_key",
                "policy_version",
                "configuration_sha256",
                "source_map_id",
                "source_id",
                "destination_id",
                "native_source_sha256",
                "label",
                "evidence",
            }
            or any(
                type(offer[k]) is not int or offer[k] <= 0
                for k in (
                    "policy_version",
                    "source_map_id",
                    "source_id",
                    "destination_id",
                )
            )
            or not offer["route_key"]
            or not offer["label"]
            or not offer["evidence"]
        ):
            raise ValueError("Malformed physical entrance capability")
        source = (offer["source_map_id"], offer["source_id"])
        key = offer["route_key"]
        shared_factory = (
            source == desolation_factory_trial.SOURCE[:2]
            and {key, sources.get(source)} == _FACTORY_OFFERS.keys()
        )
        # Revisions of a single offer may pin a new configuration. The active
        # version still resolves to exactly one original source and destination.
        identity = (key, offer["policy_version"])
        binding = (
            source,
            offer["destination_id"],
            offer["native_source_sha256"],
            offer["label"],
        )
        if (
            identity in identities
            or bindings.setdefault(key, binding) != binding
            or (source in sources and sources[source] != key and not shared_factory)
        ):
            raise ValueError("Physical entrance offers overlap at one native source")
        identities.add(identity)
        sources[source] = key
    return document


def _declaration(configuration, source):
    route = configuration["route"]
    raid = _neo_raid(route["key"], source)
    if raid is not None and route == neo_raid_route.route_document(raid.dungeon):
        return {"label": neo_raid_route.offer_label(raid)}
    for offer in policy()["offers"]:
        if offer["route_key"] == route["key"] and (
            offer["policy_version"] == configuration["version"]
            and offer["configuration_sha256"] == _digest(configuration)
            and offer["native_source_sha256"] == _digest(source)
            and (offer["source_map_id"], offer["source_id"], offer["destination_id"])
            == (
                route["entry_map_id"],
                route["entry_object_id"],
                route["destination_id"],
            )
        ):
            return offer
    return None


def actor_id(route_key, configuration_sha256, source_sha256):
    # A newly published immutable policy invalidates an old rendered offer UID.
    identity = route_key + ":" + configuration_sha256 + ":" + source_sha256
    return _BASE + int(sha256(identity.encode()).hexdigest()[:8], 16)


def recognizes(opcode, body):
    if opcode != 13222 or not isinstance(body, bytes) or len(body) != 16:
        return False
    identity, _ = struct.unpack(">qq", body)
    return _BASE <= identity < _BASE + _SPAN


def _owned_policy(configuration):
    from wakfu_server.achievements import owned_quest_encounters
    from wakfu_server import owned_object_trials

    topology = configuration.get("topology", {})
    route = configuration["route"]
    if route.get("registration_policy") == neo_raid_route.REGISTRATION:
        if route != neo_raid_route.route_document(route["definition_id"]):
            raise ValueError("Neo physical entrance differs from its reviewed route")
        return
    validators = (
        ("owned_story_controller", owned_story_controller.policy),
        ("owned_quest_encounter", owned_quest_encounters.policy),
        ("owned_object_trials", owned_object_trials.policy),
        (protozetime_daily_trial.MARKER, protozetime_daily_trial.policy),
    )
    selected = [
        validate for name, validate in validators if topology.get(name) is not None
    ]
    if len(selected) != 1 or selected[0](configuration) is None:
        raise ValueError("Physical entrance lacks one typed owned policy")


def _offer_position(source, route_key):
    if _neo_raid(route_key, source) is not None:
        return tuple(source["approach_positions"][0][axis] for axis in "xyz")
    if route_key == protozetime_daily_trial.ROUTE:
        position = protozetime_daily_trial.OFFER_POSITION
        if dict(zip("xyz", position)) not in source.get("approach_positions", ()):
            raise ValueError("Daily factory attendant lost its reviewed approach")
        return position
    return tuple(int(source[axis]) for axis in "xyz")


def _row(configuration):
    route = configuration["route"]
    _owned_policy(configuration)
    source = generic_transports.source(route["entry_map_id"], route["entry_object_id"])
    if source is None:
        raise ValueError("Physical entrance lost its original native source")
    declaration = _declaration(configuration, source)
    if declaration is None:
        raise ValueError("Physical entrance lacks its reviewed capability")
    appearance = policy()["appearance"]
    positions = source.get("approach_positions")
    if not isinstance(positions, list) or not positions:
        raise ValueError("Physical entrance has no published native approach")
    anchor = positions[0]
    if any(type(anchor.get(axis)) is not int for axis in ("x", "y", "z")):
        raise ValueError("Physical entrance has malformed native approach")
    destination = next(
        (
            d
            for d in source["destinations"]
            if d["destination_id"] == route["destination_id"]
        ),
        None,
    )
    factory = _FACTORY_OFFERS.get(route["key"])
    if factory is not None:
        factory.validate_route(route, destination)
    elif destination is None or destination["criterion"] != route["criterion"]:
        raise ValueError("Physical entrance differs from its native destination")
    if _neo_raid(route["key"], source) is None and not any(
        name in route["criterion"] for name in owned_physical_entry._MISSION_NAMES
    ):
        raise ValueError("Physical offer does not waive a mission menu gate")
    proof = dict(
        route_key=route["key"],
        policy_version=configuration["version"],
        configuration_sha256=_digest(configuration),
        source_id=source["id"],
        destination_id=route["destination_id"],
        source_sha256=_digest(source),
    )
    x, y, z = _offer_position(source, route["key"])
    row = dict(
        actor_id=actor_id(
            route["key"], proof["configuration_sha256"], proof["source_sha256"]
        ),
        reference_id=appearance["reference_id"],
        map_id=route["entry_map_id"],
        instance_id=0,
        x=x,
        y=y,
        z=z,
        direction=3,
        action_ids=[appearance["action_id"]],
        action_type=4,
        action_criterion="",
        interaction_range=1,
        interaction_anchor=dict(anchor),
        provenance="Reviewed source-bound physical entrance offer; native model/action, not an original actor placement.",
        _physical_offer=proof,
        _physical_offer_label=declaration["label"],
    )
    if destination.get("cyW", 0) > 0 or destination.get("cyX", 0) > 0:
        row["_physical_offer_label"] += " (entry cost applies)"
    row["_physical_offer_sha256"] = _digest(row)
    return row


def placement(row):
    """Attest only this publisher's independent native actor presentation."""
    if type(row) is not dict or "_physical_offer" not in row:
        return False
    candidate = dict(row)
    digest = candidate.pop("_physical_offer_sha256", None)
    proof = candidate.get("_physical_offer")
    if (
        not isinstance(proof, dict)
        or set(proof)
        != {
            "route_key",
            "policy_version",
            "configuration_sha256",
            "source_id",
            "destination_id",
            "source_sha256",
        }
        or digest != _digest(candidate)
        or not {
            "map_id",
            "actor_id",
            "reference_id",
            "action_ids",
            "instance_id",
            "action_criterion",
            "x",
            "y",
            "z",
            "interaction_anchor",
            "_physical_offer_label",
        }
        <= row.keys()
    ):
        return False
    source = generic_transports.source(row["map_id"], proof["source_id"])
    destination = next(
        (
            d
            for d in (source or {}).get("destinations", ())
            if d["destination_id"] == proof["destination_id"]
        ),
        {},
    )
    suffix = (
        " (entry cost applies)"
        if destination.get("cyW", 0) > 0 or destination.get("cyX", 0) > 0
        else ""
    )
    declared = any(
        offer["route_key"] == proof["route_key"]
        and row["_physical_offer_label"] == offer["label"] + suffix
        and offer["policy_version"] == proof["policy_version"]
        and offer["configuration_sha256"] == proof["configuration_sha256"]
        and offer["native_source_sha256"] == proof["source_sha256"]
        and (offer["source_map_id"], offer["source_id"], offer["destination_id"])
        == (row["map_id"], proof["source_id"], proof["destination_id"])
        for offer in policy()["offers"]
    )
    raid = None if source is None else _neo_raid(proof["route_key"], source)
    if raid is not None:
        declared = (
            (row["map_id"], proof["source_id"], proof["destination_id"])
            == (raid.source_map, raid.entrance, raid.destination)
            and row["_physical_offer_label"]
            == neo_raid_route.offer_label(raid) + suffix
            and bool(source["approach_positions"])
        )
    return bool(
        declared
        and source is not None
        and _digest(source) == proof["source_sha256"]
        and tuple(row[axis] for axis in ("x", "y", "z"))
        == _offer_position(source, proof["route_key"])
        and row["interaction_anchor"] in source.get("approach_positions", ())
        and row["actor_id"]
        == actor_id(
            proof["route_key"], proof["configuration_sha256"], proof["source_sha256"]
        )
        and row["reference_id"] == policy()["appearance"]["reference_id"]
        and row["action_ids"] == [policy()["appearance"]["action_id"]]
        and row["instance_id"] == 0
        and row["action_criterion"] == ""
    )


def rows(db, store, character):
    if character.get("instance_id", 0) != 0:
        return ()
    declarations = {
        r["route_key"]
        for r in policy()["offers"]
        if r["source_map_id"] == character["map_id"]
    }
    # Restrict the active route/version join before reading large dungeon plans.
    # Keep every eligible source here. Ownership and journal checks still follow.
    route_keys = declarations | {
        f"native_neo_raid_{raid.dungeon}"
        for raid in RAIDS
        if raid.source_map == character["map_id"]
    }
    if not route_keys:
        return ()
    installed = db.execute(
        "SELECT q.configuration FROM dungeon_runtime_active_configurations a "
        "JOIN dungeon_runtime_configurations q ON q.route_key=a.route_key "
        "AND q.policy_version=a.policy_version WHERE a.route_key=ANY(%s) AND "
        "(q.configuration->'route'->>'entry_map_id')::bigint=%s "
        "AND (q.configuration->'topology'->'owned_story_controller' IS NOT NULL "
        "OR q.configuration->'topology'->'owned_quest_encounter' IS NOT NULL "
        "OR q.configuration->'topology'->'owned_object_trials' IS NOT NULL "
        "OR q.configuration->'topology'->'protozetime_daily_trial' IS NOT NULL "
        "OR q.configuration->'route'->>'registration_policy'=%s) "
        "ORDER BY a.route_key",
        (sorted(route_keys), character["map_id"], neo_raid_route.REGISTRATION),
    ).fetchall()
    result, seen = [], set()
    for record in installed:
        config = record["configuration"]
        raid = _neo_raid(config["route"]["key"])
        if raid is None and config["route"]["key"] not in declarations:
            continue
        # NPC-choice and generic-action journeys already have distinct visible
        # producers; they are not native teleport menus and must not be aliased.
        if config["route"].get("registration_policy") in (
            "native_npc_choice",
            "native_generic_choice",
        ):
            continue
        source = generic_transports.source(
            config["route"]["entry_map_id"], config["route"]["entry_object_id"]
        )
        if source is None:
            continue
        positions = source.get("approach_positions")
        if (
            not isinstance(positions, list)
            or not positions
            or any(
                not isinstance(point, dict)
                or any(type(point.get(axis)) is not int for axis in ("x", "y", "z"))
                for point in positions
            )
        ):
            # An optional attendant cannot invent an approach for an ordinary
            # zero-mask source, nor make the map bootstrap fail for its absence.
            continue
        try:
            route = dungeon_instances.route(config["route"]["key"])
        except ValueError:
            # An optional offer cannot expose a newly installed route before
            # this World has loaded its normal transport registration.
            continue
        if raid is not None:
            from wakfu_server.combat_geometry import published_geometry

            approach = tuple(positions[0][axis] for axis in "xyz")
            if (
                not neo_raid_route.entry_allowed(db, store, character, raid)
                or approach not in published_geometry(raid.source_map).cells
            ):
                continue
        elif route.key == protozetime_daily_trial.ROUTE:
            if not protozetime_daily_trial.admitted(
                db, character["account_id"], character["id"]
            ):
                continue
        elif route.offer_only:
            from wakfu_server.dungeon_achievement_authority import queries_from_snapshot
            from wakfu_server.dungeon_criteria import evaluate

            authority = db.execute(
                "SELECT snapshot FROM character_achievement_authority WHERE character_id=%s",
                (character["id"],),
            ).fetchone()
            if authority is None or not evaluate(
                store,
                route.criterion,
                character=character,
                queries=queries_from_snapshot(authority["snapshot"]),
            ):
                continue
        elif not owned_physical_entry.qualifies(store, route, db=db):
            continue
        if _declaration(config, source) is None:
            continue
        row = _row(config)
        if row["actor_id"] in seen:
            raise ValueError("Physical entrance actor identity collision")
        seen.add(row["actor_id"])
        result.append(row)
    return tuple(result)


def resolve(db, store, character, identity, action):
    """Requalify actual visible source identity and the original paid route."""
    row = next(
        (r for r in rows(db, store, character) if r["actor_id"] == identity), None
    )
    if row is None or action not in row["action_ids"] or not placement(row):
        raise ValueError("Physical entrance offer is no longer available")
    proof = row["_physical_offer"]
    route = dungeon_instances.route(proof["route_key"])
    if route.offer_only:
        source = generic_transports.source(row["map_id"], proof["source_id"])
        resolved = _FACTORY_OFFERS[route.key].resolve_offer(route, source)
    else:
        neo = _neo_raid(route.key) is not None
        resolved = dungeon_transport.resolve_route(
            row["map_id"],
            proof["source_id"],
            proof["destination_id"],
            flag=int(neo),
        )
    if resolved is None or resolved["route"].key != proof["route_key"]:
        raise ValueError("Physical entrance route changed")
    return row, resolved


def spawn_packets(db, store, character):
    from wakfu_server import npc_world

    return tuple(
        npc_world.spawn(row, enabled_actions=row["action_ids"])
        for row in rows(db, store, character)
    )
