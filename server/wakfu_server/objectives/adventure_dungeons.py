"""Compact public entrance and roster data shared by Adventures views."""

from types import MappingProxyType

# Migration 114 makes each (route_key, policy_version) immutable. Include the
# physical version as well so a replaced table or restored row misses the cache.
_VERSIONS = """
    SELECT c.route_key, c.policy_version, c.tableoid, c.xmin::text AS revision
    FROM dungeon_runtime_configurations c
    JOIN dungeon_runtime_active_configurations a USING (route_key, policy_version)
    ORDER BY c.route_key
"""

# Decode each configuration once in PostgreSQL. Neither rooms nor their full
# monster records should travel to the web process, even on a cold start.
_SUMMARIES = """
    SELECT c.route_key, c.policy_version, c.tableoid, c.xmin::text AS revision,
           r.*, roster.level, roster.breeds
    FROM dungeon_runtime_configurations c
    JOIN dungeon_runtime_active_configurations a USING (route_key, policy_version)
    CROSS JOIN LATERAL jsonb_to_record(c.configuration) AS cfg(route jsonb, compiled_plan jsonb)
    CROSS JOIN LATERAL jsonb_to_record(cfg.route) AS r(
        definition_id bigint, entry_map_id integer, start_map_id integer,
        entry_object_id bigint, destination_id bigint, criterion text,
        template_id integer, native_template_id integer
    )
    CROSS JOIN LATERAL (
        SELECT coalesce(max((monster->>'native_max_level')::integer)
                   FILTER (WHERE jsonb_typeof(monster->'native_max_level')='number'
                             AND monster->>'native_max_level' ~ '^-?[0-9]+$'), 0) AS level,
               array_agg(DISTINCT (monster->>'ref_id')::integer)
                   FILTER (WHERE (monster->>'count')::integer > 0
                             AND monster->>'ref_id' IS NOT NULL) AS breeds
        FROM jsonb_array_elements(cfg.compiled_plan->'rooms') room
        CROSS JOIN LATERAL jsonb_array_elements(room->'monsters') monster
    ) roster
    ORDER BY c.route_key
"""

_active = ((), ())


def _version(rows):
    return tuple(
        (row["route_key"], row["policy_version"], row["tableoid"], row["revision"])
        for row in rows
    )


def _summary(row):
    route = MappingProxyType(
        {
            "key": row["route_key"],
            **{
                key: row[key]
                for key in (
                    "definition_id",
                    "entry_map_id",
                    "start_map_id",
                    "entry_object_id",
                    "destination_id",
                    "criterion",
                    "template_id",
                    "native_template_id",
                )
            },
        }
    )
    return MappingProxyType(
        dict(
            route=route,
            dungeon_id=route["definition_id"],
            map_id=route["entry_map_id"],
            level=row["level"],
            breeds=tuple(row["breeds"] or ()),
        )
    )


def active_dungeons(db):
    """Keep only one immutable selection, never player data or eligibility."""
    global _active
    version = _version(db.execute(_VERSIONS).fetchall())
    previous, summaries = _active
    if previous == version:
        return summaries
    rows = db.execute(_SUMMARIES).fetchall()
    summaries = tuple(_summary(row) for row in rows)
    # Use the version read with the summaries. At READ COMMITTED another
    # transaction can change the active policies between the two statements.
    _active = (_version(rows), summaries)
    return summaries
