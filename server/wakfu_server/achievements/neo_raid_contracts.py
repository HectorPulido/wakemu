"""Source-attested Neo raid contracts, independent of the edition of the realm."""

from collections import Counter
from dataclasses import dataclass

DAILY_ANCHOR = 1475452800000
DAILY_PERIOD = 86400
WEEKLY_ANCHOR = 1347235200000
WEEKLY_PERIOD = 604800
WEEKLY = 5608
MILESTONE = 5610
INTRODUCTION = 5609
COUNTERS = tuple(range(813, 826))


@dataclass(frozen=True)
class Raid:
    dungeon: int
    map_id: int
    boss: int
    source_map: int
    entrance: int
    destination: int
    minimum_unlock: int

    @property
    def daily(self):
        return 5595 + self.dungeon - 207

    @property
    def objective(self):
        return 11549 + self.dungeon - 207

    @property
    def counter(self):
        return 813 + self.dungeon - 207


# Original aKU identities, ordered by the Neo hunter journal. Exterior
# sources are the main native transport choices and include the tier gate.
RAIDS = (
    Raid(207, 1459, 5791, 527, 26842, 4759, 0),
    Raid(208, 1460, 5792, 527, 24024, 4764, 0),
    Raid(209, 1450, 5793, 1134, 17997, 4740, 1),
    Raid(210, 1455, 5794, 1364, 33645, 4753, 2),
    Raid(211, 1458, 5795, 1136, 14578, 4756, 3),
    Raid(212, 1452, 5796, 1232, 30694, 4746, 4),
    Raid(213, 1447, 5797, 962, 25245, 4744, 5),
    Raid(214, 1456, 5799, 521, 18068, 4754, 6),
    Raid(215, 1454, 5800, 1136, 16936, 4752, 7),
    Raid(216, 1453, 5803, 1393, 34667, 4751, 8),
    Raid(217, 1451, 5804, 1208, 31685, 4745, 9),
    Raid(218, 1457, 5805, 1252, 31868, 4755, 10),
    Raid(219, 1446, 5806, 1124, 28582, 4743, 11),
)
BY_DUNGEON = {raid.dungeon: raid for raid in RAIDS}
BY_DAILY = {raid.daily: raid for raid in RAIDS}

_BETA = 'not GetBooleanSystemConfiguration("beta.mode")'
_MODE = "IsNeoServer()"
_UNLOCK = 'GetGlobalVariable("NEO_BOSS_UNLOCKED")'


def _criterion(raid):
    gate = _MODE
    if raid.minimum_unlock:
        gate += f" and {_UNLOCK} >= {raid.minimum_unlock}"
    if raid.dungeon in (213, 219):
        return f"{_BETA} and {gate}"
    if raid.dungeon == 216:
        return (
            f"({gate})\r\nand not (IsAchievementRunning(5182)\r\n"
            "and IsAchievementObjectiveComplete(10854)\r\n"
            "and not IsAchievementObjectiveComplete(10855))\r\n"
            "and not (IsAchievementRunning(5187)\r\n"
            "and IsAchievementObjectiveComplete(10774)\r\n"
            "and not IsAchievementObjectiveComplete(10775))"
        )
    return gate


def native_entrance(raid):
    """Reattest the literal mode-gated source, including its remaining guards."""
    from wakfu_server import generic_transports

    if BY_DUNGEON.get(raid.dungeon) != raid:
        raise ValueError("Unreviewed Neo raid route")
    source = generic_transports.source(raid.source_map, raid.entrance)
    targets = (
        []
        if source is None
        else [
            row
            for row in source["destinations"]
            if row["destination_id"] == raid.destination
        ]
    )
    if len(targets) != 1 or (targets[0]["map_id"], targets[0]["criterion"]) != (
        raid.map_id,
        _criterion(raid),
    ):
        raise ValueError("The installed Neo raid entrance changed")
    return source, targets[0]


