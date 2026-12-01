"""Reconstructed Nogord zones and central Rayonnement runes on map 1092.

The four 7x7 elemental zones are reconstructed from the Methodwakfu arena
diagram and native area references. They are initial neutral glyphs; their
native listeners and state/element behavior remain authoritative.
"""

_ZONE_CELLS = (
    (1142, 1154, (-10, 4, 0)),  # fire, red/left; Resplandor 4531
    (1143, 1156, (-2, 4, 0)),  # earth, green/bottom; Resplandor 4533
    (1144, 1157, (-2, -4, 0)),  # water, blue/right; Resplandor 4534
    (1145, 1155, (-10, -4, 0)),  # air, purple/top; Resplandor 4532
)


def lateral_zone_records(native, *, center):
    """Return the four native elemental-area glyph declarations.

    Coordinates are reconstructed relative to the documented central landing
    pad. Methodwakfu's arena diagram and WakfuLabs' rune description identify
    each runestone as the center cell of its elemental square:
    https://methodwakfu.com/pvm/boss-ultimes/antre-de-nogord-l-ezarele/
    https://wakfulabs.com/dungeons/boss-ultimes/antre-nogord-ezarele/
    """
    if (
        getattr(native, "map_id", None) != 1092
        or tuple(center) != (-6, 0, 2)
        or not isinstance(getattr(native, "cells", None), (set, frozenset))
    ):
        raise ValueError(
            "Nogord elemental zones require native map 1092 and its center"
        )
    records = tuple(
        record
        for zone_reference, marker_reference, cell in _ZONE_CELLS
        for record in (
            {"reference": zone_reference, "cell": cell, "level": 0},
            {"reference": marker_reference, "cell": cell, "level": 0},
        )
    )
    if any(record["cell"] not in native.cells for record in records):
        raise ValueError("Nogord elemental zone center is absent from native terrain")
    return records
