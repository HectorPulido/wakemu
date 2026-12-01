"""Exact original Kelba cargo, bait and prayer occupations."""

from dataclasses import dataclass

MAP_ID = 943


@dataclass(frozen=True)
class Occupation:
    quest_id: int
    objective_id: int
    duration_ms: int
    script_reference: int
    parameters: tuple[str, ...] = ()
    loot_table: int | None = None
    wire_action: int = 0
    prerequisite: int | None = None

    @property
    def effects(self):
        effects = [(self.script_reference, 1, list(self.parameters))]
        if self.loot_table is not None:
            effects.append((2240, 4, [str(self.loot_table)]))
        return effects

    @property
    def criterion(self):
        return (
            f"IsAchievementRunning({self.quest_id}) "
            f"and !IsAchievementObjectiveComplete({self.objective_id})"
        )


OCCUPATIONS = {
    25169: Occupation(2557, 5060, 3000, 2239, loot_table=2479),
    25170: Occupation(2558, 5073, 3000, 2241),
    25172: Occupation(2558, 5075, 3000, 2245),
    25250: Occupation(2565, 5079, 5000, 2264, ("true",)),
    25251: Occupation(2565, 5080, 5000, 2265, ("true",)),
    25252: Occupation(2565, 5081, 5000, 2266, ("true",)),
    25253: Occupation(2565, 5082, 5000, 2267, ("true",)),
    25254: Occupation(2565, 5209, 5000, 2268, ("true",)),
    25255: Occupation(2565, 5210, 5000, 2269, ("true",)),
}


def occupation(map_id, object_id):
    return OCCUPATIONS.get(object_id) if map_id == MAP_ID else None