def entrance_allowed(store, character, raid, *, scoped_neo, unlocked, queries):
    """Use explicit trusted scope, preserving beta and live quest exclusions."""
    from wakfu_server import dungeon_criteria

    if (
        type(scoped_neo) is not bool
        or type(unlocked) is not int
        or not 0 <= unlocked <= 13
    ):
        raise ValueError("Missing typed Neo raid mode or tier authority")
    _, destination = native_entrance(raid)
    if not scoped_neo or unlocked < raid.minimum_unlock:
        return False
    criterion = destination["criterion"].replace(_MODE, "True")
    if raid.minimum_unlock:
        criterion = criterion.replace(f"{_UNLOCK} >= {raid.minimum_unlock}", "True")
    return dungeon_criteria.evaluate(
        store, criterion, character=character, queries=queries
    )


def _weekly_condition():
    names = "+".join(
        f'GetAchievementVariable("neoHunterBoss{raid.boss}")' for raid in RAIDS
    )
    return f"({names}) >= 4"


def _expected(quest):
    if raid := BY_DAILY.get(quest):
        first_reward = 10441 + 3 * (quest - 5595)
        return (
            951,
            "",
            DAILY_ANCHOR,
            DAILY_PERIOD,
            (raid.objective,),
            (
                (first_reward, 17, [4000]),
                (first_reward + 1, 5, [20752, 1]),
                (first_reward + 2, 5, [32817, 10]),
            ),
            (),
        )
    if quest == WEEKLY:
        return (
            950,
            f"{_UNLOCK} >= 2",
            WEEKLY_ANCHOR,
            WEEKLY_PERIOD,
            (11562,),
            ((10480, 17, [10000]), (10481, 5, [20752, 4]), (10482, 5, [32817, 40])),
            ((807, _weekly_condition(), list(COUNTERS)),),
        )
    if quest == MILESTONE:
        return (
            953,
            "",
            0,
            0,
            (11566, 11567),
            ((10440, 2, [947]), (10488, 5, [32817, 50])),
            (
                (808, 'GetAchievementVariable("nbNeoBossDefeated") >= 13', [826]),
                (809, 'GetAchievementVariable("nbNeoRewardsClaimed") >= 13', [827]),
            ),
        )
    if CLAIM_FIRST <= quest <= CLAIM_LAST:
        claim = CLAIMS[quest - CLAIM_FIRST]
        return (
            954,
            "",
            0,
            0,
            (claim.objective,),
            tuple((key, 5, [item, 1]) for key, item in claim.rewards),
            (),
        )
    raise ValueError("Unsupported Neo raid quest")


def definition(db, quest, revision):
    """Load one native quest and keep its conditions, order and exact rewards."""
    expected = _expected(quest)
    row = db.execute(
        "SELECT data->'native' AS definition FROM native_quest_metadata_definitions "
        "WHERE revision=%s AND definition_id=%s",
        (revision, quest),
    ).fetchone()
    if row is None:
        raise ValueError("Missing original Neo raid quest")
    native = row["definition"]
    objectives = native["cjJ"]
    observed = (
        native["cjG"],
        native["cjI"],
        native["cjT"],
        native["cjU"],
        tuple(row["d"] for row in objectives),
        tuple((row["d"], row["aeV"], row["ckl"]) for row in native["cjK"]),
        tuple(
            (row["d"], row["ckm"], row["ckn"])
            for objective in objectives
            for row in objective["ckf"]
        ),
    )
    if (
        native["d"] != quest
        or native["native_class"] != "aJM"
        or native["aqb"] is not (quest >= MILESTONE)
        or (CLAIM_FIRST <= quest <= CLAIM_LAST and native["aHe"] != _MODE)
        or observed != expected
        or any(row["ckc"] or row["cke"] for row in objectives)
    ):
        raise ValueError("The installed Neo raid quest changed")
    return native


def recurring_index(definition, now_ms):
    """Use the original daily/weekly clocks, with no ordinary bounty override."""
    from . import recurring_missions

    if definition["d"] not in (*BY_DAILY, WEEKLY):
        raise ValueError("Neo raid milestone has no recurring cycle")
    timing = dict(definition, cjJ=[dict(row, ckf=[]) for row in definition["cjJ"]])
    return recurring_missions.cycle_index(
        timing,
        now_ms,
        policy="fixed_native_anchor_v1",
    )


