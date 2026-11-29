"""Exact library book lanes and the qualified Plantala reference."""

MAP = 516
OBJECT = 31934
DESCRIPTOR = 1406
DURATION_MS = 3000
QUEST = 4661
ARRIVAL = 9582
OBJECTIVE = 9583
CORRECT_LANE = 2
TOWER_ROUTE = "native_dungeon_10"
LANES = (
    (1753, 0.2, 3201),
    (1754, 0.3, 3202),
    (1758, 0.5, 3206),
    (1755, 0.2, 3203),
    (1756, 0.1, 3204),
    (1757, 0.1, 3205),
)
EFFECTS = [(reference, 1, ["false"]) for _, _, reference in LANES]


def is_source(map_id, object_id, descriptor_id=DESCRIPTOR):
    return (map_id, object_id, descriptor_id) == (MAP, OBJECT, DESCRIPTOR)


def action_lanes(group):
    """Validate the whole original book menu before publishing any of its effects."""
    if (group["id"], group["clx"]) != (1708, 305):
        raise ValueError("Library search lacks its original action group")
    native_actions = [
        {
            "native_class": "aLn",
            "wire_action": index,
            "native_id": action_id,
            "criterion": "",
            "raw_cob": weight,
            "effects": [
                {
                    "native_class": "aLm",
                    "action_reference": effect,
                    "effect_type": 1,
                    "criterion": "",
                    "parameters": ["false"],
                }
            ],
        }
        for index, (action_id, weight, effect) in enumerate(LANES)
    ]
    if group["actions"] != native_actions:
        raise ValueError("Library search book actions changed")
    return [action["effects"][0] for action in native_actions]


def ready(state):
    return (
        QUEST in state["running"]
        and ARRIVAL in state["objectives"]
        and OBJECTIVE not in state["objectives"]
    )


def active_tower_member(db, character, generation):
    if character["map_id"] != MAP or not character.get("instance_id"):
        return False
    return (
        db.execute(
            "SELECT 1 FROM dungeon_instances i "
            "JOIN dungeon_instance_members m USING(instance_id, party_id) "
            "WHERE i.instance_id=%s AND i.status='active' AND m.status='active' "
            "AND (m.character_id,m.session_generation)=(%s,%s) "
            "AND i.context_route_key=%s AND (i.definition_id,i.template_id,i.start_map_id)=(10,13,516) "
            "AND (i.entry_map_id,i.entry_object_id,i.entry_destination_id)=(508,18036,1083)",
            (character["instance_id"], character["id"], generation, TOWER_ROUTE),
        ).fetchone()
        is not None
    )
