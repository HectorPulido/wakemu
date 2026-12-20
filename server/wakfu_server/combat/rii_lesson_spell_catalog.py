"""Native effect closures of the Rii training spells.

The spell identities are supported by the installed localized names and native
effect trees; the four elemental identities also match the lesson screenshot.
Importing definitions never authorizes a cast: the normal owned temporary-spell
registry remains authoritative. Later lesson encounters are not enabled by
publishing these definitions.
"""

from functools import lru_cache

SPELL_ROOTS = {
    7963: (361189, 361195),
    7964: (361190, 361196),
    7965: (361191, 361194),
    7966: (361192, 361197),
    7967: (361204,),
    7968: (361213, 361214),
    7969: (367103,),
    7970: (367142,),
    7971: (367145,),
    7972: (367262,),
    7973: (367263,),
    7974: (367264, 367383),
    7975: (367265,),
}
GRANT_EFFECT = 347172


def select(source):
    """Return only complete original closures for the known lesson spells."""
    from wakfu_server.native_catalog_document import is_native_json_mapping

    if (
        not isinstance(source, dict)
        or not is_native_json_mapping(source.get("spells"))
        or not is_native_json_mapping(source.get("effects"))
    ):
        raise ValueError("Invalid native training spell catalog")
    spells = source["spells"]
    if not isinstance(spells, dict):
        spells = dict(spells._batch_items(tuple(map(str, SPELL_ROOTS))))
    pending = [GRANT_EFFECT]
    for spell, roots in SPELL_ROOTS.items():
        record = spells.get(str(spell))
        if not isinstance(record, dict) or record.get("level_zero_roots") != list(
            roots
        ):
            raise ValueError("Native training spell roots changed")
        pending.extend(roots)
    # Read all known roots in one verified batch. A future transitive child
    # outside this batch is still loaded and checked in traversal order.
    rows = source["effects"]
    roots_by_id = (
        rows
        if isinstance(rows, dict)
        else dict(rows._batch_items(tuple(dict.fromkeys(map(str, pending)))))
    )
    effects = {}
    while pending:
        reference = pending.pop()
        key = str(reference)
        if key in effects:
            continue
        effect = roots_by_id.get(key) if key in roots_by_id else rows.get(key)
        if not isinstance(effect, dict) or not isinstance(effect.get("children"), list):
            raise ValueError("Incomplete native training effect closure")
        if any(type(child) is not int or child <= 0 for child in effect["children"]):
            raise ValueError("Invalid native training effect dependency")
        effects[key] = effect
        pending.extend(effect["children"])
    if effects[str(GRANT_EFFECT)].get("effect_class") != 649:
        raise ValueError("Native training grant effect changed")
    return {"effects": effects}


@lru_cache(maxsize=1)
def catalog():
    from wakfu_server.combat_published_catalogs import compilation_mode
    from wakfu_server.native_catalog_document import load_published_document

    # The publisher reads the source. World only needs the 13 pinned roots
    # and their transitive effects, never the complete NPC spell tree.
    if not compilation_mode():
        return select(load_published_document("native-npc-spell-effect-trees.json"))

    from wakfu_server import native_catalog
    from wakfu_server.paths import DATA_ROOT

    return select(native_catalog.load(DATA_ROOT / "native-npc-spell-effect-trees.json"))
