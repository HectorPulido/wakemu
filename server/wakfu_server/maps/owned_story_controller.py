"""Declarative, owner-scoped room mechanics backed by durable native producers.

This module never interprets a client callback as a victory. The caller owns
its action barrier and SQL transaction, and must apply every returned mechanic
through its normal native adapter before the receipt commits. Profiles remain
inactive until their encounters, door collision and presentation adapters exist.
"""

from copy import deepcopy
from hashlib import sha256
import json
import re
import struct

from wakfu_server.achievements import storage

SCHEMA = "owned-story-controller-v1"
KINDS = frozenset(
    (
        "interactive",
        "dynamic_pickup",
        "zone_trigger",
        "room_admission",
        "room_available",
        "room_victory",
        "room_defeat",
        "emote_performed",
        "native_travel",
        "scenario_complete",
        "world_ready",
        "npc_spoken",
        "npc_target",
        "npc_targets_completed",
        "trial_success",
    )
)
EFFECTS = frozenset(
    (
        "scenario_event",
        "element_state",
        "native_loot",
        "native_transfer",
        "quest_objective",
        "scene_position",
        "stage_position",
        "reviewed_npc_position",
        "native_state",
        "context_refresh",
        "native_item_gate",
        "native_item_reward",
        "reviewed_item_grant",
    )
)
_STORY_ELEMENT_OVERRIDES = {
    ("astrub-temple-887", "room1-victory", 23399): dict(visible=False, usable=False),
    ("astrub-temple-887", "room4-victory", 23401): dict(visible=False, usable=False),
    # Installed chest assets6006/6008/6022 use state3, gate asset5220 state2.
    ("astrub-temple-887", "room1-key", 23399): dict(state=3),
    ("astrub-temple-887", "boss-key", 23401): dict(state=3),
    ("astrub-temple-887", "room1-gate", 23400): dict(state=2),
    ("astrub-temple-887", "boss-gate", 23406): dict(state=2),
    ("wild-temple-718", "air-prison-key-chest", 20672): dict(state=3),
    ("wild-temple-718", "boss-key-collected", 20675): dict(state=3),
    # Chest 6006 has closed pose 1 and open pose 3. Pose 0 has no sprite.
    ("frigost-freezepop-lab-522", None, 18142): dict(state=1),
    ("frigost-freezepop-lab-522", "workshop-formation-defeated", 18142): dict(state=1),
    ("frigost-freezepop-lab-522", "workshop-chest-examined", 18142): dict(state=3),
    ("whisper-crisper-1302", None, 32856): dict(state=1),
    ("whisper-crisper-1302", "crisper-sergeant-victory", 32856): dict(state=1),
    ("zinit-cult-cave-987", None, 25374): dict(state=1),
    # Shell 8627 has only pose 1. Pose 0 leaves no sprite to click.
    ("zinit-wild-shell-cave-1138", None, 27548): dict(state=1),
    ("zinit-wild-shell-cave-1138", "examine-abandoned-shell", 27548): dict(state=1),
    # The diamond's QV mask 0x0100 accepts only its own tile. Keep it
    # walkable while the player inspects it to unlock the encounter.
    ("ereboria-cire-1366", None, 33379): dict(blocks_movement=False),
    # Asset8768 only has a closed pose. An open passage removes the barrier.
    ("ereboria-cire-1366", "cire-door-open", 33379): dict(state=1, visible=False),
    # The typed door keeps open state0 for collision. Its attachment only has state1.
    ("whisper-prison-1299", "prison-door-open", 16328): dict(
        visible=False, usable=False
    ),
}
_PROGRESSION_HINTS = {
    "harebourg-gallery-defense-601": {
        "gallery-defense-won": "Close the results to return to the lift. Use the same lift again to reach the excavation.",
    },
    "frigost-summit-confrontation-541": {
        "summit-confrontation-defeat": "Your encounter with the Count is recorded. Once back on the summit, use the exit to return to the manor.",
    },
    "frigost-freezz-536": {
        "freezz-outlasted": "The memory of Freezz's attack is complete. Back in the library, look for the book hiding the castle key.",
    },
    "kelba-hideout-948": {
        "hideout-hadibal-debrief": "Hadibal: I made a deal with the Riktus to keep the market safe. I was wrong to count on them.",
    },
    "enurado-voyager-chest-855": {
        "chest-arrived": "For Xelorium, use the raised pad near the entrance, then the bookcase. On your first visit, open both doors and reach the center tile. Use the west, south and east panels in room two. Open both gates and reach the upper center tile in room three.",
        "barrier-one": "The first seal opened. The sealed corridor is reached through the fourth portal in the main hall.",
        "second-west-panel": "The west panel is set. Find the south panel.",
        "second-south-panel": "The south panel is set. Finish at the east panel.",
        "barrier-two": "The second seal opened.",
        "third-lower-panel": "The lower gate is open. Use the upper panel beyond it.",
        "third-upper-panel": "The upper gate is open. Stand on the center tile, then open the chest beyond it to recover the travel key.",
        "barrier-three": "The third seal opened. The key chest is just beyond the upper tiles.",
        "key-chest-accessed": "The Limited-use I.D.S. activates the maze portals. Enter the sealed corridor from the fourth portal in the main hall.",
        "sealed-floor-crossed": "Find the security console in the maze before entering the extraction room.",
        "security-disabled": "The final security panel is disabled. Reach the extraction room through the lower portal from the central island.",
        "extraction-floor-reached": "Use the far return portal to reach the main hall, then leave through the original exit.",
    },
    "enurado-trickree-847": {
        "complete-purse": "Both pockets are accounted for. Take the full purse back to the Pickpocket Guild Master.",
    },
    "enurado-embassy-864": {
        "reserve-permission": "The reserve is open to you. Go inside and prepare the bottle before returning to the ambassador.",
        "completed-assignment": "Your assignment at the embassy is complete. Return to the guild with your report.",
    },
    "bilbyza-stage-554": {
        "amulet-attendant-escorted": "Open the storeroom chest, then leave by the nearby gate.",
        "challengers-defeated": "The second stage bout is ready. Close the results to face the final challenger.",
        "finale-defeated": "The show is over. Use the return portal to reach the lobby.",
    },
    "whisper-fort-453": {
        "fort-infantry-defeat": "Reenter the Fort and face the Crossbowman one tile away. Use /chuchair to show that you know Airwhisp.",
        "fort-airwhisp": (
            "After both Fort exercises, head to the tundra. Clear the faint white paint "
            "in two rows starting at (-212, 60) and (-210, 66). Each row has five marks "
            "two tiles apart. Right-click each mark, choose the flask and wait three seconds. "
            "Find the Lieutenant at (-213, 66)."
        ),
    },
    "frigost-flight-542": {
        "flight-deck-entered": "Use the flight control at the end of the steering deck to land at the summit.",
    },
    "harebourg-guard-697": {
        "vault-guard-defeated": "The guard is down. Use the far portal to enter the vault.",
    },
    "ohwymi-sanctuary-807": {
        "sanctuary-loaded": "Take the west portal near (-5, 34) to reach the boots chest.",
        "sanctuary-boots-opened": "Return through the side chamber portal and defeat the Amybia in the central hall.",
        "sanctuary-amybia-defeated": "Use the front exit at (7, -11), then return to the Castuc camp.",
    },
    "saharach-spore-room-803": {
        "spore-room-entered": "Follow the care trail from the near patch to the middle patch, then to the far patch beside the Fungi Master.",
        "care-trail-tended": "The sample is ready. Take it to the Fungi Master before facing the two strains.",
        "inhibitor-returned": "Fungi Master: I'll keep the sample here. Deal with the two strains, then come back to me.",
    },
    "wabbit-royal-burrow-592": {
        "wa-audience": "Open the vial chest and use its ten empty vials to collect the fungal samples. Return to the Wa with all ten spores.",
        "vial-chest-opened": (
            "One patch grows behind the lamp beside the throne. Stand at (-14, 4) "
            "and right-click the spores just beyond the lamp's right edge."
        ),
    },
    "ohwymi-castuc-camp-800": {
        "camp-arrived": "For the relay, face the herald from (-16, -8) and use /hi. For a later audience, speak with the chief.",
        "chief-greeting-sent": "Take the west portal by (-12, -15) to dispatch the greeting.",
        "west-relay-dispatched": "Face the Castupod from (128, -11), use /calm, and return through the portal.",
        "west-relay-returned": "Take the north portal by (0, -17).",
        "north-relay-dispatched": "Face the Pampastuc from (128, -84), use /clap, and return through the portal.",
        "north-relay-returned": "Take the east portal by (8, -14).",
        "east-relay-dispatched": "Face the Saguaro from (54, -85), use /point, and return through the portal.",
        "east-relay-returned": "Face the herald again and use /yes to confirm the audience.",
        "chief-audience-confirmed": "Speak to the chief from (-12, -11).",
    },
    "astrub-temple-887": {
        "entry-guide": "Defeat the cultists to advance automatically to the next chamber.",
        "room1-victory": "The way to the next cultist group is open.",
        "room1-key": "The gate opens automatically after the group is defeated.",
        "room1-gate": "Defeat the next group of cultists.",
        "room2-victory": "The artifact is recovered on the way to the next group.",
        "artifact-scene-done": "The passage to the next cultist chamber opens automatically.",
        "puzzle-first-lever": "The lever opened the way. You'll cross to the next chamber.",
        "puzzle-second-lever": "Defeat the next group of cultists to reach the boss key.",
        "room4-victory": "The way to the cult's leader is open.",
        "boss-key": "The passage to the cult's leader opens automatically.",
        "boss-gate": "The cult's leader is in the next room.",
        "boss-exit-scene-done": "The exit is open. Check the knight's cage before you leave if you wish.",
        "knight-cage": "Use the exit at the far end of the room.",
    },
    "wild-temple-718": {
        "air-gem-earned": "Bonta archaeologist: Take the Air Gem. Place it with Earth at the north statue.",
        "earth-gem-earned": "Amakna archaeologist: Here is the Earth Gem. It belongs at the north statue with Air.",
        "fire-gem-earned": "Lebbocq: Take this Fire Gem to the south statue. You will need the Water Gem there, too.",
        "water-gem-earned": "Sufokia archaeologist: The Water Gem is yours. Place it with Fire at the south statue.",
        "temple-entered": "Recover the four elemental gems in any order and place them in the temple statues.",
        "air-entry-victory": "Open the chest to get the prison key.",
        "air-prison-key-chest": "Use the key on the prison gate.",
        "four-gems-passage-opened": "The statues opened the passage. Follow it to the guardian.",
        "gem-guardian-defeated": "Open the guardian's chest for the next key.",
        "boss-key-collected": "Use the key on the central gate to reach the artifact chambers.",
        "relic-guardian-defeated": "Pick up the relic the guardian was protecting.",
        "artifact-taken": "The relic opened the way ahead. Follow the passage out.",
    },
    "whisper-crisper-1302": {
        "crisper-sergeant-victory": "The chest is unlocked. Open it and read the Sergeant's orders.",
        "crisper-read-orders": "You've read the orders. Use the exit to leave the chamber.",
    },
    "ereboria-cire-1366": {
        "cire-confrontation-earned": "Close the result to leave the hideout. Go back to Cyross and tell him what happened.",
        "cire-door-open": "The passage is open. Go inside and confront Cire Momore.",
    },
    "whisper-prison-1299": {
        "prison-general-victory": "Use the General's key on the prison door.",
        "prison-door-open": (
            "The cell is open. Right-click each of the four prisoners and choose the sword "
            "to free them. Each prisoner will reply without starting a fight."
        ),
        "prison-release-complete": "All four prisoners are free. Use the prison exit to return to the surface.",
    },
    "harebourg-excavation-602": {
        "site-entered": "Follow the gallery and stop on the survey strip at (6, -75).",
        "excavation-surveyed": (
            "Stand at (5, -89). Right-click the notes on the wall beside the drafting table "
            "and choose the page icon to prepare the Wobot."
        ),
        "wobot-calibrated": (
            "The Wobot is ready. Stand at (6, -90), right-click the edge of the opening "
            "in the wall and jump through."
        ),
    },
    "nations-sufokia-hangar-1096": {
        "fleebagh-paid": "Your fare is paid. Speak to the same captain again to start the dock defense.",
        "bwork-paid": "Your fare is paid. Speak to the Bwork captain again to begin the diving inspection.",
        "ladder-exam-started": (
            "Stay in the hangar. Stop beside the ladder at (-11,15), then stop at "
            "(-15,14), (-18,13), (-8,13) and (-10,15) in order."
        ),
    },
    "nations-brakmar-platforms-1082": {
        "experiment-entered": "Operate the two controls opposite each other, then the control by the twin doors.",
        "platform-a": "Platform A is ready.",
        "platform-b": "Platform B is ready.",
        "platform-c": "The experiment is complete. Take the passage to the palace tunnel.",
    },
    "zinit-cult-cave-987": {
        "cave-room1-victory": "The passage is open. Go deeper into the cultists' cave.",
        "cave-drill-key": "You found the drill key. Use the drill at (54, -24) to continue.",
        "cave-exit-scene-done": "The way out is open. Use the exit beyond the drill to reach the beach.",
    },
    "astrub-mount-training-879": {
        "training-enclosure-loaded": (
            "Let the dragoturkey chase you across open ground to tire it out, "
            "and use your trainer's abilities to keep it calm. Fit the harness "
            "before attempting a capture. You need at least 5 endurance and "
            "the dragoturkey needs at least 12 exhaustion."
        ),
        "training-native-capture": (
            "The dragoturkey is trained. Use the enclosure exit to return to Astrub."
        ),
    },
    "huppermage-occullege-1029": {
        "occullege-entered": "Use the Air portal to begin the trials.",
        "occullege-room-1-won": "The Water portal is open. Use it for your next trial.",
        "occullege-room-2-won": "The Earth portal is open. Use it for your next trial.",
        "occullege-room-3-won": "The Fire portal is open. Use it for your final trial.",
        "occullege-room-4-won": "You've completed the trials. Use the exit to return to the school grounds.",
    },
    "zinit-vessel-1121": {
        "ullu-debrief": "Use the passage from the Screen Room to reach the Cryo Room. Inspect the capsule there.",
        "cryo-encounter-won": "The Cryo Room is clear. Inspect the blocked door.",
        "past-cryo-encounter-won": "Return to Ullu in the past Screen Room and report what happened.",
        "archive-guard-won": "Return to the archive entrance to read the recovered notes.",
        "archive-notes-read": "The notes identify four separate controls. Operate each before returning to the Cryo Room door.",
    },
    "nations-nemotilus-1098": {
        "boarded": "Survey the lower cargo hold, then report to Nautilor at the navigation station.",
        "navigation-reported": "On the main deck, right-click the ladder beside the barrel to inspect the sealed hatch.",
        "hatch-inspected": "Below the navigation station, use the floor lever between the purple lights.",
        "release-found": "Defeat the sailor guarding the release control.",
        "release-secured": "Return to the ladder beside the barrel on the main deck. Use the hatch to reach the seabed.",
    },
    "nations-nemotilus-seabed-1099": {
        "nekark-defeated": "Use the hatch again to reach Merkator.",
    },
    "nations-nemotilus-merkator-1099": {
        "agreement-accepted": "Use the hatch to continue toward the next landing.",
    },
}


