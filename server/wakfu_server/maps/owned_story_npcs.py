"""Native noncombat NPCs inside authenticated, owner-scoped story instances.

Templates carry explicit reviewed placements and native dialogue edges. Rendering
never advances a quest. A scoped dialogue can use a reviewed controller step,
mission toolkit event or the original qualified conversation.
"""

from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path

from wakfu_server import (
    npc_dialogue,
    npc_world,
    owned_story_controller,
    owned_story_refresh,
    owned_xelorium_rescue_choice,
)
from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.dungeon_achievement_authority import queries_from_state

SOURCE_FILES = {
    "citadel-chapel-1349-kali-ready.json": "69dc8b7afc51e81af52e080f94e318292a8a025a6721eb5801e672ea76bbb136",
    "citadel-chapel-1349-kali-report.json": "f19344d8dae680a111a3fb68561de16608cc1b289738d1b3019d59e824e95024",
    "zinit-vessel-1121-ullu-past-cryo-v2.json": "9965f035569b4651fee8f6828aa38b5607368cc9848c4de9f07cb48ad7ef60a5",
    "zinit-vessel-1121-ullu-past-archive.json": "287007ebb97c057b3dfe1b9e1a0fa5fb6fe22b6285c88a8862665a5cbe795f2d",
    "zinit-vessel-1121-ullu-present-chamber.json": "ef47ff98af0b5d1b774c0c57918cf6717615c1f36678d324c7abc4644dfbfa80",
    "zinit-vessel-1121-ullu.v2.json": "56856602603927f53ebdb751966dce2e3ed7b12fa7ee06821ce93bdc8ffe3904",
    "zinit-vessel-1121-ullu-sandglass.v2.json": "eae1b71e1509cda8b67f1182be7cbdc61fa57be0b6d3ce376ed8eebdcb6ed3cb",
    "xelorium-explorancient-house-919-day.json": "2a605ec659eff26dd9f1dfd640dff0a3b0934a64caac64b928a51ba7369429e5",
    "xelorium-explorancient-house-919-night.json": "b91d5bb48447d20e5e972b45aebe15febd21b50e3c7280048cfccc4771d1b508",
    "xelorium-present-rescue-935-chad.json": "ef4d7e6026aaca146044054f3e553418311958ceb457d28c49b92a47d210034e",
    "xelorium-present-rescue-935-pandora.json": "a1d6bbb4aadeee4a7e084bc52cdf919f2552529b09d67f9431c31480bd60c5e2",
    "enurado-trickree-847.json": "a25daae45403c991d6218c40d10a40845a991c8bf011b5e65cec6f7651e6700c",
    "enurado-embassy-864.json": "90d28a3f8b611633259694b2a94c0d3195eae4fc441e5dd3f5be860b68c2f55c",
    "bilbyza-stage-554-amulet-attendant.v4.json": "c3e9e6ba48db49fdec0600125e868592e3046d8ac31014510a021a3ac3add537",
    "nations-nemotilus-1098-nautilor.json": "57b2db187fd0015088181c30bac2ea2828a586100ab21cb88df5660ce596393a",
    "nations-nemotilus-merkator-1099-audience.json": "509b9f63243814a3dfe85cef621437d102f3fd346539286d6df90968959ad90c",
    "nations-heart-1102-mimi.json": "52c5cc73ac146aec1369b1963de2024a40f686c50856106db4fc9cb9c85d24f5",
    "nations-sufokia-hangar-1096-milo.json": "5f50027eaa979e0bfb02c0f8914bbc1f4a1dc5cab82e533a10a825ace48ea43b",
    "nations-sufokia-hangar-1096-fleebagh-fare.json": "dfd88bd634cc4e6ad5e294ae991f7538e887c3ffcfffa0bf528029694fe1466c",
    "nations-sufokia-hangar-1096-fleebagh-defense.json": "03bcf0e80cf423097bccfe9f277df5c458aa748e1abcd0dd7a835829c5356e5b",
    "nations-sufokia-hangar-1096-bwork-fare.json": "a0b4dfc819ced1af5c4203ee94fe5a0db2c66f842a14d87eadc8777a96861b9e",
    "nations-sufokia-hangar-1096-bwork-exam.json": "1fada4b7695bbd576993d95fd1ad861dc781f0584e8165d8fdc11c8d55d709a8",
    "nations-sufokia-hangar-1096-bwork-debrief.json": "9e6b17b819eabc8facb2e8d14ce4e84bdaba5022a7388b2b84ec34c0f7c0f786",
    "nations-sufokia-hangar-1096-nautilor-errand.json": "fd85484b4102028af93091e9a12be20a3d69684a9cead678096a57f275d21f14",
    "nations-sufokia-hangar-1096-nautilor-fare.json": "5b767cdd3a7c67c14cae0b2e9abd25dd840aa2285559f6ce495aa6dff23554a8",
    "nations-brakmar-factory-1063-tonguetwist.json": "165b3eb6eac09ceca58b2da93c339e1413d5bfd348bc27c78aabcf0ad6cc00c5",
    "nations-brakmar-factory-1063-skrapur.json": "a33cd707b463b7e2bff9d98137bec9603f25b5a07b9654946674d5d14df26804",
    "nations-brakmar-factory-1063-savhanna.json": "b3a54c2cd4c7f1ad8131dadb4e9ad193ea78921f3f1b76668c48fa34e6245635",
    "nations-brakmar-factory-1063-customs.json": "26eef4356cbe2af8e044adc87d90334203b98eb0d482cb97b4af1c3abd0bbeb0",
    "nations-brakmar-factory-1063-briefing.json": "91376335a1824871aeaf0c95bfc4a038986409a95c29a0f0396200c15c9a4ec2",
    "nations-brakmar-factory-1063-attempt.json": "92d05269171d97f10cc7b2edc1d8b3700adcd6e496e2d3bf9fb34a9f1a441152",
    "old-bonta-cemetery-1034-khan.json": "9ec80309c62dcfa86bf67e0624183af5381a4bd88182d1002c6afa78aecbb661",
    "old-bonta-cemetery-1034-mimi.json": "9ed1b5fa53e468b8f8ce52092a0f95a020153335af87db030388980fa5ecb009",
    "nations-aftermath-1117-ullu.json": "e825e4c725c4757847468f1a85a8432792c4568f9836e735dd5883e2f6b4da5a",
    "nations-aftermath-1117-milo.json": "4b7c59f6f9f694ade0b2d1a2804fb1ecd422c40f31c97b88101050d02fac83ee",
    "zinit-vessel-1121-ullu.json": "d964c11943301b8e591fd3036dbfabd943f42d0dec5d635fabe1334261787fde",
    "ohwymi-castuc-chief-1755.v2.json": "31045325e467eae7be283c8989684db5fb9d4ff0f9d6b20c2a404fd390733ce9",
    "ohwymi-village-chief-return-800.v2.json": "f39b2eb03d2e47aca59ee7919f8034d457608168f17af79111fb207be44ae9ce",
    "ohwymi-castuc-chief-terminal.v2.json": "0cecf33b90854fbeecb1dbd1f2473fb6c8c767d2a4b8626c73f6660c12c149c6",
    "ohwymi-castuc-chief-terminal.json": "c4ab30c32b0fca5e15ef3645705a7fd9afd82ee6f5488c0bcbda3152c8453b83",
    "saharach-spore-room-803-hand-in.json": "168e0ea638e324bcc0b9aaadb46bc4d32735fc8170373b2c871b0bf92b67320a",
    "saharach-spore-room-803-master.json": "c5884c4e92bf0e654c4c9e5e2577d04a8b6584d02f29f8f21ad011ed573a5741",
    "ohwymi-cemetery-chief-801.json": "b549eae1a5290bf63f486fa96eef7a7c918a3a177ce260f37651b6da5529f2fe",
    "ohwymi-village-chief-return-800.json": "3645be343cc6a14cce7f4fd9c9f351390736c46106d3aae2d55d3bfffa89ab6d",
    "ohwymi-castuc-chief-1755.json": "ba67842887b3720af5e155face97d62cee61dde5ab2f6090d5b2b19ec2e00041",
    "frigost-past-534.json": "6ccf6bab063bccb2d97f0b5235346b9cc13cabffa59e8f2a85cf8b24ac5dc25f",
    "frigost-freezz-536.json": "fe4d408e2b87c26ca598f5b5ecc139d1b46e661a1313287d489f8c09ecb3debd",
    "saharach-tavern-799-little-feet.json": "ad0cf11e646306ab5487f1a770d678ac2e6d5a68135577db8deac29e00538fd4",
    "wabbit-royal-temple-622-wa.json": "cc1ba20a536fe33892b6e93cfd2e5a2ab173581a068de854420e7e9e2ec664fc",
    "wild-temple-718-air.v2.json": "e320a6587f2cbce78e25b4a524ed1f832b60e8dec7c6ade674861296866dae12",
    "wild-temple-718-earth.v2.json": "8fc2c4732f1e2cf048c16853b23b9b2583208625f1c0fb20438afbece8735490",
    "wild-temple-718-fire.v2.json": "e83e76c1419fb3acfbc56ae00f21f14bdf4504bdf9c8983ef4688ad200740d7f",
    "wild-temple-718-water.v2.json": "cea6f055d346cba8eea52af0ccd393e2a6a4a804615893ca84817653845a498e",
    "wild-temple-718-air.json": "a62cc9d68aeeeff2c1c6ef6284855dc6394173475bab65cb50dc5c7c98afc61d",
    "wild-temple-718-earth.json": "7143503f20ced9016caa40d94d76e2276e995d5b13c6a33ca78b89469288304f",
    "wild-temple-718-fire.json": "11451cfb00e46012ba4c03f9f03f84822c51dabe8024d6ce6d2b90a8b2bc7d45",
    "wild-temple-718-water.json": "b70bbcb8ce7aee119840955c9a741bbd0e52d2a1db47130a1608ac5aaf3d89a1",
    "wild-estate-chief-726-return.json": "b8de8fb39a592e919d609291a85f3226397d2d4f5eef6a40f8620f21319d7d29",
    "wild-estate-sufokia-715-wool.json": "8d775b246563ec4a5c44f9520c14e8cb1eea645d4a48e8bde6ce3abd438d3afd",
    "wild-estate-chief-726.json": "b9decadf9644717a4f77c47e0731b333e0f3803825e18e74de34c331217ea1c5",
    "bilbyza-raft-557.dj-candidate.json": "74418428111449a1c9c407f1015e43fc3a4a13b9565b97857886be23f5bd0e75",
    "kelba-cave-952-2547.json": "08af60bead60cc656f0d5d14e47cf090f2aba9e64dc0f286c1005d5021fc8699",
    "kelba-cave-952-2548.json": "56c4462606e3d06ea9e9150eabab83e61ea77067c20156df78bbb7674559ce6c",
    "wild-estate-sufokia-715-start.json": "e24a1bce02e8a7baee0cd90e0e33dba8cc3b08f4a0c459c609f655c115f16a23",
    "wild-estate-sufokia-715-debrief.json": "3ab971df13090994807d0cf601d8a50601e7f939fd5fb3e64f22051adf9f2600",
    "whisper-prison-1299.json": "fb172803ccffde524e526af591bd14c4bccab49f4e75b3053e82415dbed677d0",
    "zinit-shore-980.json": "1047535930e661d5f6a843af80f3bd47fa73ad3844e1ca77baf132f63190bc16",
    "zinit-shore-980.v2.json": "53f227da6666eb12da6761f72b1ccb8b27d8031120cb0f937b0bc9c67fcc035f",
    "kelba-port-946.json": "d7696c464cee547e74a7eed5212b418be36495fd896bf4a342687718bb1f4803",
    "kelba-shop-945-late.json": "17b1e73ed4bebd9603269b83c42323a9dc6413700a3365557b2ecb32e9e520b8",
    "kelba-hideout-948.json": "873c89f2ebcaf723a67ebe316215d2a810db8310405ace05097ed4632ffc905e",
    "wabbit-royal-burrow-592-audience.json": "be997af5e509a643d8ddc8d89142f2a69a757f7e14c4f494bf67a5a6f09df357",
    "wabbit-royal-burrow-592-antidote.json": "37a253e0a84a431470ccf2bc0dbee86a8c8875b6b28447762a2977fd42cd0b4d",
}
# 065_dungeon_instances.sql allocates monotonically after this namespace base.
# Strip the fixed namespace by subtraction, never modulo/hash the actual ID.
INSTANCE_NAMESPACE = 1 << 57


