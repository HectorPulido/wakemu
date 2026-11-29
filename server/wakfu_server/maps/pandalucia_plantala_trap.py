"""Reviewed dual callback on the Plantala trap's five-second occupation."""

MAP_ID = 1252
OBJECT_ID = 32068
DESCRIPTOR_ID = 1407
DURATION_MS = 5000
PLACEMENT_EFFECT = 3207
LURE_EFFECT = 3211
EFFECTS = [(PLACEMENT_EFFECT, 1, []), (LURE_EFFECT, 1, [])]
PLACEMENT_CRITERION = (
    "IsAchievementRunning(4663)\r\n"
    "and IsAchievementObjectiveComplete(9600)\r\n"
    "and not IsAchievementObjectiveComplete(9601)"
)
LURE_CRITERION = (
    "not IsHero() and IsAchievementRunning(4664)\r\n"
    "and IsAchievementObjectiveComplete(9610)\r\n"
    "and not (IsAchievementObjectiveComplete(9612) "
    "and IsAchievementObjectiveComplete(9613))"
)


def is_source(map_id, object_id):
    return (map_id, object_id) == (MAP_ID, OBJECT_ID)


def matches_timing(duration, effects, payment):
    return duration == DURATION_MS and effects == EFFECTS and payment == (0, 0, False)


def validate_rule(rule):
    """Retain the dormant lure declaration and fail closed if either lane changes."""
    if (
        rule["descriptor_id"] != DESCRIPTOR_ID
        or rule["wire_action"] != 0
        or rule["action_criterion"]
        or [effect["criterion"] for effect in rule["effects"]]
        != [PLACEMENT_CRITERION, LURE_CRITERION]
        or not matches_timing(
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
        raise ValueError("Plantala trap differs from its reviewed dual callback")


def placement_visual(rule):
    validate_rule(rule)
    return rule["effects"][:1]
