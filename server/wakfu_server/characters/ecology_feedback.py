"""Explain committed ecosystem changes using the exact receipt evidence."""

import struct


def information(text):
    """Native NE/SystemNotification subtype 4, delivered to GAME_INFORMATION."""
    if not isinstance(text, str):
        raise ValueError("Information requires text")
    encoded = text.encode("utf-8")
    if len(encoded) > 32767:
        raise ValueError("Information text exceeds native signed-short length")
    return 349, struct.pack(">hh", 4, len(encoded)) + encoded


def _percent(number):
    return f"{abs(number) / 100:.2f}"


def _affinity(number):
    return (
        "Neutral"
        if number == 0
        else f"{_percent(number)}% {'Wakfu' if number > 0 else 'Stasis'}"
    )


def describe(receipt):
    evidence = receipt["evidence"]
    before, after = receipt["before_value"], receipt["after_value"]
    population = (
        f"Population {evidence['before_population']} → {evidence['after_population']}"
    )
    affinity = f"Affinity {_affinity(before)} → {_affinity(after)}."
    if evidence["minimum"] is None or evidence["maximum"] is None:
        # Unmanaged plant families have no target or distance to report.
        return f"{population}. {affinity}"
    difference = after - before
    distance_before, distance_after = (
        evidence["distance_before"],
        evidence["distance_after"],
    )
    effect = (
        "improved the balance"
        if distance_after < distance_before
        else (
            "disrupted the balance"
            if distance_after > distance_before
            else (
                "maintained the balance"
                if distance_before == 0
                else "left the imbalance unchanged"
            )
        )
    )
    result = (
        f"{_percent(difference)} points toward {'Wakfu' if difference > 0 else 'Stasis'}"
        if difference
        else "Affinity did not change"
    )
    return (
        f"{population}. "
        f"Balance range {evidence['minimum']}–{evidence['maximum']}. "
        f"Your action {effect}. {result}. "
        f"{affinity}"
    )