def qualifying_originals(raid, room, dead_members):
    """Accept only the full exact original frozen final, never a bare breed kill."""
    if BY_DUNGEON.get(raid.dungeon) != raid or not room or not dead_members:
        return False
    occurrences = Counter()
    for actor in room["monsters"]:
        occurrences[actor["ref_id"]] += actor["count"]
    bosses = {actor["ref_id"] for actor in room["monsters"] if actor["role"] == "boss"}
    identities = {actor for actor, _ in dead_members}
    return (
        bosses == {raid.boss}
        and len(identities) == len(dead_members)
        and occurrences == Counter(reference for _, reference in dead_members)
    )


JONK_REFERENCE, JONK_ACTION, JONK_ROOT = 5816, 1421, 7186
CLAIM_FIRST, CLAIM_LAST = 5611, 5623
_CLAIM_REWARDS = (
    ((10427, 32713),),
    ((10428, 32714),),
    ((10429, 32715),),
    ((10430, 32705),),
    ((10431, 32716), (10487, 32720)),
    ((10432, 32717),),
    ((10433, 32781),),
    ((10434, 32706),),
    ((10435, 32782),),
    ((10436, 32779), (10486, 32721)),
    ((10437, 32780),),
    ((10438, 32707),),
    ((10439, 32719), (10489, 32840)),
)


@dataclass(frozen=True)
class JonkClaim:
    quest: int
    objective: int
    branch: int
    node: int
    terminal: int
    rewards: tuple

    @property
    def tier(self):
        return self.quest - CLAIM_FIRST + 1

    @property
    def predicate(self):
        criterion = f'GetAchievementVariable("nbNeoBossDefeated") >= {self.tier}\r\n'
        if self.tier > 1:
            criterion += f"and IsAchievementComplete({self.quest - 1})\r\n"
        return criterion + f"and not IsAchievementComplete({self.quest})"


CLAIMS = tuple(
    JonkClaim(CLAIM_FIRST + i, 11568 + i, branch, 7187 + i, terminal, rewards)
    for i, (branch, terminal, rewards) in enumerate(
        zip(
            (15315, 15317, *range(15333, 15344)),
            (15318, *range(15320, 15332)),
            _CLAIM_REWARDS,
            strict=True,
        )
    )
)


def native_claim_dialogue():
    """Attest Jonk's exact introductions and terminal conditions from the client."""
    from wakfu_server import npc_dialogue

    catalog = npc_dialogue.catalog()
    speaker = next((r for r in catalog["speakers"] if r["ref"] == JONK_REFERENCE), None)
    if speaker is None or speaker["actions"] != [
        dict(id=JONK_ACTION, type=4, criteria="")
    ]:
        raise ValueError("The installed Neo Jonk persona changed")
    nodes = catalog["node_index"]
    root = nodes[JONK_ROOT]
    if root["criteria"] != "IsAchievementComplete(5609) and GetInstanceId() <> 1476":
        raise ValueError("The installed Neo Jonk entrance changed")
    branches = {row["id"]: row for row in root["choices"]}
    for claim in CLAIMS:
        branch = branches.get(claim.branch)
        terminal_choices = nodes[claim.node]["choices"]
        if (
            branch is None
            or branch["type"] != 5
            or branch["criteria"] != claim.predicate
            or len(terminal_choices) != 1
            or terminal_choices[0]["id"] != claim.terminal
            or terminal_choices[0]["type"] != 8
            or terminal_choices[0]["criteria"] != claim.predicate
        ):
            raise ValueError("The installed Neo Jonk claim ladder changed")
    return nodes


def next_claim(won_dungeons, completed):
    """Read the true sequential ladder from distinct source-qualified victories."""
    won = frozenset(won_dungeons)
    if not won <= BY_DUNGEON.keys():
        raise ValueError("Neo Jonk cannot count another dungeon")
    for claim in CLAIMS:
        if claim.quest not in completed:
            if claim.tier <= len(won):
                return claim
            return None
    return None