@lru_cache(maxsize=1)
def profiles():
    result = []
    for filename, digest in SOURCE_FILES.items():
        path = Path(__file__).with_name("owned_story_npc_profiles") / filename
        source = path.read_bytes()
        if sha256(source).hexdigest() != digest:
            raise ValueError("Owned story NPC source has not been reviewed")
        profile = json.loads(source)
        if (
            profile.get("schema") != "owned-story-npcs-v1"
            or type(profile.get("id")) is not str
            or not profile["id"]
            or type(profile.get("controller_id")) is not str
            or any(
                type(profile.get(k)) is not int or profile[k] <= 0
                for k in ("map_id", "quest_id", "policy_version")
            )
            or not isinstance(profile.get("requires"), list)
            or any(type(flag) is not str or not flag for flag in profile["requires"])
            or "until" in profile
            and (
                not isinstance(profile["until"], list)
                or any(type(flag) is not str or not flag for flag in profile["until"])
            )
            or "render_requires" in profile
            and (
                not isinstance(profile["render_requires"], list)
                or any(
                    type(flag) is not str or not flag
                    for flag in profile["render_requires"]
                )
            )
            or not isinstance(profile.get("npcs"), list)
            or not profile["npcs"]
            or "running_only" in profile
            and type(profile["running_only"]) is not bool
            or "physical_visit" in profile
            and type(profile["physical_visit"]) is not bool
        ):
            raise ValueError("Invalid owned story NPC profile")
        for key in ("requires_objectives", "until_objectives"):
            values = profile.get(key, [])
            if (
                not isinstance(values, list)
                or any(
                    type(value) is not int or not 0 < value < 2**31 for value in values
                )
                or len(set(values)) != len(values)
            ):
                raise ValueError("Invalid owned dialogue quest objective stage")
        seen = set()
        for row in profile["npcs"]:
            direct = row.get("controller_reference") is not None
            identities = (
                ("template_id", "reference_id", "controller_reference")
                if direct
                else (
                    "template_id",
                    "reference_id",
                    "dialogue_root",
                    "choice_id",
                    "objective_id",
                )
            )
            if (
                any(type(row.get(k)) is not int or row[k] <= 0 for k in identities)
                or direct
                and row.get("action_type") not in (1, 4)
                or direct
                and row["controller_reference"] != row["reference_id"]
                or row["template_id"] >= 1024
                or row["template_id"] in seen
                or not isinstance(row.get("action_ids"), list)
                or len(row["action_ids"]) != 1
                or type(row["action_ids"][0]) is not int
                or type(row.get("action_criterion")) is not str
                or not row.get("provenance")
            ):
                raise ValueError("Invalid owned story NPC template")
            seen.add(row["template_id"])
            if direct and "choice_feedback" in row:
                raise ValueError("Owned dialogue feedback requires a conversation")
            if "settlement_feedback" in row:
                reply = row["settlement_feedback"]
                if (
                    direct
                    or not isinstance(reply, str)
                    or not reply.strip()
                    or not reply.isprintable()
                    or len(reply) > 240
                ):
                    raise ValueError(
                        "Owned settlement feedback requires a dialogue choice"
                    )
            if "action_feedback" in row:
                reply = row["action_feedback"]
                if (
                    not direct
                    or not isinstance(reply, str)
                    or not reply.strip()
                    or not reply.isprintable()
                    or len(reply) > 240
                ):
                    raise ValueError(
                        "Owned action feedback requires a direct story step"
                    )
            _kama_payment(row)
            _reviewed_item_payment(row)
            exchange = _item_turn_in(row)
            if row.get("controller_target_id") is not None and (
                not direct
                or row.get("action_type") != 1
                or row["controller_target_id"] != row["template_id"]
            ):
                raise ValueError(
                    "Owned native target requires its exact type1 template"
                )
            if "controller_choice_reference" in row and (
                direct
                or type(row["controller_choice_reference"]) is not int
                or row["controller_choice_reference"] != row["choice_id"]
                or not row.get("graph")
                or not (
                    row.get("native_guard_path")
                    or row.get("native_map_guard")
                    or row.get("native_chapel_choice")
                )
            ):
                raise ValueError(
                    "Owned story confirmation requires its exact guarded native choice"
                )
            if "native_map_guard" in row and (
                row["native_map_guard"] is not True
                or not row.get("controller_choice_reference")
                or row.get("native_guard_path")
                or exchange is not None
            ):
                raise ValueError(
                    "Native map guard requires a private controller choice"
                )
            if "native_chapel_choice" in row and (
                row["native_chapel_choice"] is not True
                or (profile["controller_id"], profile["map_id"], profile["quest_id"])
                != ("citadel-chapel-1349", 1349, 4985)
                or row.get("controller_choice_reference") not in (12589, 12593)
                or row.get("native_guard_path")
                or row.get("native_map_guard")
                or exchange is not None
                or row.get("kama_payment") is not None
                or row.get("reviewed_item_payment") is not None
            ):
                raise ValueError("Invalid native Kali chapel confirmation")
            completed_quest = row.get("native_completed_quest")
            if "native_completed_quest" in row and (
                row.get("native_map_guard") is not True
                or type(completed_quest) is not int
                or completed_quest <= 0
                or completed_quest == profile["quest_id"]
            ):
                raise ValueError("Native completion guard requires a prior quest")
            if "native_completed_objective" in row and (
                row.get("native_map_guard") is not True
                or type(row["native_completed_objective"]) is not int
                or row["native_completed_objective"] <= 0
                or row["native_completed_objective"] == row["objective_id"]
            ):
                raise ValueError("Native objective guard requires a prior objective")
        if profile.get("native_action_source") is not None:
            from wakfu_server import owned_story_npc_sources

            owned_story_npc_sources.catalog(profile)
        result.append(profile)
    return tuple(result)