def progression_hint(selected, step_id):
    hint = _PROGRESSION_HINTS.get(selected["id"], {}).get(step_id)
    if hint is None:
        return None
    from wakfu_server.ecology_feedback import information

    return information(hint)


def _positive(value):
    return type(value) is int and value > 0


def _digest(value):
    return sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def optional_entry_phase(selected):
    """Select an owner's story phase on an otherwise public native route."""
    phase = selected.get("optional_private_entry")
    if phase is None:
        return None
    if not isinstance(phase, dict) or set(phase) not in (
        {"quest_id", "completed_objective_id"},
        {"quest_id", "completed_objective_ids"},
    ):
        raise ValueError("Optional private story entry requires its owner quest phase")
    quest = phase["quest_id"]
    objective = phase.get("completed_objective_id")
    required = phase.get("completed_objective_ids", [objective])
    if (
        type(quest) is not int
        or not 0 < quest < 2**31
        or quest != selected["admission"]["quest_id"]
        or type(required) is not list
        or not required
        or any(type(value) is not int or not 0 < value < 2**31 for value in required)
        or len(required) != len(set(required))
    ):
        raise ValueError("Optional private story entry requires its owner quest phase")
    return quest, objective if objective is not None else tuple(required)


def policy(configuration):
    selected = configuration.get("topology", {}).get("owned_story_controller")
    if selected is None:
        return None
    if (
        type(selected) is not dict
        or selected.get("schema") != SCHEMA
        or not isinstance(selected.get("id"), str)
        or not selected["id"]
        or not _positive(selected.get("map_id"))
        or type(selected.get("maximum_members")) is not int
        or selected["maximum_members"] != 1
        or not selected.get("provenance")
    ):
        raise ValueError("Invalid reviewed owned story policy")
    from wakfu_server import owned_story_entry_variants

    owned_story_entry_variants.alternatives(selected.get("admission"))
    optional_entry_phase(selected)
    if selected.get("interaction_approach_policy") not in (None, "pinned_native_qv"):
        raise ValueError("Unsupported owned native interaction approach policy")
    if selected.get("npc_public_visit") is not None:
        from wakfu_server import owned_story_npc_entry

        owned_story_npc_entry.public_visit_destination(selected["npc_public_visit"])
    arrival = selected.get("world_ready_transfer")
    if arrival is not None and (
        not isinstance(arrival, dict)
        or arrival.keys() != {"source_route_key", "required_objective"}
        or not isinstance(arrival["source_route_key"], str)
        or not re.fullmatch(
            r"quest-map-[1-9][0-9]*-[1-9][0-9]*-[1-9][0-9]*",
            arrival["source_route_key"],
        )
        or not _positive(arrival["required_objective"])
    ):
        raise ValueError(
            "Owned story ready transfer lacks an exact source route and objective"
        )
    steps = selected.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ValueError("Owned story has no reviewed room steps")
    seen = set()
    for step in steps:
        if (
            type(step) is not dict
            or not {"id", "kind", "reference", "requires", "effects", "evidence"}
            <= set(step)
            <= {
                "id",
                "kind",
                "reference",
                "requires",
                "effects",
                "evidence",
                "criterion",
                "wire_action",
                "deadline_only",
            }
            or "wire_action" in step
            and (
                step["kind"] != "interactive"
                or type(step["wire_action"]) is not int
                or not 0 <= step["wire_action"] < 65536
            )
            or "criterion" in step
            and (
                not isinstance(step["criterion"], str) or not step["criterion"].strip()
            )
            or not isinstance(step["id"], str)
            or not step["id"]
            or step["id"] in seen
            or step["kind"] not in KINDS
            or not _positive(step["reference"])
            or not step["evidence"]
            or not isinstance(step["requires"], list)
            or not set(step["requires"]) <= seen
            or len(set(step["requires"])) != len(step["requires"])
            or not isinstance(step["effects"], list)
        ):
            raise ValueError("Invalid or unordered owned story step")
        if "deadline_only" in step and (
            step["deadline_only"] is not True
            or not any(
                isinstance(effect, dict) and effect.get("kind") == "scenario_event"
                for effect in step["effects"]
            )
        ):
            raise ValueError("Owned story deadline requires an offered presentation")
        for effect in step["effects"]:
            if type(effect) is not dict or effect.get("kind") not in EFFECTS:
                raise ValueError("Unsupported owned story mechanic")
            if effect["kind"] == "scenario_event":
                valid = set(effect) in (
                    {"kind", "scenario", "event"},
                    {"kind", "scenario", "event", "arguments"},
                ) and all(_positive(effect[key]) for key in ("scenario", "event"))
                if "arguments" in effect:
                    valid = (
                        valid
                        and isinstance(effect["arguments"], list)
                        and all(
                            value
                            in ("owner", "source_object", "boss_actor", "boss_trigger")
                            or isinstance(value, str)
                            and re.fullmatch(
                                r"room_actor:[1-9][0-9]*:(?:0|[1-9][0-9]*)", value
                            )
                            is not None
                            or isinstance(value, str)
                            and re.fullmatch(r"story_npc:[1-9][0-9]*", value)
                            is not None
                            or isinstance(value, str)
                            and re.fullmatch(r"story_target:[1-9][0-9]*", value)
                            is not None
                            or isinstance(value, str)
                            and re.fullmatch(r"scene_actor:[a-z][a-z0-9-]*", value)
                            is not None
                            or type(value) is int
                            and value == 0
                            for value in effect["arguments"]
                        )
                    )
            elif effect["kind"] == "element_state":
                # The same declaration drives the native visual and collision;
                # a visual-only door opening is not a supported mechanic.
                valid = (
                    set(effect)
                    == {
                        "kind",
                        "object_id",
                        "state",
                        "visible",
                        "usable",
                        "blocks_movement",
                    }
                    and _positive(effect["object_id"])
                    and type(effect["state"]) is int
                    and 0 <= effect["state"] < 32768
                    and all(
                        type(effect[key]) is bool
                        for key in ("visible", "usable", "blocks_movement")
                    )
                    and (effect["visible"] or not effect["usable"])
                )
            elif effect["kind"] == "context_refresh":
                valid = set(effect) == {"kind"}
            elif effect["kind"] == "native_state":
                valid = (
                    set(effect) == {"kind", "state_id", "active"}
                    and _positive(effect["state_id"])
                    and effect["state_id"] <= 32767
                    and type(effect["active"]) is bool
                )
            elif effect["kind"] == "native_item_gate":
                valid = (
                    set(effect) == {"kind", "reference", "quantity", "consume"}
                    and all(
                        _positive(effect.get(key)) for key in ("reference", "quantity")
                    )
                    and type(effect.get("consume")) is bool
                )
            elif effect["kind"] == "reviewed_item_grant":
                valid = (
                    set(effect) == {"kind", "source_id"}
                    and isinstance(effect["source_id"], str)
                    and bool(effect["source_id"])
                )
            elif effect["kind"] == "native_item_reward":
                valid = (
                    set(effect) == {"kind", "source_id", "effect_reference"}
                    and step["kind"] == "interactive"
                    and _positive(effect["source_id"])
                    and effect["source_id"] == step["reference"]
                    and _positive(effect["effect_reference"])
                )
            elif effect["kind"] == "native_loot":
                valid = set(effect) in (
                    {"kind", "table_id"},
                    {"kind", "table_id", "source_id", "effect_reference"},
                ) and all(_positive(effect.get(key)) for key in set(effect) - {"kind"})
            elif effect["kind"] == "native_transfer":
                valid = set(effect) == {
                    "kind",
                    "source_id",
                    "effect_reference",
                } and all(
                    _positive(effect[key]) for key in ("source_id", "effect_reference")
                )
            elif effect["kind"] == "scene_position":
                valid = (
                    set(effect) == {"kind", "scenario", "event", "position"}
                    and _positive(effect["scenario"])
                    and _positive(effect["event"])
                    and isinstance(effect["position"], list)
                    and len(effect["position"]) == 3
                    and all(type(value) is int for value in effect["position"])
                )
            elif effect["kind"] == "reviewed_npc_position":
                valid = (
                    set(effect) == {"kind", "reference", "quest_id", "position"}
                    and step["kind"] == "npc_spoken"
                    and effect["reference"] == step["reference"]
                    and _positive(effect["quest_id"])
                    and isinstance(effect["position"], list)
                    and len(effect["position"]) == 3
                    and all(type(value) is int for value in effect["position"])
                )
            elif effect["kind"] == "stage_position":
                valid = (
                    set(effect) == {"kind", "event", "position"}
                    and _positive(effect["event"])
                    and isinstance(effect["position"], list)
                    and len(effect["position"]) == 3
                    and all(type(value) is int for value in effect["position"])
                )
            else:
                valid = set(effect) == {"kind", "quest_id", "objective_id"} and all(
                    _positive(effect[key]) for key in ("quest_id", "objective_id")
                )
            if not valid:
                raise ValueError("Owned story mechanic lacks its native identity")
        seen.add(step["id"])
    if "resume_objectives" in selected:
        from wakfu_server.owned_story_resume import declaration

        declaration(selected)
    recovery = selected.get("recoverable_native_loot", [])
    qualified = {
        step["reference"]
        for step in steps
        if step["kind"] == "interactive"
        and any(
            effect["kind"] == "native_loot"
            and effect.get("source_id") == step["reference"]
            for effect in step["effects"]
        )
    }
    if (
        not isinstance(recovery, list)
        or any(not _positive(source) for source in recovery)
        or len(set(recovery)) != len(recovery)
        or not set(recovery) <= qualified
    ):
        raise ValueError(
            "Recoverable story loot lacks source-qualified native pickup steps"
        )
    sources = selected.get("native_sources")
    if sources is not None:
        from pathlib import Path

        if (
            type(sources) is not dict
            or set(sources) != {"path", "sha256"}
            or not isinstance(sources["path"], str)
            or Path(sources["path"]).name != sources["path"]
            or not sources["path"].endswith(".json")
            or not isinstance(sources["sha256"], str)
            or len(sources["sha256"]) != 64
            or any(c not in "0123456789abcdef" for c in sources["sha256"])
        ):
            raise ValueError("Invalid pinned owned story native sources")
    from wakfu_server import owned_story_auto_start

    owned_story_auto_start.declaration(selected)
    if selected.get("generic_transfers") is not None:
        from wakfu_server import owned_story_generic_transfer

        owned_story_generic_transfer.declarations(selected)
    if selected.get("emote_triggers") is not None:
        from wakfu_server import owned_story_emotes

        owned_story_emotes.triggers(selected)
    lesson = selected.get("entry_emote_lesson")
    if lesson is not None and (
        not isinstance(lesson, list)
        or not lesson
        or not all(_positive(quest) for quest in lesson)
        or len(set(lesson)) != len(lesson)
        or not selected.get("emote_triggers")
    ):
        raise ValueError(
            "Owned story emote lesson requires explicit quests and triggers"
        )
    initial = selected.get("initial_elements", [])
    if (
        not isinstance(initial, list)
        or any(
            type(effect) is not dict
            or effect.get("kind") != "element_state"
            or set(effect)
            != {"kind", "object_id", "state", "visible", "usable", "blocks_movement"}
            or not _positive(effect["object_id"])
            or type(effect["state"]) is not int
            or not 0 <= effect["state"] < 32768
            or any(
                type(effect[key]) is not bool
                for key in ("visible", "usable", "blocks_movement")
            )
            or effect["usable"]
            and not effect["visible"]
            for effect in initial
        )
        or len({effect["object_id"] for effect in initial}) != len(initial)
    ):
        raise ValueError("Invalid initial owned story element projection")
    transfers = selected.get("native_transfers", [])
    if (
        not isinstance(transfers, list)
        or any(
            type(row) is not dict
            or not {"source_id", "effect_reference", "requires"} <= set(row)
            or set(row) - {"source_id", "effect_reference", "requires", "wire_action"}
            or type(row.get("wire_action", 0)) is not int
            or not 0 <= row.get("wire_action", 0) <= 65535
            or not _positive(row["source_id"])
            or not _positive(row["effect_reference"])
            or not isinstance(row["requires"], list)
            or not set(row["requires"]) <= seen
            for row in transfers
        )
        or len({row["source_id"] for row in transfers}) != len(transfers)
    ):
        raise ValueError("Invalid reviewed native story transfers")
    if selected.get("native_links") is not None:
        from wakfu_server import owned_story_native_links

        owned_story_native_links.declarations(selected)
    if selected.get("trap_cycle") is not None:
        from wakfu_server import owned_story_traps

        trap = owned_story_traps.policy(selected["trap_cycle"])
        if trap["map_id"] != selected["map_id"] or not set(trap["requires"]) <= seen:
            raise ValueError("Owned trap cycle differs from the declared story graph")
    if selected.get("optional_companion") is not None:
        from wakfu_server import owned_companion_rescue

        owned_companion_rescue.policy(selected)
    if selected.get("terminal_returns") is not None:
        from wakfu_server import owned_story_terminal_returns

        owned_story_terminal_returns.policy(selected)
    from wakfu_server import owned_story_defeat_qualification

    owned_story_defeat_qualification.policy(selected)
    from wakfu_server import owned_story_capture_qualification

    owned_story_capture_qualification.policy(selected)
    from wakfu_server import owned_story_victory_qualification

    owned_story_victory_qualification.policy(selected)
    return selected


