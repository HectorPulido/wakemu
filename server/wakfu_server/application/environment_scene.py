"""Select the live environment overlays that can affect a visible scene."""


def overlay_ids(store, map_id, nearby):
    if not nearby:
        return {}
    with store.connection() as db:
        rows = db.execute(
            "SELECT kind,array_agg(object_id) AS objects FROM ("
            "SELECT 'light' AS kind,map_id,object_id FROM environment_interaction_states "
            "UNION ALL SELECT 'door',map_id,object_id FROM environment_door_definitions "
            "UNION ALL SELECT 'treasure',map_id,object_id FROM treasure_chest_rules "
            "UNION ALL SELECT 'declared',map_id,object_id FROM declared_treasure_locations "
            "UNION ALL SELECT 'supply',map_id,object_id FROM quest_chest_supply_rules WHERE sealed "
            "UNION ALL SELECT 'paid',l.map_id,l.object_id FROM paid_container_locations l "
            "JOIN paid_container_policies p USING(policy_id) WHERE p.sealed"
            ") AS candidates WHERE map_id=%s AND object_id=ANY(%s) GROUP BY kind",
            (map_id, sorted(nearby)),
        ).fetchall()
    return {row["kind"]: frozenset(row["objects"]) for row in rows}