def _kama_payment(row):
    amount = row.get("kama_payment")
    if "kama_payment" not in row:
        return None
    if (
        type(amount) is not int
        or not 0 < amount < 2**31
        or row.get("controller_choice_reference") != row["choice_id"]
        or "item_turn_in" in row
    ):
        raise ValueError("Invalid owned story native wallet payment")
    return amount


def _reviewed_item_payment(row):
    items = row.get("reviewed_item_payment")
    if "reviewed_item_payment" not in row:
        return ()
    if (
        not isinstance(items, list)
        or not 0 < len(items) <= 8
        or row.get("controller_choice_reference") != row["choice_id"]
        or "item_turn_in" in row
        or "kama_payment" in row
        or row["choice_type"] not in (7, 8)
    ):
        raise ValueError("Invalid owned dialogue item payment")
    seen = set()
    for item in items:
        if (
            not isinstance(item, dict)
            or set(item) != {"reference", "quantity", "consume"}
            or type(item["reference"]) is not int
            or not 0 < item["reference"] < 2**31
            or type(item["quantity"]) is not int
            or not 0 < item["quantity"] < 2**15
            or type(item["consume"]) is not bool
            or item["reference"] in seen
        ):
            raise ValueError("Malformed owned dialogue item payment")
        seen.add(item["reference"])
    return items


def _verify_reviewed_payment(character, items):
    from wakfu_server.combat_inventory_date_conditions import (
        complete_owned_item_quantity,
    )

    if any(
        complete_owned_item_quantity(character, (item["reference"],)) < item["quantity"]
        for item in items
    ):
        raise ValueError("You need the requested quest items to make this payment.")


def _settle_reviewed_payment(db, store, character, items):
    from wakfu_server.native_generic_rewards import _payment

    packets = []
    for item in items:
        if not item["consume"]:
            continue
        character, payment_packets, _ = _payment(
            db,
            store,
            character,
            {"group_cod": item["reference"], "group_coe": item["quantity"]},
        )
        packets.extend(payment_packets)
    return packets


def _wallet_balance(db, account_id):
    row = db.execute(
        "SELECT kamas FROM account_wallets WHERE account_id=%s", (account_id,)
    ).fetchone()
    return 0 if row is None else row["kamas"]