# The original private visit omitted the first grille. Project its native
# interaction without changing the controller digest on existing receipts.
def _prison_grille(selected):
    return (
        selected.get("id") == "whisper-prison-1299"
        and selected.get("map_id") == 1299
        and _digest(selected)
        == "560255c7a6229138074fb23c5c9e963e78446828c256f57a7381b35fb4e2f4b3"
    )


def effective_steps(selected):
    if not _prison_grille(selected):
        return selected["steps"]
    return (
        *selected["steps"],
        dict(
            id="prison-entrance-open",
            kind="interactive",
            reference=16460,
            wire_action=0,
            requires=["prison-arrival"],
            effects=[
                dict(
                    kind="element_state",
                    **_element_state(16460, 0, False, False, False),
                )
            ],
        ),
    )


def plan(selected, completed, *, kind, reference, wire_action=None):
    """Plan one authentic fact; duplicates and unavailable steps have no effect."""
    if not isinstance(completed, (set, frozenset)):
        raise ValueError("Owned story progress must be a durable receipt set")
    steps = effective_steps(selected)
    declared = {row["id"] for row in steps}
    if not completed <= declared:
        raise ValueError("Owned story receipt belongs to another profile")
    candidates = [
        row
        for row in steps
        if row["kind"] == kind
        and row["reference"] == reference
        and ("wire_action" not in row or row["wire_action"] == wire_action)
        and row["id"] not in completed
        and set(row["requires"]) <= completed
    ]
    if len(candidates) > 1:
        raise ValueError("Ambiguous owned story producer")
    return None if not candidates else deepcopy(candidates[0])


def presentation_state(selected, completed):
    """Restore only durable element state, never replay a cinematic or a reward."""
    result = {
        effect["object_id"]: _presentation_effect(selected, None, deepcopy(effect))
        for effect in selected.get("initial_elements", ())
    }
    if _prison_grille(selected):
        result[16460] = _element_state(16460, 1, True, True, True)
    for step in effective_steps(selected):
        if step["id"] in completed:
            for effect in step["effects"]:
                if effect["kind"] == "element_state":
                    result[effect["object_id"]] = _presentation_effect(
                        selected, step["id"], deepcopy(effect)
                    )
    if _temple_projection_enabled(selected):
        result[23403] = _temple_artifact_gate("room2-victory" in completed)
    return tuple(result.values())


def _temple_projection_enabled(selected):
    # Single-effect projections carry a synthetic step and must never reset the
    # other objects in a run.
    return selected.get("id") == "astrub-temple-887" and any(
        step["id"] == "room2-victory" for step in selected["steps"]
    )


def _temple_artifact_gate(opened):
    return dict(
        kind="element_state",
        object_id=23403,
        state=2 if opened else 1,
        visible=True,
        usable=False,
        blocks_movement=not opened,
    )


def _presentation_effect(selected, step_id, effect):
    # Keep the correction outside the immutable run/receipt digest.
    if effect["kind"] != "element_state":
        return effect
    overrides = _STORY_ELEMENT_OVERRIDES.get(
        (selected.get("id"), step_id, effect["object_id"])
    )
    return effect if overrides is None else dict(effect, **overrides)


def _key(selected, instance, suffix):
    return f'owned-story:{selected["id"]}:{instance}:{suffix}'


