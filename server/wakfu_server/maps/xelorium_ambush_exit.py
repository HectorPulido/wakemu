"""Use the exact Xelorium outcome destinations after the real owned ambush."""

KIND = "qualified-generic-outcome"


def validate(selected, declaration):
    """Bind both exits to installed assets and the route's actual quest objective."""
    from wakfu_server import generic_transports, owned_story_generic_entry
    from wakfu_server.combat_geometry import published_geometry

    victory, defeat = declaration["victory"], declaration["defeat"]
    if (
        set(victory) != {"kind", "entry", "requires_completed"}
        or victory["kind"] != KIND
        or set(defeat) != {"kind", "source_map_id", "source_id", "destination_id"}
        or defeat["kind"] != "qualified-native-exit"
    ):
        raise ValueError("Malformed source-qualified ambush return")
    metadata = victory["entry"]
    source, group, _, effect, target, _ = owned_story_generic_entry.validate_entry(
        metadata, literal_return=True
    )
    quest = victory["requires_completed"]
    if (
        type(quest) is not int
        or quest <= 0
        or not any(
            step["kind"] == "room_victory"
            and step["reference"] == declaration["room_order"]
            and any(
                award["kind"] == "quest_objective" and award["quest_id"] == quest
                for award in step["effects"]
            )
            for step in selected["steps"]
        )
        or effect["criterion"] != f"IsAchievementComplete({quest})"
        or any(group[k] for k in ("cod", "coe", "cog"))
        or source["map_id"] != defeat["source_map_id"]
        or target["map_id"] in (source["map_id"], selected["map_id"])
        or tuple(target[k] for k in "xyz")
        not in published_geometry(target["map_id"]).cells
    ):
        raise ValueError("Ambush return lost its exact victory portal and quest")

    native = generic_transports.source(defeat["source_map_id"], defeat["source_id"])
    choices = [
        endpoint
        for endpoint in (native or {}).get("destinations", ())
        if endpoint["destination_id"] == defeat["destination_id"]
    ]
    if len(choices) != 1:
        raise ValueError("Ambush retreat lost its actual native exit")
    fallback = choices[0]
    if (
        fallback["cyZ"] >= 0
        or fallback["cyX"]
        or fallback["cyW"]
        or fallback["criterion"]
        or fallback["map_id"] in (source["map_id"], selected["map_id"])
        or tuple(fallback[k] for k in "xyz")
        not in published_geometry(fallback["map_id"]).cells
    ):
        raise ValueError("Ambush retreat must be a real free public return")
    return source, target, {k: fallback[k] for k in ("map_id", "x", "y", "z")}


def destination(db, selected, declaration, player, victory):
    from wakfu_server.achievements import storage

    source, target, defeat = validate(selected, declaration)
    row = db.execute(
        "SELECT entry_map_id,entry_object_id FROM dungeon_instances WHERE instance_id=%s",
        (player["instance_id"],),
    ).fetchone()
    if row is None or (row["entry_map_id"], row["entry_object_id"]) != (
        source["map_id"],
        source["id"],
    ):
        raise ValueError("Ambush return differs from the instance's actual entrance")
    if not victory:
        return defeat
    state = storage.load_locked(db, player["id"])
    if declaration["victory"]["requires_completed"] not in state["completed"]:
        raise ValueError("Ambush return still requires actual qualified quest victory")
    return target