def _consume_wallet(db, account_id, amount):
    from wakfu_server.wire import account_kamas_update

    row = db.execute(
        "UPDATE account_wallets SET kamas=kamas-%s "
        "WHERE account_id=%s AND kamas>=%s RETURNING kamas",
        (amount, account_id, amount),
    ).fetchone()
    if row is None:
        raise ValueError("Insufficient kamas for the owned story payment")
    return 12753, account_kamas_update(row["kamas"])


def _item_turn_in(row):
    declaration = row.get("item_turn_in")
    if declaration is None:
        return None
    if (
        not isinstance(declaration, dict)
        or set(declaration) - {"payment_authority"}
        != {
            "reference",
            "quantity",
            "output_reference",
            "output_quantity",
            "required_objectives",
            "evidence",
        }
        or any(
            type(declaration[key]) is not int or declaration[key] <= 0
            for key in ("reference", "quantity", "output_reference", "output_quantity")
        )
        or declaration["quantity"] > 32767
        or declaration["output_quantity"] > 32767
        or not isinstance(declaration["required_objectives"], list)
        or any(
            type(value) is not int or value <= 0
            for value in declaration["required_objectives"]
        )
        or len(set(declaration["required_objectives"]))
        != len(declaration["required_objectives"])
        or not isinstance(declaration["evidence"], str)
        or not declaration["evidence"].strip()
        or "payment_authority" in declaration
        and declaration["payment_authority"] != "completed_objective"
    ):
        raise ValueError("Owned dialogue item exchange lacks reviewed finite authority")
    return declaration


def _sample_payment_authority(expression, required):
    from ast import And, BoolOp, Call, Constant, Expression, Name
    from wakfu_server.combat_local_criteria import parse_local_criterion

    root = parse_local_criterion(" ".join(expression.split()))
    pending = [root.body if isinstance(root, Expression) else root]
    prior = set()
    while pending:
        node = pending.pop()
        if isinstance(node, BoolOp) and isinstance(node.op, And):
            pending.extend(node.values)
        elif (
            isinstance(node, Call)
            and isinstance(node.func, Name)
            and node.func.id == "IsAchievementObjectiveComplete"
            and len(node.args) == 1
            and isinstance(node.args[0], Constant)
        ):
            prior.add(node.args[0].value)
    if not required or not set(required) <= prior:
        raise ValueError("Authored sample exchange lacks its native objective guard")


def actor_id(instance_id, template_id):
    if (
        type(instance_id) is not int
        or instance_id <= INSTANCE_NAMESPACE
        or type(template_id) is not int
        or not 0 < template_id < 1024
    ):
        raise ValueError("Invalid owned story NPC identity")
    ordinal = instance_id - INSTANCE_NAMESPACE
    identity = npc_world.MIN_ID + ordinal * 1024 + template_id
    if not npc_world.MIN_ID <= identity <= npc_world.MAX_ID:
        raise ValueError("Owned story NPC identity exceeds native range")
    return identity


def direct_action_placement(row):
    """Attest a source-declared native direct actor without inventing dialogue."""
    if row.get("controller_reference") is None:
        return False
    for profile in profiles():
        if profile["map_id"] != row.get("map_id"):
            continue
        for template in profile["npcs"]:
            if template.get("controller_reference") is None:
                continue
            if all(row.get(key) == value for key, value in template.items()):
                return row.get("actor_id") == actor_id(
                    row.get("instance_id"), template["template_id"]
                )
    return False


def dialogue_placement(row):
    """Attest a reviewed private dialogue template, never a public actor alias."""
    if row.get("controller_reference") is not None:
        return False
    for profile in profiles():
        if profile["map_id"] != row.get("map_id"):
            continue
        for template in profile["npcs"]:
            if template.get("controller_reference") is not None:
                continue
            if all(row.get(key) == value for key, value in template.items()):
                return row.get("actor_id") == actor_id(
                    row.get("instance_id"), template["template_id"]
                )
    return False


def _chapel_report_choices():
    return {(5334, choice) for choice in range(12593, 12596)} | {
        (5335, choice) for choice in range(12596, 12599)
    }


def _settlement_choice(row, node_id, choice_id):
    if row.get("native_chapel_choice") and row["choice_id"] == 12593:
        return (node_id, choice_id) in _chapel_report_choices()
    return (node_id, choice_id) == (
        row.get("binding_node_id", row["dialogue_root"]),
        row["choice_id"],
    )


def _add_choice_feedback(row, nodes, graph):
    """Allow reviewed root questions and farewells without changing settlement."""
    if "choice_feedback" not in row:
        return
    feedback = row["choice_feedback"]
    if not isinstance(feedback, dict) or not 0 < len(feedback) <= 8:
        raise ValueError("Invalid owned dialogue choice feedback")
    root = row["dialogue_root"]
    choices = {str(choice["id"]): choice for choice in nodes[root]["choices"]}
    for key, reply in feedback.items():
        choice = choices.get(key)
        if (
            choice is None
            or (root, choice["id"]) in graph
            or _settlement_choice(row, root, choice["id"])
            or row.get("exit_choice_id") == choice["id"]
            or not (
                choice["type"] == 1
                and isinstance(reply, str)
                and len(reply) <= 240
                and reply.strip()
                and reply.isprintable()
                or choice["type"] == 10
                and reply is None
            )
        ):
            raise ValueError(
                "Owned dialogue feedback requires a distinct native choice"
            )
        graph[root, choice["id"]] = None


def _chapel_action_guard(row, native, graph, roots):
    ready = row["choice_id"] == 12589
    action_id, root, objective, terminal = (
        (1178, 5332, 10253, 5332) if ready else (1179, 5333, 10254, 5334)
    )
    expected = (
        {(5332, 12589): None, (5332, 12590): None}
        if ready
        else {
            (5333, 12592): 5334,
            (5333, 12599): 5335,
            **{edge: None for edge in _chapel_report_choices()},
        }
    )
    speaker = next(value for value in native["speakers"] if value["ref"] == 5318)
    action = next(value for value in speaker["actions"] if value["id"] == action_id)
    if (
        row["reference_id"] != 5318
        or row["action_ids"] != [action_id]
        or row["objective_id"] != objective
        or row.get("binding_node_id") != terminal
        or row["dialogue_root"] != root
        or roots != [root]
        or graph != expected
        or action["type"] != 4
        or action["criteria"] != row["action_criterion"]
    ):
        raise ValueError("Owned Kali chapel choice differs from its native action")
    return action["criteria"]