def _scope(db, store, character, *, check_position=True, lock=True):
    if not _positive(character.get("instance_id")):
        raise ValueError("Owned story requires a private instance")
    row = db.execute(
        "SELECT i.context_route_key,i.context_policy_version,i.start_map_id "
        "FROM dungeon_instances i JOIN dungeon_instance_members m USING(instance_id) "
        "WHERE i.instance_id=%s AND m.character_id=%s AND m.status='active' "
        + ("FOR UPDATE OF i,m" if lock else ""),
        (character["instance_id"], character["id"]),
    ).fetchone()
    if row is None:
        raise ValueError("Missing owned story membership")
    members = db.execute(
        "SELECT character_id FROM dungeon_instance_members WHERE instance_id=%s "
        "AND status='active' ORDER BY character_id " + ("FOR UPDATE" if lock else ""),
        (character["instance_id"],),
    ).fetchall()
    if members != [dict(character_id=character["id"])]:
        raise ValueError("Owned story requires its one original owner")
    from wakfu_server import dungeon_runtime_config

    configuration = dungeon_runtime_config.pinned_configuration(
        db, row["context_route_key"], row["context_policy_version"]
    )
    selected = policy(configuration)
    if (
        selected is None
        or character["map_id"] != selected["map_id"]
        or selected["map_id"] != row["start_map_id"]
    ):
        raise ValueError("Owned story differs from its pinned native map")
    current = (
        store.character(character["account_id"], character["id"], db)
        if check_position
        else db.execute(
            "SELECT map_id,instance_id FROM characters WHERE id=%s AND account_id=%s",
            (character["id"], character["account_id"]),
        ).fetchone()
    )
    if current is None:
        raise ValueError("Owned story owner no longer exists")
    keys = (
        ("map_id", "instance_id", "x", "y", "z")
        if check_position
        else ("map_id", "instance_id")
    )
    if any(current[key] != character[key] for key in keys):
        raise ValueError("Owned story position changed during its action")
    prefix = _key(selected, character["instance_id"], "")
    rows = db.execute(
        "SELECT event_key,payload FROM character_achievement_events "
        "WHERE character_id=%s AND left(event_key,%s)=%s",
        (character["id"], len(prefix), prefix),
    ).fetchall()
    completed = set()
    profile_digest = _digest(selected)
    for receipt in rows:
        data = receipt["payload"]
        if (
            data.get("schema") != SCHEMA
            or data.get("profile_sha256") != profile_digest
            or data.get("owner") != character["id"]
            or data.get("instance_id") != character["instance_id"]
        ):
            raise ValueError("Owned story receipt conflicts with its frozen profile")
        completed.add(data["step"])
    if "resume_objectives" in selected:
        from wakfu_server.owned_story_resume import earned_steps

        completed.update(earned_steps(db, selected, character["id"]))
    return selected, completed


def _settle(
    db,
    store,
    character,
    selected,
    completed,
    *,
    kind,
    reference,
    evidence,
    apply_effects,
    publish_hint=True,
):
    step = plan(
        selected,
        completed,
        kind=kind,
        reference=reference,
        wire_action=evidence.get("action") if kind == "interactive" else None,
    )
    if step is None:
        return dict(applied=False, packets=[], step=None)
    criterion = step.get("criterion")
    if criterion is not None:
        from wakfu_server.owned_story_mechanics import allowed

        if not allowed(db, store, character, criterion):
            if kind == "npc_spoken":
                raise ValueError("The requirements for this story choice are not met")
            return dict(applied=False, packets=[], step=None)
    if not callable(apply_effects):
        raise ValueError("Owned story needs its native mechanic adapters")
    known_actors = None
    # In-place exploration milestones can unlock dialogue without reloading
    # the scene. Only take a snapshot if a speaker depends on this step.
    if kind in (
        "world_ready",
        "emote_performed",
        "zone_trigger",
        "trial_success",
        "scenario_complete",
    ) and not any(effect["kind"] == "context_refresh" for effect in step["effects"]):
        from wakfu_server import owned_story_npcs

        known_actors = owned_story_npcs.actors_before_ready(
            db, store, character, selected, step["id"]
        )
    # Apply before recording; the enclosing transaction rolls both back on any
    # reward, collision, position, or presentation-adapter failure.
    applied = apply_effects(
        db,
        store,
        character,
        [
            _presentation_effect(selected, step["id"], effect)
            for effect in step["effects"]
        ],
    )
    skipped_scenes = set(getattr(applied, "skipped_scenes", ()))
    packets = list(applied)
    receipt = dict(
        schema=SCHEMA,
        profile_sha256=_digest(selected),
        owner=character["id"],
        instance_id=character["instance_id"],
        step=step["id"],
        evidence=evidence,
        presentation_suppressed=bool(
            getattr(applied, "suppressed_presentations", False)
        ),
        presentation_delivered=bool(getattr(applied, "presentation_delivered", False)),
        refresh_context=bool(getattr(applied, "refresh_context", False)),
        created_ms=int(store.now().timestamp() * 1000),
    )
    if not storage.record_event(
        db,
        character["id"],
        _key(selected, character["instance_id"], step["id"]),
        receipt,
    ):
        raise ValueError("Owned story step receipt raced its native mechanics")
    # The first bootstrap precedes this receipt. A context refresh supplies
    # its own full roster, otherwise publish only newly visible identities.
    if kind == "scenario_complete" and not receipt["refresh_context"]:
        # A cinematic can unlock an encounter without unlocking a speaker.
        from wakfu_server import owned_story_admission

        packets.extend(
            owned_story_admission.retire_scene_actors(
                character, selected, completed, step["id"]
            )
        )
    if known_actors is not None and not receipt["refresh_context"]:
        packets.extend(
            owned_story_npcs.spawn_packets(
                db,
                store,
                character,
                context_bootstrap=True,
                known_actor_ids=known_actors,
            )
        )
    before = _additional_element_states(selected, completed)
    after = _additional_element_states(selected, completed | {step["id"]})
    changes = [
        effect for object_id, effect in after.items() if effect != before.get(object_id)
    ]
    packets.extend(_element_packets(selected["map_id"], changes))
    hint = progression_hint(selected, step["id"]) if publish_hint else None
    if hint is not None:
        packets.append(hint)
    if skipped_scenes:
        from wakfu_server.owned_story_mechanics import sources

        native = sources(selected)
        completed = set(completed) | {step["id"]}
        for event in skipped_scenes:
            callback = native["scenes"][str(event)]["callback"]
            followup = plan(
                selected, completed, kind="scenario_complete", reference=callback
            )
            if followup is None or step["id"] not in followup["requires"]:
                raise ValueError(
                    "Skipped native scene lacks its mechanical continuation"
                )
            outcome = _settle(
                db,
                store,
                character,
                selected,
                completed,
                kind="scenario_complete",
                reference=callback,
                evidence=dict(skipped_presentation=event, source_step=step["id"]),
                apply_effects=apply_effects,
            )
            packets.extend(outcome["packets"])
            completed.add(followup["id"])
    if selected.get("terminal_returns") and any(op == 13613 for op, _ in packets):
        from wakfu_server.owned_story_terminal_returns import step_return_ready
        from wakfu_server.dungeon_transition_delivery import transition_quest_packets

        # The step publishes before the next poll performs its automatic exit.
        # That exit's absolute XP already includes this committed reward.
        if step_return_ready(selected["terminal_returns"], completed | {step["id"]}):
            packets = transition_quest_packets(packets)
    return dict(applied=True, packets=packets, step=step["id"])


def _teach_entry_emotes(db, store, character, selected, entry, state):
    lesson = selected.get("entry_emote_lesson", ())
    if not lesson or not set(lesson).intersection(state["running"]):
        return []
    if not set(lesson).issubset(entry.get("phase_quests", ())):
        raise ValueError(
            "Owned story emote lesson differs from its authenticated phases"
        )
    from wakfu_server import emotes
    from wakfu_server.achievements import rewards

    missing = sorted(
        {row["reference"] for row in selected["emote_triggers"]}
        - set(emotes.allowed_ids(db, character["account_id"]))
    )
    if not missing:
        return []
    defaults = db.execute(
        "SELECT emote_id FROM native_emote_definitions "
        "WHERE unlock_default AND emote_id=ANY(%s)",
        (missing,),
    ).fetchall()
    if {row["emote_id"] for row in defaults} != set(missing):
        raise ValueError("Owned story lesson may teach only native default gestures")
    packets = []
    for reference in missing:
        packets.extend(
            rewards.grant(db, store, character, {"aeV": 3, "ckl": [reference]})
        )
    return packets


def initialize(db, session, resolved, *, store):
    """Qualify native admission inside the existing owned entry transaction."""
    from wakfu_server import dungeon_runtime_config, dungeon_instances, companions
    from wakfu_server.achievements import owned_quest_encounters

    key = dungeon_instances.canonical_context_key(resolved["route"])
    configuration = dungeon_runtime_config.pinned_configuration(
        db, key, session["context_policy_version"]
    )
    selected = policy(configuration)
    if selected is None:
        return
    members = list(session["members"])
    if len(members) != 1 or companions.controlled_count(db, members):
        raise ValueError("Owned story requires a single character without company")
    owner = members[0]
    row = db.execute(
        "SELECT id,account_id FROM characters WHERE id=%s", (owner,)
    ).fetchone()
    if row is None:
        raise ValueError("Owned story owner no longer exists")
    character = store.character(row["account_id"], owner, db)
    _scope(db, store, character)
    state = storage.load_locked(db, owner)
    from wakfu_server import owned_companion_rescue

    from wakfu_server import owned_story_entry_variants

    admission = selected["admission"]
    entry = configuration.get("route", {}).get("native_generic_entry", {})
    packets = _teach_entry_emotes(db, store, character, selected, entry, state)
    variant = owned_story_entry_variants.running_variant(admission, state)
    from wakfu_server import owned_xelorium_rescue_choice

    hint = owned_xelorium_rescue_choice.arrival_hint(selected, variant, state)
    if hint is not None:
        packets.append(hint)
    elif variant is not None and variant["objective_id"] is not None:
        packets.extend(
            owned_quest_encounters._advance(
                db,
                store,
                character,
                dict(quest_id=variant["quest_id"]),
                variant["objective_id"],
                f'owned-story-entry:{session["instance_id"]}:{variant["quest_id"]}',
                dict(instance_id=session["instance_id"], route_key=key),
            )
        )
    if packets:
        session.setdefault("entry_mission_packets", []).extend(packets)
    # Physical content admission is independent of whether its story is assigned.
    # Optional rescue remains a story offer and requires genuine main progress.
    state = storage.load_locked(db, owner)
    if owned_story_entry_variants.admitted(admission, state):
        owned_companion_rescue.admit(db, store, character, selected)
    session["owned_story_controller"] = dict(owner=owner, policy=selected["id"])


