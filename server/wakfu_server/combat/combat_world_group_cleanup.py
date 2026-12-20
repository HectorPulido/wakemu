"""Remove authoritative defeated NPC groups from retained exploration scenes."""

from .combat_monster_world import remove_message


def defeated_snapshot(db, map_id, instance_id, *, lease=None):
    """Return world-only ctA removals, excluding revived or replaced groups.

    Call while holding the group registry lock through delivery. A complete
    exploration replay is additive on the native client; omitted defeated
    groups do not remove actors retained before entering spectator mode.
    A terminal publication additionally fences the completed lease revision.
    """
    if (
        type(map_id) is not int
        or map_id <= 0
        or type(instance_id) is not int
        or instance_id < 0
    ):
        raise ValueError("Invalid world cleanup scope")
    clause, params = "", [map_id, instance_id]
    if lease is not None:
        key, generation, fight_id, revision = lease
        if tuple(key[:2]) != (map_id, instance_id):
            raise ValueError("World cleanup lease belongs to another location")
        clause = " AND group_id=%s AND revision=%s"
        params.extend((key[2], revision + 1))
    # Omit full monster snapshots, retaining the original roster order and
    # the member's own location for the cross-scope check below.
    rows = db.execute(
        "SELECT (SELECT json_agg(json_build_array(member->'id', member->'map_id', "
        "COALESCE(member->'instance_id', '0'::jsonb)) ORDER BY ordinal) "
        "FROM jsonb_array_elements(members) WITH ORDINALITY AS roster(member, ordinal)) "
        "AS actors FROM combat_groups WHERE map_id=%s AND instance_id=%s "
        "AND status='defeated'" + clause + " ORDER BY group_id",
        params,
    )
    from wakfu_server.ecology_admin import admin_removed_ids

    # A fully retired group can also have an administrative removal receipt.
    # Keep the first occurrence across the entire batch, even at packet splits.
    unique = {}
    for row in rows:
        for identity, member_map, member_instance in row["actors"] or ():
            if (member_map, member_instance) != (map_id, instance_id):
                raise ValueError("Defeated group contains a foreign world actor")
            if type(identity) is not int:
                raise ValueError("Expected owned negative NPC identities")
            unique[identity] = None
    for identity in admin_removed_ids(db, map_id, instance_id):
        unique[identity] = None
    identities = tuple(unique)
    return tuple(
        remove_message(identities[offset : offset + 255])
        for offset in range(0, len(identities), 255)
    )