def _dialogue_contract(profile, row, native):
    """Compile a bounded native graph with one source-qualified terminal fact."""
    nodes = native["node_index"]
    root = row["dialogue_root"]
    edges = row.get("graph")
    if edges is None:
        allowed = [row["choice_id"]]
        if row.get("exit_choice_id") is not None:
            allowed.append(row["exit_choice_id"])
        return {(root, choice): None for choice in allowed}, [root], root, ""
    if (
        not isinstance(edges, list)
        or not edges
        or len(edges) > 128
        or any(
            not isinstance(edge, list)
            or len(edge) != 3
            or any(type(value) is not int for value in edge)
            for edge in edges
        )
    ):
        raise ValueError("Invalid owned native dialogue graph")
    graph = {}
    for node_id, choice_id, target in edges:
        if (
            node_id not in nodes
            or target != 0
            and target not in nodes
            or not any(c["id"] == choice_id for c in nodes[node_id]["choices"])
            or (node_id, choice_id) in graph
        ):
            raise ValueError("Owned dialogue edge differs from native source")
        graph[node_id, choice_id] = target or None
    from wakfu_server.native_npc_roots import validate
    from wakfu_server.achievements.conversation_story_authoring import (
        native_objective_authority,
    )
    from wakfu_server.achievements.conversation_authoring import objective_predicates

    roots = list(validate(row.get("native_opening_roots", [root]), nodes))
    if root not in roots:
        raise ValueError("Owned dialogue lacks its native default greeting")
    reachable, pending = set(), list(roots)
    while pending:
        current = pending.pop()
        if current in reachable:
            continue
        reachable.add(current)
        pending.extend(
            target
            for (source, _), target in graph.items()
            if source == current and target is not None
        )
    if any(node_id not in reachable for node_id, _ in graph):
        raise ValueError("Owned dialogue graph contains a disconnected edge")
    terminal = row.get("binding_node_id", root)
    choice = next(
        (
            c
            for c in nodes.get(terminal, {}).get("choices", [])
            if c["id"] == row["choice_id"]
        ),
        None,
    )
    if choice is None or graph.get((terminal, row["choice_id"]), -1) is not None:
        raise ValueError("Owned dialogue fact requires its exact terminal choice")
    if "qualified_public_actor" in row:
        # The native running choice is backed by a published conversation
        # binding, rechecked with its full graph and placement at settlement.
        if choice["criteria"] != f"IsAchievementRunning({profile['quest_id']})":
            raise ValueError("Owned conversation lost its native running guard")
        return graph, roots, terminal, choice["criteria"]
    if row.get("native_chapel_choice"):
        return graph, roots, terminal, _chapel_action_guard(row, native, graph, roots)
    if row.get("native_map_guard"):
        map_guard = f"GetInstanceId()=={profile['map_id']}"
        completed_quest = row.get("native_completed_quest")
        if completed_quest is not None:
            map_guard += f" and IsAchievementComplete({completed_quest})"
        completed_objective = row.get("native_completed_objective")
        if completed_objective is not None:
            map_guard += (
                f" and IsAchievementObjectiveComplete({completed_objective})"
                f" and not IsAchievementObjectiveComplete({row['objective_id']})"
            )
        if roots != [root] or "".join(
            nodes[root].get("criteria", "").split()
        ) != "".join(map_guard.split()):
            raise ValueError("Owned dialogue differs from its native map guard")
        # This guard attests the native scene. The private controller owns the
        # running quest and credits its objective only on the accepted choice.
        guard = f"{map_guard} and IsAchievementRunning({profile['quest_id']})"
        return graph, roots, terminal, guard
    expression, guard = native_objective_authority(
        {"native_guard_path": row.get("native_guard_path")},
        nodes[terminal],
        choice,
        nodes,
        {"row": {"dialogue_root": root}, "graph": edges, "native_opening_roots": roots},
        {"graph": []},
    )
    amount = _kama_payment(row)
    if amount is not None:
        native_payment = f"GetKamasCount() >= {amount} or IsHero()"
        if (
            choice["criteria"] != native_payment
            or expression.count(native_payment) != 1
        ):
            raise ValueError(
                "Owned wallet payment differs from its native confirmation"
            )
        # Money is checked separately against the actual locked owner wallet.
        # The original alternative is for companion Heroes, ineligible here.
        expression = expression.replace(native_payment, "True")
    exchange = _item_turn_in(row)
    objective_authority = (
        exchange is not None
        and exchange.get("payment_authority") == "completed_objective"
    )
    if objective_authority:
        _sample_payment_authority(expression, exchange["required_objectives"])
    objective, payment = objective_predicates(
        expression,
        profile["quest_id"],
        {row["objective_id"]},
        payment=exchange is not None and not objective_authority,
        single_objective=True,
    )
    expected_payment = (
        None
        if exchange is None or objective_authority
        else (exchange["reference"], exchange["quantity"])
    )
    if objective != row["objective_id"] or payment != expected_payment:
        raise ValueError("Owned dialogue terminal lacks native quest authority")
    return graph, roots, terminal, guard


def _emote_guards(step, objectives=()):
    """Match only a speaker whose entire action guard is the emote objective."""
    if step.get("kind") != "emote_performed":
        return set()
    return {
        f"IsAchievementObjectiveComplete({effect['objective_id']})"
        for effect in step["effects"]
        if effect["kind"] == "quest_objective"
        and effect["objective_id"] not in objectives
    }


def _rows(db, store, character, *, rendering=False):
    candidates = [p for p in profiles() if p["map_id"] == character.get("map_id")]
    if not candidates or not character.get("instance_id"):
        return []
    if not owned_story_controller.recognizes_instance(db, character["instance_id"]):
        return []
    selected, completed = owned_story_controller._scope(
        db, store, character, check_position=not rendering
    )
    version = db.execute(
        "SELECT context_policy_version FROM dungeon_instances WHERE instance_id=%s",
        (character["instance_id"],),
    ).fetchone()
    if version is None or (
        not rendering and owned_story_refresh.pending(db, store, character) is not None
    ):
        return []
    state = storage.load_locked(db, character["id"])
    from wakfu_server import owned_story_auto_start

    result = []
    objectives = set(state["objectives"])
    # A relay can start the audience quest before the player signals the
    # herald. Keep bootstrap and live rendering in sync across reselection.
    hidden = set()
    if rendering:
        for step in selected.get("steps", ()):
            if step.get("kind") == "emote_performed":
                hidden.update(_emote_guards(step, objectives))
    for profile in candidates:
        if not rendering and (
            not set(profile.get("requires_objectives", ())) <= objectives
            or set(profile.get("until_objectives", ())) & objectives
        ):
            continue
        if (
            selected["id"] != profile["controller_id"]
            or version["context_policy_version"] != profile["policy_version"]
            or not set(
                profile.get("render_requires", profile["requires"])
                if rendering
                else profile["requires"]
            )
            <= completed
        ):
            continue
        running = profile["quest_id"] in state["running"]
        rescue_choice = owned_xelorium_rescue_choice.offers(profile, state)
        if profile.get("running_only") and not running and not rescue_choice:
            continue
        visible = not (set(profile.get("until", ())) & completed) and (
            profile.get("physical_visit", False)
            or running
            or rescue_choice
            or profile["quest_id"] in state["completed"]
        )
        if not owned_story_auto_start.retry_speaker_visible(
            db, character["instance_id"], profile, visible=visible, running=running
        ):
            continue
        for template in profile["npcs"]:
            if hidden and template["action_criterion"] in hidden:
                continue
            row = dict(
                template,
                actor_id=actor_id(character["instance_id"], template["template_id"]),
                map_id=character["map_id"],
                instance_id=character["instance_id"],
                enabled=True,
            )
            result.append((profile, row, state))
    # One real actor can serve successive native quest branches. Publish and
    # dispatch the running branch before its completed physical-visit provider.
    result.sort(key=lambda item: item[0]["quest_id"] not in item[2]["running"])
    unique = {}
    for item in result:
        unique.setdefault(item[1]["actor_id"], item)
    return list(unique.values())