def _native_diagonal_approach(db, character, selected, completed, native):
    """Honor an original QV diagonal on the owner's actual exploration floor."""
    from wakfu_server import dungeon_runtime, owned_story_mechanics
    from wakfu_server.combat_geometry import prepare_geometry
    from wakfu_server.combat_sn_path import NativeSnColumns
    from wakfu_server.native_interaction_approaches import native_interaction_approaches

    position = tuple(character[key] for key in "xyz")
    target = tuple(int(native[key]) for key in "xyz")
    if (
        abs(position[0] - target[0]) != 1
        or abs(position[1] - target[1]) != 1
        or abs(position[2] - target[2]) > 1
        or not any(
            step["kind"] == "interactive" and step["reference"] == native["id"]
            for step in selected["steps"]
        )
    ):
        return False
    sources = owned_story_mechanics.sources(selected)
    if not any(row["id"] == native["id"] for row in sources["objects"]):
        return False
    payload = bytes.fromhex(native["payload_hex"])
    if len(payload) < 33:
        return False
    _, configuration = dungeon_runtime.configuration_for_instance(
        db, character["instance_id"]
    )
    geometry = prepare_geometry(configuration["topology"]["exploration_geometry"])
    columns = NativeSnColumns.from_published(character["map_id"])
    if position not in native_interaction_approaches(
        geometry,
        target,
        direction=payload[30],
        approach_mask=struct.unpack_from(">H", payload, 31)[0],
        physical_columns=columns,
        center_allowed=False,
    ):
        return False
    # Solid scenery may have no walkable center. At least one flank must
    # connect to this precise floor without crossing a closed story door.
    blocked = collision_projection(selected, completed, columns=columns)["blocked"]
    return position not in blocked and any(
        flank not in blocked and (position, flank) in geometry.edges
        for flank in (
            (target[0], position[1], position[2]),
            (position[0], target[1], position[2]),
        )
    )


def interact(
    db, store, character, body, *, apply_effects, inspect_only=False, transfer=False
):
    """Observe one authenticated native object action, never arbitrary IDs."""
    if not isinstance(body, bytes) or len(body) != 12:
        raise ValueError("Malformed owned story interaction")
    object_id, action, parameter = struct.unpack(">qHH", body)
    if parameter != 0:
        raise ValueError("Unsupported owned story native action")
    return _native_action(
        db,
        store,
        character,
        object_id,
        action,
        apply_effects=apply_effects,
        inspect_only=inspect_only,
        transfer=transfer,
    )


# These ENV doors have no attached view to click. Only a stop on the
# entrance side of an authored center door can substitute for native OPEN.
_PASSAGE_APPROACHES = {
    "nations-mechamummy-palace-1084": {
        (6, -27, -23): 26829,
        (29, -32, -43): 26830,
        (29, -62, -65): 26831,
    },
    "nations-sufokia-temple-1095": {
        (-21, 0, 0): 27265,
        (-46, 0, 0): 27274,
    },
}


def on_passage_arrival(db, store, character, selected, completed, path):
    from wakfu_server import owned_story_mechanics

    approaches = _PASSAGE_APPROACHES.get(selected["id"])
    if not approaches or len(path) < 2 or path[-1] == path[-2]:
        return None
    position = tuple(character[k] for k in "xyz")
    object_id = approaches.get(position)
    if object_id is None or path[-1] != position:
        return None
    if not any(
        row["object_id"] == object_id and row["usable"] and row["blocks_movement"]
        for row in presentation_state(selected, completed)
    ) or not owned_story_mechanics.is_story_door(selected, object_id):
        return None
    return _native_action(
        db,
        store,
        character,
        object_id,
        17,
        apply_effects=owned_story_mechanics.executor(selected),
        approach=position,
    )


def _native_action(
    db,
    store,
    character,
    object_id,
    action,
    *,
    apply_effects,
    inspect_only=False,
    transfer=False,
    approach=None,
):
    from wakfu_server import world_static

    selected, completed = _scope(db, store, character)
    if object_id == 16460 and _prison_grille(selected):
        if tuple(character[k] for k in "xyz") not in ((-2, 0, 0), (-4, 0, 0)):
            raise ValueError("Stand beside the prison entrance to open it.")
    steps = effective_steps(selected)
    wire_choices = {
        step["wire_action"]
        for step in steps
        if step["kind"] == "interactive"
        and step["reference"] == object_id
        and "wire_action" in step
    }
    if wire_choices and action not in wire_choices:
        raise ValueError("Unsupported owned story native action")
    from wakfu_server import owned_story_generic_transfer

    transfers = (
        owned_story_generic_transfer.declarations(selected)
        if selected.get("generic_transfers")
        else ()
    )
    declared_transfer = next(
        (
            row
            for row in transfers
            if transfer
            and row["source_id"] == object_id
            and row.get("wire_action", 0) == action
        ),
        None,
    )
    if (
        action not in (0, 17)
        and action not in wire_choices
        and declared_transfer is None
    ):
        raise ValueError("Unsupported owned story native action")
    native = next(
        (
            row
            for row in world_static.objects(character["map_id"])
            if row["id"] == object_id
        ),
        None,
    )
    # Literal doors use the client's OPEN action, while GenericIE uses action 0.
    # A door may only be opened by its declared story step.
    if native is not None and native.get("type") == "Door":
        from wakfu_server import owned_story_mechanics

        if action != 17 or not owned_story_mechanics.is_story_door(selected, object_id):
            raise ValueError("Unsupported owned story native door action")
    elif action != 0 and action not in wire_choices and declared_transfer is None:
        raise ValueError("Unsupported owned story native action")
    nearby = (
        native is not None
        and native.get("type") in ("GenericActivableInteractiveElement", "Door")
        and abs(character["z"] - native["z"]) <= 1
        and abs(character["x"] - native["x"]) + abs(character["y"] - native["y"]) <= 1
    )
    if (
        native is not None
        and native.get("type") == "GenericActivableInteractiveElement"
        and selected.get("interaction_approach_policy") == "pinned_native_qv"
    ):
        from wakfu_server import owned_story_mechanics, owned_story_generic_entry

        declared = (
            owned_story_mechanics.sources(selected)
            .get("interaction_approaches", {})
            .get(str(object_id))
        )
        if declared is not None:
            nearby = tuple(
                character[k] for k in ("x", "y", "z")
            ) in owned_story_generic_entry.validate_approaches(native, declared)
    elif (
        not nearby
        and native is not None
        and native.get("type") == "GenericActivableInteractiveElement"
        and action == 0
        and declared_transfer is None
    ):
        nearby = _native_diagonal_approach(db, character, selected, completed, native)
    if not nearby:
        raise ValueError("Owned story object is outside its native interaction range")
    pending = plan(
        selected, completed, kind="interactive", reference=object_id, wire_action=action
    )
    if (
        pending is None
        and wire_choices
        and not any(
            step["id"] in completed
            and step["kind"] == "interactive"
            and step["reference"] == object_id
            and step.get("wire_action") == action
            for step in steps
        )
    ):
        raise ValueError("Complete the required story phase before using this action")
    if pending is not None:
        handoffs = {row.get("handoff_step") for row in transfers}
        if pending["id"] in handoffs and (
            declared_transfer is None
            or declared_transfer.get("handoff_step") != pending["id"]
        ):
            raise ValueError("Owned story handoff needs its exact native travel action")
    if (
        declared_transfer is not None
        and "handoff_step" in declared_transfer
        and (pending is None or pending["id"] != declared_transfer["handoff_step"])
    ):
        raise ValueError("Owned story transfer is waiting for its exact handoff")
    if inspect_only:
        return dict(selected=selected, completed=completed, native=native, step=pending)
    gate_step = pending or next(
        (
            step
            for step in steps
            if step["kind"] == "interactive" and step["reference"] == object_id
        ),
        None,
    )
    if gate_step is not None:
        from wakfu_server import owned_story_item_gates

        failure = owned_story_item_gates.failure_packets(
            store, character, selected, gate_step["effects"]
        )
        if failure is not None:
            return dict(applied=False, packets=failure, step=None)
    evidence = dict(object_id=object_id, action=action, parameter=0)
    if approach is not None:
        evidence["approach"] = list(approach)
    return _settle(
        db,
        store,
        character,
        selected,
        completed,
        kind="interactive",
        reference=object_id,
        evidence=evidence,
        apply_effects=apply_effects,
    )


def is_zone_source(selected, source):
    """Recognize the native trigger type and explicitly reviewed position triggers."""
    return source["type"] == "ZoneTrigger" or (
        source["type"] == "PositionTrigger"
        and any(
            step["kind"] == "zone_trigger" and step["reference"] == source["id"]
            for step in selected["steps"]
        )
    )


def _zone_cell(selected, completed, native, position, path):
    from wakfu_server import native_interactive_activation

    allowed = set(map(tuple, native_interactive_activation.decode(native)))
    if position in allowed:
        return position
    # Only an actual entry during a validated walk may start a scene in transit.
    # Position triggers, rewards and object changes still require a stop.
    if native["type"] != "ZoneTrigger" or len(path) < 3 or path[-1] != position:
        return None
    crossed = next(
        (
            cell
            for prev, cell in zip(path, path[1:])
            if prev not in allowed and cell in allowed
        ),
        None,
    )
    if crossed is None:
        return None
    step = plan(selected, completed, kind="zone_trigger", reference=native["id"])
    if (
        step
        and step["effects"]
        and all(effect["kind"] == "scenario_event" for effect in step["effects"])
    ):
        return crossed
    return None


def movement_zone(selected, completed, objects, path):
    """Preserve endpoint priority, otherwise use the first eligible scene crossed."""
    first = len(path)
    source = None
    for row in objects:
        if not is_zone_source(selected, row):
            continue
        cell = _zone_cell(selected, completed, row, path[-1], path)
        if cell == path[-1]:
            return row["id"]
        if cell is not None and (index := path.index(cell, 1)) < first:
            first, source = index, row["id"]
    return source


def on_zone_trigger(
    db, store, character, object_id, *, apply_effects, accepted_path=()
):
    """Recheck the native footprint against the committed walk before settlement."""
    from wakfu_server import world_static

    selected, completed = _scope(db, store, character)
    native = next(
        (
            row
            for row in world_static.objects(character["map_id"])
            if row["id"] == object_id and is_zone_source(selected, row)
        ),
        None,
    )
    position = tuple(character[k] for k in ("x", "y", "z"))
    cell = (
        None
        if native is None
        else _zone_cell(selected, completed, native, position, accepted_path)
    )
    if cell is None:
        raise ValueError("Owned story trigger lacks its actual native arrival")
    evidence = dict(object_id=object_id, position=list(cell))
    if cell != position:
        evidence["endpoint"] = list(position)
    return _settle(
        db,
        store,
        character,
        selected,
        completed,
        kind="zone_trigger",
        reference=object_id,
        evidence=evidence,
        apply_effects=apply_effects,
    )


