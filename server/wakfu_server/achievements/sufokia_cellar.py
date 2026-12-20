"""Authenticated house-key entrance and the two sides of the Sufokia cellar."""

import struct
import time

from wakfu_server import mission_transport, owned_story_mechanics, quest_inventory
from wakfu_server.exploration_artifact_actions import _teleport
from . import mission_toolkit, storage


def _profile(map_id, digest):
    return {
        "map_id": map_id,
        "steps": [],
        "native_sources": {
            "path": f"sufokia-cellar-{map_id}.native.v1.json",
            "sha256": digest,
        },
    }


EXTERIOR = _profile(
    1135, "aa6787e7b0d3aafd90e93affdab8cd0efb8fbbc8e20e29735257dfdef887fad5"
)
CELLAR = _profile(
    1154, "e41ab5b2aa0c4c1a4d72d67e55f219ec17ceb058b868dd61d2a56e35d2a0a288"
)
ENTRANCE, ANVIL, DOOR = 31366, 31729, 31689
REQUESTS = {
    struct.pack(">qHH", source, 0, 0): (source, profile)
    for source, profile in ((ENTRANCE, EXTERIOR), (ANVIL, CELLAR), (DOOR, CELLAR))
}
POSITION = ("map_id", "instance_id", "x", "y", "z")


def _select(db, store, character, source, profile):
    if character["map_id"] != profile["map_id"] or character["instance_id"] != 0:
        raise ValueError("The cellar action requires the original public scene")
    native = owned_story_mechanics.sources(profile)
    xyz = [character[key] for key in "xyz"]
    if xyz not in native["interaction_approaches"][str(source)]:
        raise ValueError("Use the cellar action from its native approach")
    journal = storage.load_locked(db, character["id"])
    objectives = set(journal["objectives"])
    # After the bandana completes the quest, the original Active flag still
    # authorizes the reverse crossing. Running alone would trap the player.
    returning = (
        source == DOOR and xyz == [7559, 7568, 0] and 4295 in journal["completed"]
    )
    if not returning and (
        not {4285, 4295} <= set(journal["running"])
        or 8944 not in objectives
        or quest_inventory.quantity(character, (26368,)) < 1
    ):
        raise ValueError("Find the key in the house before entering the cellar")
    if source == ANVIL and 9427 in objectives:
        raise ValueError("You already inspected the anvil")
    action = owned_story_mechanics.authorize_action(
        db, store, character, profile, source, 0
    )
    expected = {ENTRANCE: 3169, ANVIL: 3174, DOOR: 3188 if xyz[0] == 7559 else 3186}
    effect = next(
        row for row in action["effects"] if row["action_reference"] == expected[source]
    )
    if not owned_story_mechanics.allowed(db, store, character, effect["criterion"]):
        raise ValueError("Inspect the suspicious anvil before using the door")
    if source == ANVIL:
        return None
    destination, direction, delay = _teleport(effect)
    if delay != (100 if source == DOOR else 0):
        raise ValueError("Unexpected native cellar transfer duration")
    return dict(destination=destination, direction=direction)


def _use(store, account, generation, previous, source, profile):
    from wakfu_server.simple_item_actions import _idle

    owner = previous["id"]
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account,))
        store.lock_character(db, account, generation, owner, selected=True)
        current = store.character(account, owner, db)
        if any(previous[key] != current[key] for key in POSITION):
            raise ValueError("Your position changed before the cellar action")
        _idle(db, owner, store.now())
        route = _select(db, store, current, source, profile)
        if route is not None:
            saved, packets = mission_transport.public_transition_locked(
                db, store, account, generation, current, route["destination"]
            )
            return route, saved, packets
        # The original server callback 3174 is missing. Reconstruct its sole
        # hidden objective from the two installed door predicates.
        packets = mission_toolkit.settle(
            db,
            store,
            current,
            f"sufokia-anvil:{owner}",
            "generic_action_completed",
            ANVIL,
            only_profile="sufokia-4295",
        )
        if 9427 not in storage.load_locked(db, owner)["objectives"]:
            raise ValueError("Cellar mission is unavailable")
        return None, current, packets


def handle(app):
    state, runtime = app.state, app.runtime
    request = REQUESTS.get(state.body)
    if request is None:
        return False
    source, profile = request
    if (
        state.character["map_id"] != profile["map_id"]
        or state.character["instance_id"] != 0
    ):
        return False
    if (
        not state.loaded
        or state.environment_ticket is not None
        or app.environment_blocked()
    ):
        raise ValueError("Finish your current activity first")
    if source == DOOR:
        # Only the requesting session waits. Never hold a lock or DB lease
        # through the native delay. Re-read all authority after it expires.
        time.sleep(0.100)
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(
            account_id=state.account_id,
            generation=state.generation,
            character_id=state.character["id"],
        )
        route, saved, packets = _use(
            runtime.STORE,
            state.account_id,
            state.generation,
            state.character,
            source,
            profile,
        )
        if route is None:
            app.publish_settled_quest_packets(packets)
        else:
            app.publish_public_transport(
                route,
                saved,
                generic_route=True,
                before_bootstrap=lambda: app.publish_settled_quest_packets(packets),
            )
    return True