def rows(db, store, character, *, rendering=False):
    """Return genuine current instance rows for ordinary scene publication."""
    return [row for _, row, _ in _rows(db, store, character, rendering=rendering)]


def actors_before_ready(db, store, character, selected, step_id):
    """Snapshot visible identities only for steps that can unlock a speaker."""
    guards = next(
        (
            _emote_guards(step)
            for step in selected.get("steps", ())
            if step["id"] == step_id
        ),
        set(),
    )
    if not any(
        profile["controller_id"] == selected["id"]
        and profile["map_id"] == character["map_id"]
        and (
            step_id in profile.get("render_requires", profile["requires"])
            or (
                guards
                and any(row["action_criterion"] in guards for row in profile["npcs"])
            )
        )
        for profile in profiles()
    ):
        return None
    return {row["actor_id"] for row in rows(db, store, character, rendering=True)}


def spawn_packets(
    db,
    store,
    character,
    *,
    native=None,
    language="es",
    context_bootstrap=False,
    known_actor_ids=(),
):
    """Publish missing actors at bootstrap or on authenticated arrival.

    Only the generation-authenticated World bootstrap may request rendering
    during a pending refresh. Talk and cinematic argument resolution retain
    their refresh acknowledgment requirement.
    """
    from wakfu_server import owned_story_npc_sources

    return [
        npc_world.spawn(
            row,
            owned_story_npc_sources.catalog(profile, native),
            language,
            enabled_actions=row["action_ids"],
        )
        for profile, row, _ in _rows(db, store, character, rendering=context_bootstrap)
        if row["actor_id"] not in known_actor_ids
    ]


def _nearby(character, row):
    return npc_world.nearby(character, row)


def _locked(store, db, account_id, generation, character, identity, action_id=None):
    db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
    store.lock_character(db, account_id, generation, character["id"], selected=True)
    current = store.character(account_id, character["id"], db)
    if current is None or current.get("account_id") != account_id:
        raise ValueError("Owned story NPC lost its selected owner")
    from wakfu_server.environment_interactions import _guard

    _guard(db, current["id"])
    selected = next(
        (item for item in _rows(db, store, current) if item[1]["actor_id"] == identity),
        None,
    )
    if selected is None or not _nearby(current, selected[1]):
        raise ValueError("Owned story NPC is unavailable or outside interaction range")
    if action_id is not None and action_id not in selected[1]["action_ids"]:
        raise ValueError("Unavailable owned story NPC action")
    return current, *selected


def _criterion(store, character, state, text, *, wallet=None, target=None):
    from wakfu_server import quest_npc

    authority = queries_from_state(state)
    if 'GetX("target")' in text:
        x = None if target is None else target.get("x")
        if (
            type(x) is not int
            or target.get("map_id") != character["map_id"]
            or target.get("instance_id") != character["instance_id"]
        ):
            raise ValueError("Missing owned dialogue target position")
        text = text.replace('GetX("target")', str(x))
    # Both dialogue entry points lock the selected owner and reject active combat.
    authority["IsInFight"] = lambda: False
    if "GetKamasCount()" in text:
        if type(wallet) is not int or wallet < 0:
            raise ValueError("Missing selected-owner wallet authority")
        text = text.replace("GetKamasCount()", str(wallet))
        authority["IsHero"] = lambda: False
    return quest_npc._criterion(store, character, text, authority)