def on_scene_complete(db, store, character, body, *, pending_step, apply_effects):
    """A client may acknowledge only its explicitly offered current scene."""
    if not isinstance(body, bytes) or len(body) != 4:
        raise ValueError("Malformed owned story scene completion")
    event = struct.unpack(">i", body)[0]
    selected, completed = _scope(db, store, character)
    step = plan(selected, completed, kind="scenario_complete", reference=event)
    if step is None or pending_step != (character["instance_id"], step["id"]):
        raise ValueError("Owned story scene completion is not pending")
    offered = [
        row
        for row in selected["steps"]
        if row["id"] in step["requires"]
        and row["id"] in completed
        and any(effect["kind"] == "scenario_event" for effect in row["effects"])
    ]
    if not offered:
        raise ValueError("Owned story scene was never offered")
    if any(row.get("deadline_only", False) for row in offered):
        pending = pending_scene(db, store, character, selected, completed)
        if pending is None or int(store.now().timestamp() * 1000) < pending["due_ms"]:
            raise ValueError("The story scene has not finished")
    outcome = _settle(
        db,
        store,
        character,
        selected,
        completed,
        kind="scenario_complete",
        reference=event,
        evidence=dict(callback=event, offered_steps=[row["id"] for row in offered]),
        apply_effects=apply_effects,
    )
    # scenario/2280.lua moves the leader before ulluEnd. Reconcile the
    # original landing in the same transaction as 7403. Skipped presentations
    # settle directly in _settle and never execute this movement.
    if (
        outcome["step"] == "present-ullu-scene-seen"
        and selected["id"] == "zinit-vessel-1121"
        and selected["map_id"] == 1121
        and event == 18757
        and any(
            effect["kind"] == "scenario_event"
            and (effect["scenario"], effect["event"]) == (2280, 18757)
            for source in offered
            for effect in source["effects"]
        )
        and not any(effect["kind"] == "scene_position" for effect in step["effects"])
    ):
        from wakfu_server.owned_story_mechanics import move

        outcome["packets"].append(move(db, character, (-11, -231, 0)))
    return outcome


def on_room_victory(db, store, character, fight, original_monsters, *, apply_effects):
    """Observe the actual durable encounter, never a cinematic's claimed win."""
    from wakfu_server import dungeon_runtime_config
    from wakfu_server.achievements import owned_quest_encounters

    if fight.phase != "finished" or type(fight.winner) is not int:
        raise ValueError("Owned story requires an actually finished battle")
    selected, completed = _scope(db, store, character)
    row = db.execute(
        "SELECT e.*,i.context_route_key,i.context_policy_version FROM dungeon_room_encounters e "
        "JOIN dungeon_instances i USING(instance_id) JOIN combat_fights f ON f.id=e.fight_id "
        "JOIN combat_fight_participants p ON p.fight_id=e.fight_id "
        "WHERE e.fight_id=%s AND e.instance_id=%s AND e.encounter_scope='main' "
        "AND e.status='victory' AND f.status='finished' AND p.character_id=%s "
        "AND p.account_id=%s AND p.team=e.player_team AND e.player_team=%s",
        (
            fight.id,
            character["instance_id"],
            character["id"],
            character["account_id"],
            fight.winner,
        ),
    ).fetchone()
    if row is not None and row["result"].get("qualified") is False:
        return dict(applied=False, packets=[], step=None)
    if row is None or row["result"].get("victory") is not True:
        raise ValueError("Owned story lacks its settled original encounter")
    configuration = dungeon_runtime_config.pinned_configuration(
        db, row["context_route_key"], row["context_policy_version"]
    )
    rooms = [
        room
        for room in configuration["compiled_plan"]["rooms"]
        if room["order"] == row["room_order"]
    ]
    if len(rooms) != 1:
        raise ValueError("Owned story room differs from its frozen formation")
    roster = dict(
        roster=[
            dict(reference=monster["ref_id"], count=monster["count"])
            for monster in rooms[0]["monsters"]
        ]
    )
    spawned = db.execute(
        "SELECT g.members,g.status,r.asset_map_id FROM dungeon_room_spawn_receipts r "
        "JOIN combat_groups g ON g.map_id=r.asset_map_id AND g.instance_id=r.instance_id AND g.group_id=r.group_id "
        "WHERE r.instance_id=%s AND r.room_order=%s",
        (character["instance_id"], row["room_order"]),
    ).fetchone()
    identities = {(m["id"], m["ref"]) for m in original_monsters}
    actual_deaths = {
        event.get("actor_id") for event in fight.events if event.get("kind") == "death"
    }
    from wakfu_server.combat_scene_box_goals import qualified_result

    board_victory = qualified_result(fight, original_monsters)
    from wakfu_server.combat_scene_ball_goals import qualified_result as ball_result

    ball_victory = ball_result(fight, original_monsters)
    if (getattr(fight, "native_encounter_scene", None) or {}).get("descriptor", {}).get(
        "ball_goals"
    ) is not None and not ball_victory:
        raise ValueError("Owned ball victory lacks its native touchdown")
    board_victory = board_victory or ball_victory
    if getattr(fight, "native_dj_dance", None) is not None:
        from wakfu_server.combat_native_dj_dance import qualified_win

        board_victory = board_victory or qualified_win(fight, original_monsters)
    if (getattr(fight, "native_encounter_scene", None) or {}).get("descriptor", {}).get(
        "native_movement_escape"
    ) is not None:
        from wakfu_server.combat_scene_movement_escape import outcome_qualified

        if not outcome_qualified(fight):
            raise ValueError(
                "Owned escape victory lacks its committed native departure"
            )
        board_victory = True
    from wakfu_server.combat_test_commands import administrative_victory

    operator_victory = administrative_victory(
        fight,
        account_id=character["account_id"],
        character_id=character["id"],
    )
    if (
        spawned is None
        or spawned["status"] != "defeated"
        or spawned["asset_map_id"] != selected["map_id"]
        or identities != {(m["id"], m["ref"]) for m in spawned["members"]}
        or len(identities) != len(original_monsters)
        or (
            not board_victory
            and not operator_victory
            and not {m["id"] for m in original_monsters} <= actual_deaths
        )
        or (
            not board_victory
            and not owned_quest_encounters.qualified_roster(
                fight, original_monsters, roster
            )
        )
    ):
        raise ValueError(
            "Owned story victory has no original defeated native formation"
        )
    from wakfu_server import owned_story_capture_qualification

    if not owned_story_capture_qualification.qualified(
        selected, fight, character["id"], original_monsters, row["room_order"]
    ):
        return dict(applied=False, packets=[], step=None)
    from wakfu_server import owned_story_victory_qualification

    if not owned_story_victory_qualification.qualified(
        selected, fight, character["id"], original_monsters, row["room_order"]
    ):
        return dict(applied=False, packets=[], step=None)
    outcome = _settle(
        db,
        store,
        character,
        selected,
        completed,
        kind="room_victory",
        reference=row["room_order"],
        evidence=dict(
            fight_id=fight.id,
            room_order=row["room_order"],
            original_actor_ids=sorted(m["id"] for m in original_monsters),
        ),
        apply_effects=apply_effects,
    )
    from wakfu_server import owned_story_dynamic_pickups, owned_story_mechanics

    if outcome["applied"] and owned_story_mechanics.sources(selected).get(
        "reviewed_dynamic_pickups"
    ):
        current = store.character(character["account_id"], character["id"], db)
        outcome["packets"].extend(
            owned_story_dynamic_pickups.packets(db, store, current)
        )
    return outcome


_FACTORY_FLOOR_VISITS = (
    "nations-brakmar-factory-floor-1080",
    "nations-brakmar-factory-return-1080",
)

# The original keys trigger scenario events without changing the solid
# interactive in the passage. Keep the initial pose until the receipt exists.
_KEYED_PASSAGES = {
    ("wild-temple-718", 718): {
        20662: "air-prison-opened",
        20681: "artifact-passage-opened",
    },
}
_TEMPLE_FIRE_TOTEMS = (20698, 20699, 20664, 20700)

# These installed grilles have no opening effect of their own. The east
# corridor leads to the bow. The west corridor leads to the second checkpoint.
_STORY_GRILLES = {
    # The five entrance doors span the full width of the corridor. After
    # Flex's first victory, the owner must reach the second room on foot.
    ("ereboria-5057-flex-lab-1383", 1383): {
        source: "lab-flex-stage-1-settled" for source in range(33792, 33797)
    },
    # The Enurado extraction corridor crosses a passive strip and a Door
    # strip. Both belong to this visit, independent of the later shortcut.
    ("enurado-voyager-chest-855", 855): {
        source: "extraction-floor-reached"
        for source in (23198, 23199, 23200, 23027, 23028, 23029)
    },
    ("wabbit-royal-temple-622", 622): {
        19725: "temple-entered",
        19724: "temple-entered",
        19726: "temple-bow-collected",
    },
    # The guardian gate and three passive barriers seal the only path to Amybia.
    # An account-wide ability alone does not open the chest in this visit.
    ("ohwymi-sanctuary-807", 807): {
        21814: "sanctuary-boots-opened",
        21993: "sanctuary-boots-opened",
        21994: "sanctuary-boots-opened",
        21995: "sanctuary-boots-opened",
    },
}


# A solid interaction covers a hidden portal on the same cell. Only release
# the cover for the declared route, using the portal's own requirements.
_COVERED_PORTALS = {
    ("ohwymi-sanctuary-807", 807): {(21844, 1598): 21813},
}


def _covered_portals(selected):
    covers = _COVERED_PORTALS.get((selected.get("id"), selected.get("map_id")))
    if covers:
        for link in selected.get("native_links", ()):
            cover = covers.get((link["source_id"], link["destination_id"]))
            if cover is not None:
                yield cover, link


def supplemental_sources(selected):
    """Replay passive barriers and their portals without registering actions."""
    sources = list(_STORY_GRILLES.get((selected.get("id"), selected.get("map_id")), ()))
    for cover, link in _covered_portals(selected):
        sources.extend((cover, link["source_id"]))
    if not sources:
        return ()
    from wakfu_server import world_static

    return tuple(world_static._MAPS[selected["map_id"]][source] for source in sources)


