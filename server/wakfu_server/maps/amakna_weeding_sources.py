"""Authenticated sample and inspection actions for the Gobballfield contract."""

from dataclasses import dataclass


MAP_ID = 1134
PARENT = 4268
GROUND_INSPECTION = 30700


@dataclass(frozen=True)
class SampleSource:
    descriptor: int
    duration_ms: int
    quest: int
    objective: int
    prerequisite: int | None
    effects: tuple[tuple[int, int, tuple[str, ...]], ...]

    @property
    def criterion(self):
        lines = [
            f"IsAchievementRunning({PARENT})",
            f"IsAchievementRunning({self.quest})",
        ]
        if self.prerequisite is not None:
            lines.append(f"IsAchievementObjectiveComplete({self.prerequisite})")
        lines.append(f"not IsAchievementObjectiveComplete({self.objective})")
        return "\r\nand ".join(lines)

    def matches_timing(self, duration, effects, payment):
        return (
            duration == self.duration_ms
            and payment == (0, 0, True)
            and effects
            == [
                (reference, kind, list(params))
                for reference, kind, params in self.effects
            ]
        )

    def validate(self, rule):
        if (
            rule["descriptor_id"] != self.descriptor
            or rule["wire_action"] != 0
            or rule["action_criterion"]
            or any(effect["criterion"] != self.criterion for effect in rule["effects"])
            or not self.matches_timing(
                rule["group_cog"],
                [
                    (
                        effect["effect_reference"],
                        effect["effect_type"],
                        effect["parameters"],
                    )
                    for effect in rule["effects"]
                ],
                (rule["group_cod"], rule["group_coe"], rule.get("group_cof", False)),
            )
        ):
            raise ValueError("Gobballfield objective differs from its native source")

    def require_ready(self, character, state):
        running = set(state["running"])
        objectives = set(state["objectives"])
        if (
            character["instance_id"] != 0
            or not {PARENT, self.quest} <= running
            or self.prerequisite is not None
            and self.prerequisite not in objectives
            or self.objective in objectives
        ):
            raise ValueError(
                "This sample requires your own active Gobballfield objectives"
            )


SOURCES = {
    GROUND_INSPECTION: SampleSource(
        1374, 0, 4269, 8840, 8839, ((3136, 1, ("False",)),)
    ),
    30701: SampleSource(
        1375,
        2000,
        4269,
        8841,
        8840,
        ((3144, 12, ("26335", "1")), (3137, 1, ("False",))),
    ),
    30862: SampleSource(1379, 3000, 4270, 8845, None, ((3141, 12, ("26336", "1")),)),
    30864: SampleSource(1380, 3000, 4270, 8846, None, ((3142, 12, ("26336", "1")),)),
    30863: SampleSource(1381, 3000, 4270, 8847, None, ((3143, 12, ("26336", "1")),)),
}


def source(map_id, object_id):
    return SOURCES.get(object_id) if map_id == MAP_ID else None