def begin(store, account_id, generation, character, identity, action_id):
    with store.connection() as db:
        current, profile, row, state = _locked(
            store, db, account_id, generation, character, identity, action_id
        )
        from wakfu_server import owned_story_npc_sources

        native = owned_story_npc_sources.catalog(profile)
        speaker = next(
            value for value in native["speakers"] if value["ref"] == row["reference_id"]
        )
        action = next(value for value in speaker["actions"] if value["id"] == action_id)
        if row.get("controller_reference") is not None:
            if (
                action["type"] != row.get("action_type", 4)
                or action["criteria"] != row["action_criterion"]
                or not _criterion(store, current, state, action["criteria"])
            ):
                raise ValueError(
                    "Owned story NPC action differs from its original native producer"
                )
            from wakfu_server import owned_story_mechanics

            selected, completed = owned_story_controller._scope(db, store, current)
            if (
                owned_story_controller.pending_scene(
                    db, store, current, selected, completed
                )
                is not None
            ):
                raise ValueError(
                    "Owned story NPC action is waiting for its native cinematic"
                )
            if row.get("controller_target_id") is not None:
                from wakfu_server import owned_story_npc_targets

                return None, owned_story_npc_targets.settle(
                    db,
                    store,
                    current,
                    selected,
                    completed,
                    profile,
                    row,
                    actor_id=identity,
                    action_id=action_id,
                    executor=owned_story_mechanics.executor(selected),
                )
            activation = owned_xelorium_rescue_choice.settle(
                db, store, current, profile, row, state, action_id=action_id
            )
            outcome = owned_story_controller._settle(
                db,
                store,
                current,
                selected,
                completed,
                kind="npc_spoken",
                reference=row["controller_reference"],
                evidence=dict(
                    actor_id=identity,
                    native_reference=row["reference_id"],
                    action_id=action_id,
                ),
                apply_effects=owned_story_mechanics.executor(selected),
            )
            if activation:
                owned_xelorium_rescue_choice.verify_completion(
                    db, current, profile, outcome
                )
                from wakfu_server.combat_monster_world import remove_message

                retired = [
                    actor_id(current["instance_id"], npc["template_id"])
                    for branch in profiles()
                    if owned_xelorium_rescue_choice.offers(branch, state)
                    for npc in branch["npcs"]
                ]
                outcome["packets"].append(remove_message(sorted(retired)))
            elif (
                outcome.get("step") in profile.get("until", ())
                and any(opcode == 13411 for opcode, _ in outcome["packets"])
                and not any(
                    npc["actor_id"] == identity
                    for npc in rows(db, store, current, rendering=True)
                )
            ):
                # An owner-only scene can create its own copy of the speaker.
                # Retire the expired placement before Lua starts, preserving
                # actors still visible on another branch or used as arguments.
                from wakfu_server.combat_monster_world import remove_message

                scenes = [
                    effect
                    for step in selected["steps"]
                    if step["id"] == outcome["step"]
                    for effect in step["effects"]
                    if effect["kind"] == "scenario_event"
                ]
                if scenes and all(
                    effect.get("arguments") == ["owner"] for effect in scenes
                ):
                    outcome["packets"].insert(0, remove_message([identity]))
            if outcome.get("applied") and row.get("action_feedback"):
                from wakfu_server.ecology_feedback import information

                outcome["packets"].append(information(row["action_feedback"]))
            return None, activation + outcome["packets"]
        graph, roots, terminal, terminal_guard = _dialogue_contract(
            profile, row, native
        )
        _add_choice_feedback(row, native["node_index"], graph)
        node = native["node_index"][terminal]
        choice = next(
            value for value in node["choices"] if value["id"] == row["choice_id"]
        )
        if (
            action["criteria"] != row["action_criterion"]
            or choice["type"] != row["choice_type"]
            or not _criterion(store, current, state, action["criteria"])
        ):
            raise ValueError("Owned story dialogue differs from its native contract")
        exit_choice = next(
            (
                value
                for value in node["choices"]
                if value["id"] == row.get("exit_choice_id")
            ),
            None,
        )
        if row.get("exit_choice_id") is not None and (
            exit_choice is None
            or exit_choice["type"] != 10
            or exit_choice["criteria"] != row["exit_criterion"]
        ):
            raise ValueError("Owned story return choice differs from native source")
        allowed_nodes = (
            set(roots)
            | {n for n, _ in graph}
            | {n for n in graph.values() if n is not None}
        )
        npc_dialogue.add_native_exits(graph, native["node_index"], allowed_nodes)
        wallet = (
            _wallet_balance(db, account_id) if _kama_payment(row) is not None else None
        )
        context = [current, row, state, wallet]
        session = npc_dialogue.DialogueSession(
            native["node_index"],
            graph,
            authorize_node=lambda candidate: context[0] is not None
            and _criterion(
                store,
                context[0],
                context[2],
                candidate.get("criteria", ""),
                wallet=context[3],
                target=context[1],
            ),
            authorize_choice=lambda candidate: context[0] is not None
            and any(choice == candidate["id"] for _, choice in graph)
            and _criterion(
                store,
                context[0],
                context[2],
                candidate.get("criteria", ""),
                wallet=context[3],
                target=context[1],
            )
            and (
                candidate["id"] != row["choice_id"]
                and not (
                    row.get("native_chapel_choice")
                    and row["choice_id"] == 12593
                    and candidate["id"] in range(12593, 12599)
                )
                or not terminal_guard
                or _criterion(
                    store,
                    context[0],
                    context[2],
                    terminal_guard,
                    wallet=context[3],
                    target=context[1],
                )
            )
            and (
                candidate["id"] != row["choice_id"]
                or _item_turn_in(row) is None
                or set(_item_turn_in(row)["required_objectives"])
                <= set(context[2]["objectives"])
            ),
        )
        from wakfu_server.native_npc_roots import select

        opening = select(
            roots,
            native["node_index"],
            available=lambda text: _criterion(store, current, state, text, target=row),
        )
        packet = session.open(
            opening,
            identity,
            lambda speaker, root: context[0] is not None
            and speaker == identity
            and root in allowed_nodes
            and _nearby(context[0], context[1]),
        )
        session.owned_story_npc = dict(
            actor_id=identity,
            action_id=action_id,
            profile_id=profile["id"],
            owner_id=current["id"],
            account_id=account_id,
        )
        session.owned_story_npc_context = context
        context[0] = None
        return session, [packet]


def _qualified_reply(db, store, current, session, profile, row, state, request):
    """Reuse an active public binding only at its identical private location."""
    from dataclasses import replace
    from wakfu_server import quest_npc
    from wakfu_server.achievements import conversation

    published = quest_npc.publication(db)
    if published is None:
        raise ValueError("Missing published conversation")
    public, item = quest_npc._row(db, row["qualified_public_actor"], published)
    key = (
        row["reference_id"],
        row["action_ids"][0],
        request["node_id"],
        request["choice_id"],
    )
    signature = conversation.placement_signature(public)
    binding = quest_npc.select_binding(
        published[2], key, state, placement_sha256=signature
    )
    if (
        binding is None
        or binding.quest_id != profile["quest_id"]
        or binding.objective_id != row["objective_id"]
        or binding.placement_sha256 != signature
        or public["instance_id"] != 0
        or item["quest_id"] != binding.quest_id
        or item["activation_policy"] != "already_running"
        or item["graph"] != row["graph"]
        or item.get("interaction_anchor") != row.get("interaction_anchor")
        or conversation.placement_signature(
            dict(row, actor_id=public["actor_id"], instance_id=0)
        )
        != signature
        or not dialogue_placement(row)
        or any(
            (
                entry["reference_id"],
                entry["action_id"],
                entry["node_id"],
                entry["choice_id"],
            )
            == key
            for entry in published[0].get("turnins", ())
        )
    ):
        raise ValueError("Private speaker differs from the published conversation")
    # The conversation adapter authenticates the offered choice against the
    # actual private actor. Its quest receipt is shared with the public visit.
    return conversation.settle(
        db,
        store,
        current,
        session,
        replace(binding, placement_sha256=conversation.placement_signature(row)),
        published[1][binding.quest_id],
        speaker_row=row,
        **request,
    )["packets"]