def _stacked_interactive_states(selected, completed):
    key = (selected.get("id"), selected.get("map_id"))
    if key == ("zinit-vessel-1121", 1121) and selected.get("resume_objectives", {}).get(
        "7521"
    ) == ["past-ullu-archive-debriefed"]:
        # The past report unlocks the present Cryo threshold. The earlier
        # 3604 inspection of this same gate must not open the passage.
        closed = "past-ullu-archive-debriefed" not in completed
        return {28031: _element_state(28031, 0, closed, closed, closed)}
    if key in _STORY_GRILLES or key in _COVERED_PORTALS:
        from wakfu_server import world_static

        result = {}
        for source, receipt in _STORY_GRILLES.get(key, {}).items():
            closed = receipt not in completed
            if world_static._MAPS[key[1]][source]["type"] == "Door":
                result[source] = _element_state(
                    source, int(closed), True, False, closed
                )
            else:
                result[source] = _element_state(source, 1, closed, False, closed)
        for cover, link in _covered_portals(selected):
            closed = not set(link["requires"]) <= completed
            result[cover] = _element_state(cover, 1, closed, False, closed)
        return result
    passages = _KEYED_PASSAGES.get(key)
    if passages:
        result = {}
        for step in selected["steps"]:
            if (
                selected["id"] == "wild-temple-718"
                and step["id"] == "temple-entered"
                and step.get("kind") == "world_ready"
            ):
                # All four solid footprints together seal the Fire corridor.
                # Keep descriptor 237 and its optional 17856 action intact.
                closed = step["id"] not in completed
                for source in _TEMPLE_FIRE_TOTEMS:
                    result[source] = _element_state(source, 1, True, True, closed)
            if (
                step.get("kind") != "interactive"
                or passages.get(step["reference"]) != step["id"]
            ):
                continue
            closed = step["id"] not in completed
            source = step["reference"]
            result[source] = _element_state(source, 1, closed, closed, closed)
        return result

    # The factory grille is a solid GenericIE without an action descriptor.
    # Only the authenticated arrival releases the original walkable floor.
    if selected.get("id") in _FACTORY_FLOOR_VISITS and selected.get("map_id") == 1080:
        closed = "factory-floor-arrived" not in completed
        return {27090: _element_state(27090, int(closed), closed, False, closed)}

    # The first Bovis door (25596) shares its bridge tile with the solid hand
    # that triggers the intro. Retire the hand only when the fight opens the door.
    if selected.get("id") == "bovis-lair-1002" and selected.get("map_id") == 1002:
        if "bovis-room1-victory" in completed:
            return {25581: _element_state(25581, 0, False, False, False)}
        return {}

    # Each of these center-only portals shares its sole approach with a solid
    # descriptor 953. Keep the native inspection action, but allow standing on
    # the pile once its portal unlocks. Ignore single-effect scene projections.
    if (
        selected.get("id") != "zinit-reef-980"
        or selected.get("map_id") != 980
        or not any(step["id"] == "reef-room4-victory" for step in selected["steps"])
    ):
        return {}
    debris = {25403: 25421, 25404: 25422, 25405: 25423}
    result = {}
    for link in selected["native_links"]:
        object_id = debris.get(link["source_id"])
        if object_id is not None:
            locked = not set(link["requires"]) <= completed
            result[object_id] = _element_state(object_id, 1, True, True, locked)
    return result


_DISABLED_CONTROL = bytes.fromhex("01020000000602000101000001010000000000")
_HIDDEN_CONTROL = bytes.fromhex("01020000000602000100010001010000000000")
_STORY_CONTROLS = {
    ("nations-brakmar-platforms-1082", 1082): {
        26858: ("platform-a", _DISABLED_CONTROL),
        26915: ("platform-b", _DISABLED_CONTROL),
        26914: ("platform-c", _DISABLED_CONTROL),
    },
    ("enurado-voyager-chest-855", 855): {
        22553: ("third-lower-panel", _DISABLED_CONTROL)
    },
    ("enurado-embassy-864", 864): {22458: ("bottle-confirmed", _HIDDEN_CONTROL)},
    ("sacrifices-summit-1304", 1304): {32884: ("time-stopped", _DISABLED_CONTROL)},
}


def _control_states(selected, completed, controls):
    """Expose reviewed private actions missing a native presentation update."""
    from wakfu_server import world_static

    authored = {effect["object_id"] for effect in selected.get("initial_elements", ())}
    authored.update(
        effect["object_id"]
        for step in selected["steps"]
        for effect in step["effects"]
        if effect["kind"] == "element_state"
    )
    states = {}
    for step in selected["steps"]:
        if step.get("kind") != "interactive" or step.get("wire_action", 0) != 0:
            continue
        source = step["reference"]
        if source in authored or source not in controls:
            continue
        expected_step, expected_state = controls[source]
        native = world_static.dynamic_state(selected["map_id"], source)
        if step["id"] != expected_step or native != expected_state:
            continue
        usable = (
            plan(
                selected, completed, kind="interactive", reference=source, wire_action=0
            )
            is not None
        )
        # Keep the native solid footprint. Reveal the hidden bottle only
        # between its preparation and its accepted confirmation.
        state, visible, _, _, solid = struct.unpack_from(">h4B", native, 7)
        states[source] = _element_state(
            source, state, bool(visible) or usable, usable, bool(solid)
        )
    return states


def _additional_element_states(selected, completed):
    identity = selected.get("id")
    key = (identity, selected.get("map_id"))
    if key == ("zinit-vessel-1121", 1121):
        # Preserve the native inspection menu and its original criteria until
        # the report. Clear the solid visual on settlement and on rehydration.
        if "past-ullu-archive-debriefed" not in completed:
            return {}
        return _stacked_interactive_states(selected, completed)
    controls = _STORY_CONTROLS.get(key)
    if controls:
        states = _stacked_interactive_states(selected, completed)
        states.update(_control_states(selected, completed, controls))
        return states
    if key in _COVERED_PORTALS:
        states = _stacked_interactive_states(selected, completed)
        for cover, link in _covered_portals(selected):
            usable = not states[cover]["blocks_movement"]
            source = link["source_id"]
            states[source] = _element_state(source, 1, usable, usable, False)
        return states
    if (
        key in _KEYED_PASSAGES
        or key in _STORY_GRILLES
        or identity in ("zinit-reef-980", "bovis-lair-1002", *_FACTORY_FLOOR_VISITS)
    ):
        return _stacked_interactive_states(selected, completed)
    if _temple_projection_enabled(selected):
        links = selected["native_transfers"]
        # Native event14244 points to the gate. The subsequent native event14245
        # has no client-side state changes.
        room_cleared = "room2-victory" in completed
        states = {23403: _temple_artifact_gate(room_cleared)}
        artifact_opened = "artifact-chest" in completed
        gate_opened = "boss-gate" in completed
        for object_id, state, visible, usable, solid in (
            (
                23405,
                3 if artifact_opened else 1,
                False,
                False,
                True,
            ),
            (
                23456,
                1,
                True,
                False,
                True,
            ),
            (
                23422,
                1,
                True,
                False,
                True,
            ),
            (
                23406,
                2 if gate_opened else 1,
                True,
                False,
                not gate_opened,
            ),
            (
                23583,
                1,
                "knight-cage" not in completed,
                "boss-exit-scene-done" in completed and "knight-cage" not in completed,
                "knight-cage" not in completed,
            ),
        ):
            states[object_id] = _element_state(object_id, state, visible, usable, solid)
        for tile in selected["trap_cycle"]["tiles"]:
            object_id = tile["object_id"]
            states[object_id] = _element_state(object_id, 0, True, False, False)
    elif identity == "huppermage-occullege-1029" and any(
        step["id"] == "occullege-entered" for step in selected["steps"]
    ):
        links = selected["native_links"]
        states = {}
    elif identity == "whisper-crisper-1302" and "crisper-read-orders" in completed:
        return {
            32856: dict(
                object_id=32856,
                state=3,
                visible=True,
                usable=False,
                blocks_movement=False,
            )
        }
    else:
        return {}
    for link in links:
        usable = set(link["requires"]) <= completed
        object_id = link["source_id"]
        states[object_id] = _element_state(
            object_id,
            1,
            usable or identity == "huppermage-occullege-1029",
            usable,
            False,
        )
    return states


def _element_state(object_id, state, visible, usable, blocks_movement):
    return dict(
        object_id=object_id,
        state=state,
        visible=visible,
        usable=usable,
        blocks_movement=blocks_movement,
    )


def element_packets(selected, completed):
    """Project persisted object mechanics with typed Door collision flags."""
    effects = {
        effect["object_id"]: effect
        for effect in presentation_state(selected, completed)
    }
    effects.update(_additional_element_states(selected, completed))
    return _element_packets(selected["map_id"], effects.values())


def _element_packets(map_id, effects):
    if not effects:
        return ()
    from wakfu_server import world_static
    from wakfu_server.dungeon_object_states import physical_door_payload, state_payload

    objects = {row["id"]: row for row in world_static.objects(map_id)}
    packets = []
    for effect in effects:
        native = objects.get(effect["object_id"])
        if native is None:
            raise ValueError("Owned story state references an absent native object")
        if native["type"] == "Door":
            if effect["state"] != int(effect["blocks_movement"]):
                raise ValueError("Owned story Door visual disagrees with collision")
            payload = physical_door_payload(opened=not effect["blocks_movement"])
            payload = (
                payload[:9]
                + bytes((effect["visible"], effect["usable"]))
                + payload[11:]
            )
        elif native["type"] == "GenericActivableInteractiveElement":
            payload = bytes.fromhex("01020000000602") + struct.pack(
                ">h6Bi",
                effect["state"],
                effect["visible"],
                effect["usable"],
                0,
                effect["blocks_movement"],
                effect["blocks_movement"],
                0,
                0,
            )
        elif native["type"] == "Teleporter":
            payload = state_payload(
                state_id=effect["state"],
                visible=effect["visible"],
                usable=effect["usable"],
            )
        else:
            raise ValueError("Unsupported native owned story state projection")
        packets.append(
            (12344, struct.pack(">qH", effect["object_id"], len(payload)) + payload)
        )
    return tuple(packets)


def collision_projection(selected, completed, *, columns=None):
    """Return exact native blocked/opened masks for the same persisted states.

    The normal movement registry must apply these overrides together with the
    wire projection; visual updates alone do not authorize crossing a gate.
    """
    from wakfu_server import world_static
    from wakfu_server.combat_sn_path import NativeSnColumns
    from wakfu_server.dungeon_native_door_collision import native_blocking_cells

    rows = {row["id"]: row for row in world_static.objects(selected["map_id"])}
    masks = {True: set(), False: set()}
    effects = presentation_state(selected, completed)
    for effect in (
        *effects,
        *_stacked_interactive_states(selected, completed).values(),
    ):
        native = rows.get(effect["object_id"])
        if native is None or native["type"] not in (
            "Door",
            "GenericActivableInteractiveElement",
        ):
            raise ValueError("Owned story collision references another native object")
        if columns is None:
            columns = NativeSnColumns.from_published(selected["map_id"])
        masks[effect["blocks_movement"]].update(
            native_blocking_cells(
                selected["map_id"],
                [native[k] for k in ("x", "y", "z")],
                columns=columns,
                expected_source_sha256=columns.source_sha256,
            )
        )
    # A separate closed object always wins when native footprints overlap.
    return dict(
        blocked=frozenset(masks[True]), opened=frozenset(masks[False] - masks[True])
    )