def choose(store, account_id, generation, character, session, body):
    request = npc_dialogue.decode_request(12058, body)
    proof = session.owned_story_npc
    if (proof["owner_id"], proof["account_id"]) != (character["id"], account_id):
        raise ValueError("Owned story dialogue changed owner")
    previous = (
        session.node_id,
        session.speaker_id,
        session.authorize_speaker,
        session.previous_choice_id,
    )
    context = session.owned_story_npc_context
    try:
        with store.connection() as db:
            current, profile, row, state = _locked(
                store,
                db,
                account_id,
                generation,
                character,
                proof["actor_id"],
                proof["action_id"],
            )
            if profile["id"] != proof["profile_id"]:
                raise ValueError("Owned story NPC profile changed")
            amount = _kama_payment(row)
            wallet = None if amount is None else _wallet_balance(db, account_id)
            context[:] = [current, row, state, wallet]
            exchange = _item_turn_in(row)
            paid = exchange is not None and (
                request["node_id"] == row.get("binding_node_id", row["dialogue_root"])
                and request["choice_id"] == row["choice_id"]
            )
            terminal = _settlement_choice(row, request["node_id"], request["choice_id"])
            reviewed_items = _reviewed_item_payment(row) if terminal else ()
            if reviewed_items:
                _verify_reviewed_payment(current, reviewed_items)
            paid_packets = []
            qualified = "qualified_public_actor" in row and terminal
            if qualified:
                if profile["quest_id"] not in state["running"]:
                    raise ValueError("Owned conversation requires its running quest")
                paid_packets.extend(
                    _qualified_reply(
                        db, store, current, session, profile, row, state, request
                    )
                )
            if paid:
                from wakfu_server.achievements import (
                    conversation,
                    conversation_turnin,
                    service,
                )

                if not set(exchange["required_objectives"]) <= set(state["objectives"]):
                    raise ValueError(
                        "Owned dialogue exchange requires its earned prerequisites"
                    )
                definition = mission_toolkit.definitions(
                    db, {"activations": [{"quest_id": profile["quest_id"]}]}
                )[profile["quest_id"]]
                if not set(exchange["required_objectives"]) <= {
                    objective["d"] for objective in definition["cjJ"]
                }:
                    raise ValueError(
                        "Owned dialogue exchange prerequisites are not native"
                    )
                if exchange.get("payment_authority") == "completed_objective":
                    from wakfu_server import owned_story_resource_slots

                    selected, _ = owned_story_controller._scope(db, store, current)
                    samples = owned_story_resource_slots._template(selected)
                    if (
                        samples is None
                        or samples.get("sample_exchange", {}).get("product_reference")
                        != exchange["reference"]
                        or samples["quest_id"] != profile["quest_id"]
                        or samples["objective_id"]
                        not in exchange["required_objectives"]
                        or exchange["quantity"] != len(samples["placements"])
                    ):
                        raise ValueError(
                            "Owned dialogue exchange lacks its actual sample trial"
                        )
                    reward_items = [
                        award["ckl"]
                        for award in definition["cjK"]
                        if award["aeV"] == 5
                        and award["ckl"][0] == exchange["output_reference"]
                    ]
                    if reward_items != [
                        [exchange["output_reference"], exchange["output_quantity"]]
                    ]:
                        raise ValueError(
                            "Owned dialogue exchange lacks its native objective reward"
                        )
                binding = conversation.QualifiedConversation(
                    profile["quest_id"],
                    row["objective_id"],
                    row["reference_id"],
                    proof["action_id"],
                    request["node_id"],
                    request["choice_id"],
                    conversation.placement_signature(row),
                    conversation._digest(definition),
                )
                outcome = conversation_turnin.settle(
                    db,
                    store,
                    current,
                    session,
                    binding,
                    definition,
                    conversation_turnin.TurnInRequirement(
                        exchange["reference"], exchange["quantity"]
                    ),
                    node_id=request["node_id"],
                    choice_id=request["choice_id"],
                    speaker_row=row,
                )
                paid_packets.extend(outcome["packets"])
                if (
                    outcome["applied"]
                    and exchange.get("payment_authority") != "completed_objective"
                ):
                    storage.enqueue_reward(
                        db,
                        current["id"],
                        profile["quest_id"],
                        "owned-dialogue-exchange:" + profile["id"],
                        "item",
                        {
                            "aeV": 5,
                            "ckl": [
                                exchange["output_reference"],
                                exchange["output_quantity"],
                            ],
                            "reviewed_dialogue_source": profile["id"],
                        },
                    )
                    paid_packets.extend(service.drain_rewards(db, store, current))
            packet = session.choose(request["node_id"], request["choice_id"])
            packets = paid_packets + ([] if packet is None else [packet])
            if packet is not None and request["node_id"] == row["dialogue_root"]:
                reply = row.get("choice_feedback", {}).get(str(request["choice_id"]))
                if reply is not None:
                    from wakfu_server.ecology_feedback import information

                    packets.append(information(reply))
            story_confirmed = False
            if (
                packet is not None
                and terminal
                and profile["quest_id"] in state["running"]
            ):
                if row.get("controller_choice_reference") is not None:
                    # The guarded confirmation starts a mechanic; its native
                    # objective remains unearned until that mechanic succeeds.
                    from wakfu_server import owned_story_mechanics

                    selected, completed = owned_story_controller._scope(
                        db, store, current
                    )
                    outcome = owned_story_controller._settle(
                        db,
                        store,
                        current,
                        selected,
                        completed,
                        kind="npc_spoken",
                        reference=row["controller_choice_reference"],
                        evidence=dict(
                            actor_id=proof["actor_id"],
                            action_id=proof["action_id"],
                            node_id=request["node_id"],
                            choice_id=request["choice_id"],
                        ),
                        apply_effects=owned_story_mechanics.executor(selected),
                    )
                    if (amount is not None or reviewed_items) and outcome["applied"]:
                        if (
                            row["objective_id"]
                            not in storage.load_locked(db, current["id"])["objectives"]
                        ):
                            raise ValueError(
                                "Owned payment did not earn its qualified objective"
                            )
                        if amount is not None:
                            packets.append(_consume_wallet(db, account_id, amount))
                        elif reviewed_items:
                            packets.extend(
                                _settle_reviewed_payment(
                                    db, store, current, reviewed_items
                                )
                            )
                    packets += outcome["packets"]
                    # A newly accepted confirmation can retry the same genuine
                    # available group after a loss without repeating its step.
                    story_confirmed = True
                elif not paid and not qualified:
                    packets += mission_toolkit.settle(
                        db,
                        store,
                        current,
                        f"owned-story-npc:{current['instance_id']}:{profile['id']}:{row['template_id']}:{row['choice_id']}",
                        "npc_spoken",
                        row["objective_id"],
                    )
            settled_reply = row.get("settlement_feedback")
            if (
                settled_reply
                and terminal
                and packet is not None
                and row["objective_id"] not in state["objectives"]
                and row["objective_id"]
                in storage.load_locked(db, current["id"])["objectives"]
            ):
                from wakfu_server.ecology_feedback import information

                packets.append(information(settled_reply))
            if packet is not None and request["choice_id"] == row.get("exit_choice_id"):
                from wakfu_server.ecology_feedback import information

                packets.append(information("You can leave through the return portal."))
            return dict(
                packets=packets,
                story_confirmed=story_confirmed,
                character=store.character(account_id, character["id"], db),
            )
    except Exception:
        (
            session.node_id,
            session.speaker_id,
            session.authorize_speaker,
            session.previous_choice_id,
        ) = previous
        raise
    finally:
        context[0] = None


def recognizes(store, opcode, body, session, character):
    if opcode == 12058:
        return session is not None and hasattr(session, "owned_story_npc")
    if opcode != 13222 or len(body) != 16:
        return False
    identity, action = npc_world.decode_interaction(body)
    if type(character.get("instance_id")) is not int or character["instance_id"] <= 0:
        return False
    # Recognition is syntactic only; the handler flushes pending movement before
    # authenticating the lease, membership, flags and current interaction range.
    return any(
        profile["map_id"] == character.get("map_id")
        and any(
            identity == actor_id(character["instance_id"], row["template_id"])
            and action in row["action_ids"]
            for row in profile["npcs"]
        )
        for profile in profiles()
    )


def argument_actor(db, store, character, reference):
    selected = [
        row for row in rows(db, store, character) if row["reference_id"] == reference
    ]
    if len(selected) != 1:
        raise ValueError("Owned story argument lacks its actual scoped NPC")
    return selected[0]["actor_id"]


def argument_target(db, store, character, target):
    selected = [
        row
        for row in rows(db, store, character)
        if row.get("controller_target_id") == target
    ]
    if len(selected) != 1:
        raise ValueError("Owned story target argument lacks its unique scoped NPC")
    return selected[0]["actor_id"]