def recognizes_instance(db, instance_id):
    """Cheap marker lookup; unrelated dungeon entry never loads story assets."""
    if not _positive(instance_id):
        return False
    row = db.execute(
        "SELECT (q.configuration->'topology'->'owned_story_controller' IS NOT NULL "
        "AND q.configuration->'topology'->'owned_story_controller' <> 'null'::jsonb) AS present "
        "FROM dungeon_instances i JOIN dungeon_runtime_configurations q "
        "ON q.route_key=i.context_route_key AND q.policy_version=i.context_policy_version "
        "WHERE i.instance_id=%s",
        (instance_id,),
    ).fetchone()
    return row is not None and row["present"] is True


def validate_movement(db, store, character, request, configuration):
    """Use normal directed native walking with the same durable gate states."""
    if configuration.get("topology", {}).get("owned_object_trials") is not None:
        from wakfu_server import owned_object_trials

        story = configuration["topology"].get("owned_story_controller") or {}
        key = (story.get("id"), story.get("map_id"))
        if key in _KEYED_PASSAGES or key in _STORY_GRILLES:
            # The trial and story gates share one exploration graph.
            selected, completed = _scope(
                db, store, character, check_position=False, lock=False
            )
            return owned_object_trials.validate_movement(
                db,
                store,
                character,
                request,
                configuration,
                story_blocked=collision_projection(selected, completed)["blocked"],
            )
        return owned_object_trials.validate_movement(
            db, store, character, request, configuration
        )
    selected = policy(configuration)
    if selected is None:
        return False
    _, completed = _scope(db, store, character, check_position=False, lock=False)
    if pending_callback_step(selected, completed) is not None:
        raise ValueError("The owned story cinematic is still pending")
    from wakfu_server.spatial_native import get_spatial
    from wakfu_server.spatial_topology import directed_path

    from wakfu_server import owned_story_mechanics, owned_story_traps

    if owned_story_mechanics.pending_reset(db, character) is not None:
        raise ValueError("The native story fall animation is still pending")
    collision = collision_projection(selected, completed)
    actual = store.character(character["account_id"], character["id"], db)
    traps = owned_story_traps.projection(
        db, store, actual, configuration, initialize=False
    )
    if traps["active"]:
        raised = {
            effect["object_id"]
            for effect in traps["state_effects"]
            if effect["state"] == 1
        }
        collision["blocked"] = collision["blocked"] | {
            tuple(tile["position"])
            for tile in selected["trap_cycle"]["tiles"]
            if tile["object_id"] in raised
        }
    directed_path(
        get_spatial(),
        configuration["topology"]["exploration_geometry"],
        request,
        collision["blocked"],
    )
    return True


def settle_combat(db, store, character, fight, original_monsters):
    """Common normal/recovery combat settlement hook for declared stories only."""
    if not recognizes_instance(db, character.get("instance_id")):
        return []
    from wakfu_server import owned_quest_pools

    if owned_quest_pools.bound_fight(db, fight.id, character["id"]) is not None:
        return []  # The independent pool cannot earn the main boss's receipt.
    selected, _ = _scope(db, store, character)
    from wakfu_server.owned_story_mechanics import executor

    outcome = on_room_victory(
        db, store, character, fight, original_monsters, apply_effects=executor(selected)
    )
    return outcome["packets"]


def pending_scene(db, store, character, selected, completed):
    """Find the one offered scene awaiting native acknowledgment or its deadline."""
    callback = pending_callback_step(selected, completed)
    if callback is None:
        return None
    from wakfu_server.owned_story_mechanics import sources

    native = sources(selected)
    candidates = []
    for step in selected["steps"]:
        if step["id"] not in callback["requires"] or step["id"] not in completed:
            continue
        for effect in step["effects"]:
            scene = (
                native["scenes"].get(str(effect.get("event")))
                if effect["kind"] == "scenario_event"
                else None
            )
            if scene is not None:
                candidates.append((step, effect, scene))
    if len(candidates) != 1:
        raise ValueError("Owned callback has no unique original offered scene")
    step, effect, scene = candidates[0]
    receipt = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
        (character["id"], _key(selected, character["instance_id"], step["id"])),
    ).fetchone()
    started = None if receipt is None else receipt["payload"].get("created_ms")
    if type(started) is not int or started < 0:
        raise ValueError("Owned scene is missing its authoritative start time")
    return dict(
        step=callback["id"],
        event=effect["event"],
        callback=callback["reference"],
        due_ms=started + scene["duration_ms"],
        marker=(character["instance_id"], callback["id"]),
    )


def complete_due_scene(db, store, character):
    """Recover an offered native scene after its literal Lua timer, without replay."""
    selected, completed = _scope(db, store, character)
    pending = pending_scene(db, store, character, selected, completed)
    if pending is None or int(store.now().timestamp() * 1000) < pending["due_ms"]:
        return dict(applied=False, packets=[], step=None)
    from wakfu_server.owned_story_mechanics import executor

    return on_scene_complete(
        db,
        store,
        character,
        struct.pack(">i", pending["callback"]),
        pending_step=pending["marker"],
        apply_effects=executor(selected),
    )


def pending_callback_step(selected, completed):
    candidates = [
        row
        for row in selected["steps"]
        if row["kind"] == "scenario_complete"
        and row["id"] not in completed
        and set(row["requires"]) <= completed
    ]
    if len(candidates) > 1:
        raise ValueError("Owned story has ambiguous pending cinematic callbacks")
    return None if not candidates else candidates[0]


_TEMPLE_TRANSFERS = (
    ("room1-victory", ("room1-key", "room1-gate"), (0, -15, 0)),
    (
        "room2-victory",
        (
            "artifact-chest",
            "artifact-scene-done",
            "puzzle-first-lever",
            "puzzle-second-lever",
        ),
        (12, -25, 0),
    ),
    (
        "room4-victory",
        ("boss-key", "boss-gate", "boss-intro", "boss-intro-done"),
        (0, -55, 12),
    ),
)


def _advance_temple(db, store, character, selected, completed):
    from wakfu_server.owned_story_mechanics import executor, move, pending_reset

    transfer = next(
        (
            (victory, steps, target)
            for victory, steps, target in reversed(_TEMPLE_TRANSFERS)
            if victory in completed and steps[-1] not in completed
        ),
        None,
    )
    if transfer is None or pending_reset(db, character) is not None:
        return None
    victory, steps, target = transfer
    progress = set(completed)
    declared = {step["id"]: step for step in selected["steps"]}
    apply = executor(selected)

    def transfer_effects(db, store, character, effects):
        # Retain loot and element changes. Passage has no puzzle or camera wait.
        return apply(
            db,
            store,
            character,
            [
                effect
                for effect in effects
                if effect["kind"] not in {"scenario_event", "scene_position"}
            ],
        )

    packets = []
    for identity in steps:
        if identity in progress:
            continue
        step = declared[identity]
        result = _settle(
            db,
            store,
            character,
            selected,
            progress,
            kind=step["kind"],
            reference=step["reference"],
            evidence=dict(
                producer="automatic_chamber_transfer",
                victory=victory,
                destination=list(target),
            ),
            apply_effects=transfer_effects,
            publish_hint=False,
        )
        if result["step"] != identity:
            raise ValueError("Automatic temple passage lacks its earned prerequisite")
        packets.extend(result["packets"])
        progress.add(identity)
    packets.append(move(db, character, target, direction=1))
    return dict(applied=True, packets=packets, step=steps[-1])


def _has_world_ready_transfer(db, character, declaration):
    # Existing owners who already earned this arrival can retry later room work.
    if (
        declaration["required_objective"]
        in storage.load_locked(db, character["id"])["objectives"]
    ):
        return True
    return (
        db.execute(
            "SELECT 1 FROM dungeon_transition_outbox o "
            "JOIN dungeon_instances origin ON origin.instance_id=o.source_instance_id "
            "WHERE o.instance_id=%s AND o.character_id=%s "
            "AND o.transition_kind='enter' AND o.destination_instance_id=o.instance_id "
            "AND o.destination_map_id=%s AND o.source_map_id=origin.start_map_id "
            "AND origin.created_by_character_id=o.character_id "
            "AND origin.context_route_key=%s LIMIT 1",
            (
                character["instance_id"],
                character["id"],
                character["map_id"],
                declaration["source_route_key"],
            ),
        ).fetchone()
        is not None
    )


def on_world_ready(db, store, character):
    """Publish earned world readiness and continue automatic temple passages."""
    selected, completed = _scope(db, store, character)
    from wakfu_server import dungeon_runtime_config
    from wakfu_server.owned_story_mechanics import executor

    arrival = selected.get("world_ready_transfer")
    if arrival is not None and not _has_world_ready_transfer(db, character, arrival):
        return dict(applied=False, packets=[], step=None)

    if selected["id"] == "astrub-temple-887":
        passage = _advance_temple(db, store, character, selected, completed)
        if passage is not None:
            return passage

    admitted = db.execute(
        "SELECT context_route_key,context_policy_version,entry_map_id,entry_object_id,entry_destination_id "
        "FROM dungeon_instances WHERE instance_id=%s",
        (character["instance_id"],),
    ).fetchone()
    if admitted is None:
        raise ValueError("Owned story readiness lacks its actual admitted entrance")
    frozen = dungeon_runtime_config.pinned_configuration(
        db, admitted["context_route_key"], admitted["context_policy_version"]
    )["route"]
    if admitted["context_route_key"] != frozen["key"] or any(
        admitted[actual] != frozen[expected]
        for actual, expected in (
            ("entry_map_id", "entry_map_id"),
            ("entry_object_id", "entry_object_id"),
            ("entry_destination_id", "destination_id"),
        )
    ):
        raise ValueError("Owned story readiness lost its exact native entrance context")
    return _settle(
        db,
        store,
        character,
        selected,
        completed,
        kind="world_ready",
        reference=character["map_id"],
        evidence=dict(
            map_id=character["map_id"],
            instance_id=character["instance_id"],
            route_key=admitted["context_route_key"],
            policy_version=admitted["context_policy_version"],
            entry_map_id=admitted["entry_map_id"],
            source_id=admitted["entry_object_id"],
            destination_id=admitted["entry_destination_id"],
        ),
        apply_effects=executor(selected),
    )
