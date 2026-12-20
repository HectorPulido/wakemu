"""Compile or publish reviewed NPC conversation archetypes, never player state.

Compile with a native ExportNativeQuestDefinitions JSON (optionally gzip) and
the existing conversation source. Publication requires the exact reviewed
source attestation and an additive predecessor; existing actors are preserved.
"""

import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path

from psycopg.types.json import Jsonb

from wakfu_server.achievements import (
    conversation,
    conversation_authoring,
    conversation_story_authoring,
)
from wakfu_server import quest_npc
from wakfu_server.postgres import Database

# Exact revisions containing reviewed changes to existing conversation replies.
_REVIEWED_REPLY_REVISIONS = {
    (
        "1f4662402bf0368c8a4e49fd39266e95ca0812f12bbb075a2bb3e44c0d7b0749",
        "ff99176891eee87f86745d50ef86b1aab4b9156373891d925552c6db06f3b076",
    ),
    (
        "ff99176891eee87f86745d50ef86b1aab4b9156373891d925552c6db06f3b076",
        "750342919243d9f6c8b7f3dbf51ada1b2926993a11c3883137bbf41bd65c5dde",
    ),
    (
        "750342919243d9f6c8b7f3dbf51ada1b2926993a11c3883137bbf41bd65c5dde",
        "22fbfb0c1c7938730a15c02f0a49e12e6d338b7be3f9155137553edfbf3d4bbf",
    ),
    (
        "22fbfb0c1c7938730a15c02f0a49e12e6d338b7be3f9155137553edfbf3d4bbf",
        "b34b45f666e19d9ea3cc7631ce28e66b3a75ad7e6a7c837254b9939bf6a38440",
    ),
    (
        "b34b45f666e19d9ea3cc7631ce28e66b3a75ad7e6a7c837254b9939bf6a38440",
        "388c1ab7d8d3c0d836bf36ab6aca41fa9116c6ff05c2edb99bdaa5d173c0da26",
    ),
    (
        "388c1ab7d8d3c0d836bf36ab6aca41fa9116c6ff05c2edb99bdaa5d173c0da26",
        "274cb2c17e6ead8503d3738407116c81be682251d7fb09c23d762643c02c861a",
    ),
    # Magnum assigns the sheep pen after 2707 and Rockwool after 2709.
    (
        "274cb2c17e6ead8503d3738407116c81be682251d7fb09c23d762643c02c861a",
        "34b6c97ebbf06d5502a84154c0be1b5dbf508c6a4f551ce05367e5bff415b711",
    ),
    # The same two Magnum replies when upgrading directly from 9076d347
    # to the cumulative national contracts and Latatouille audience.
    (
        "274cb2c17e6ead8503d3738407116c81be682251d7fb09c23d762643c02c861a",
        "c3d6b7b4480c698e2e7c6e1768cb6ed87cbaa0320624efc9f4b920fe3a497832",
    ),
    (
        "2a97425d1b487098d1404dc6e29ccb29e96c51ea5ac6135d414631a29a00e37a",
        "0e411f95ec714bae60b9518aba2eb3845821f0e26e66e4f5a54dca1a8fcb2822",
    ),
}


def preserves(previous, current):
    """Permit additive definitions/edges/stages while pinning actor identity."""
    if type(previous) is not dict or type(current) is not dict:
        return False
    for key, old in previous.items():
        if key not in current:
            return False
        new = current[key]
        if key == "placements":
            for placement in old:
                matches = [
                    p
                    for p in new
                    if p["row"]["actor_id"] == placement["row"]["actor_id"]
                ]
                if len(matches) != 1 or not preserves(placement, matches[0]):
                    return False
        elif key == "row":
            if old != new:
                return False
        elif type(old) is dict:
            if not preserves(old, new):
                return False
        elif type(old) is list:
            if type(new) is not list or any(item not in new for item in old):
                return False
        elif old != new:
            return False
    return True


def _preserves_dojo_anchor_correction(previous, current):
    """Admit the exact live Dojo approach correction without moving its actor."""
    if (
        conversation._digest(previous)
        != "c1d7541b1b9cc43ec8aa74496f4cf62e0c91cde1ba4629253d518382de96fe1d"
    ):
        return False
    actor_id = -2251799957105536
    corrected = next(
        (row for row in current["placements"] if row["row"]["actor_id"] == actor_id),
        None,
    )
    if corrected is None or corrected.get("interaction_anchor") != {
        "x": -54,
        "y": -50,
        "z": 6,
    }:
        return False
    adjusted = dict(
        previous,
        placements=[
            (
                dict(
                    row,
                    interaction_anchor=corrected["interaction_anchor"],
                    interaction_anchor_evidence=corrected[
                        "interaction_anchor_evidence"
                    ],
                )
                if row["row"]["actor_id"] == actor_id
                else row
            )
            for row in previous["placements"]
        ],
    )
    return preserves(adjusted, current)


def _preserves_xelorium_sage_offer(previous, current):
    """Keep the Enurado owner offer and admit the exact qualified Past branch."""
    actor_id = -2251799934991999

    def placement(document):
        selected = [
            row for row in document["placements"] if row["row"]["actor_id"] == actor_id
        ]
        return selected[0] if len(selected) == 1 else None

    old, new = placement(previous), placement(current)
    if old is None or new is None or old["row"] != new["row"]:
        return False
    actor = old["row"]
    if (actor["map_id"], actor["reference_id"], actor["action_ids"]) != (
        853,
        3116,
        [551],
    ):
        return False
    old_offer, new_offer = old.get("personal_offer"), new.get("personal_offer")
    if (
        old_offer is None
        or new_offer is None
        or old_offer.get("criterion")
        != ("IsAchievementRunning(1999) or IsAchievementRunning(2000)")
    ):
        return False
    expected_offer = dict(
        old_offer,
        criterion=f"({old_offer['criterion']}) or "
        "(IsAchievementComplete(2000) and IsAchievementRunning(2444))",
        refresh_on=list(dict.fromkeys([*old_offer["refresh_on"], 2444, 4847])),
    )
    if new_offer != expected_offer:
        return False
    if (
        new.get("running_roots", {}).get("2444") != 2640
        or 2640 not in new["native_opening_roots"]
        or [2640, 7591, 0] not in new["graph"]
        or not any(
            tuple(
                row[k]
                for k in (
                    "quest_id",
                    "objective_id",
                    "reference_id",
                    "action_id",
                    "node_id",
                    "choice_id",
                )
            )
            == (2444, 4847, 3116, 551, 2640, 7591)
            for row in current["bindings"]
        )
    ):
        return False
    adjusted = dict(
        previous,
        placements=[
            (
                dict(row, personal_offer=expected_offer)
                if row["row"]["actor_id"] == actor_id
                else row
            )
            for row in previous["placements"]
        ],
    )
    return preserves(adjusted, current)


def _preserves_juspark_terminal_reply(previous, current):
    """Move the opening credit past the last node that requires it pending."""
    if conversation._digest(previous) != (
        "1f680449af662ca7ac426c93ad51232f2891390d1d072a27135b0569d712950c"
    ):
        return False
    bindings = [
        (
            dict(row, node_id=5448, choice_id=12741)
            if (
                row["quest_id"],
                row["objective_id"],
                row["reference_id"],
                row["action_id"],
                row["node_id"],
                row["choice_id"],
            )
            == (4994, 10288, 5256, 1152, 5045, 12742)
            else row
        )
        for row in previous["bindings"]
    ]
    return (
        preserves(dict(previous, bindings=bindings), current)
        and next(row for row in previous["bindings"] if row["objective_id"] == 10288)
        not in current["bindings"]
    )


def publish(db, document):
    """Upgrade an additive predecessor or a narrowly attested correction."""
    from psycopg.pq import TransactionStatus

    if db.info.transaction_status != TransactionStatus.INTRANS:
        raise ValueError("Conversation publication requires an active transaction")
    if conversation._digest(document) != quest_npc.source_contract_digest():
        raise ValueError("Conversation publication differs from reviewed source")
    previous = db.execute(
        "SELECT value FROM settings WHERE name=%s FOR UPDATE", (quest_npc.SETTING,)
    ).fetchone()
    if previous is not None and not (
        preserves(previous["value"], document)
        or _preserves_dojo_anchor_correction(previous["value"], document)
        or _preserves_xelorium_sage_offer(previous["value"], document)
        or _preserves_juspark_terminal_reply(previous["value"], document)
        or (conversation._digest(previous["value"]), conversation._digest(document))
        in _REVIEWED_REPLY_REVISIONS
    ):
        raise ValueError("Conversation publication is not an additive predecessor")
    if previous is not None and previous["value"] != document:
        db.execute(
            "UPDATE settings SET value=%s WHERE name=%s",
            (Jsonb(document), quest_npc.SETTING),
        )
    quest_npc.install(db, document)
    return dict(
        definitions=len(document["definitions"]),
        bindings=len(document["bindings"]),
        deliveries=len(document.get("turnins", [])),
        sha256=conversation._digest(document),
    )


def main():
    root = Path(__file__).resolve().parents[1]
    source = root / "wakfu_server/maps/native_quest_conversation_contracts.json"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=source)
    parser.add_argument("--native-export", type=Path)
    parser.add_argument("--manifest", type=Path, action="append")
    parser.add_argument(
        "--native-dialogues",
        type=Path,
        default=root.parent / "database/protocol/npc-dialogues.json.gz",
        help="Read the packaged native NPC catalog once; compiling needs no database.",
    )
    parser.add_argument(
        "--native-site-context",
        type=Path,
        help="Reviewed native sources and floor proofs for explicitly reconstructed site NPCs.",
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    document = json.loads(args.source.read_text())
    if args.manifest:
        if args.native_export is None:
            parser.error("--manifest requires --native-export")
        raw = args.native_export.read_bytes()
        native = json.loads(gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw)
        definitions = {item["d"]: item for item in native["definitions"]}
        dialogue_raw = args.native_dialogues.read_bytes()
        dialogues = json.loads(
            gzip.decompress(dialogue_raw)
            if dialogue_raw[:2] == b"\x1f\x8b"
            else dialogue_raw
        )
        node_index = {row["id"]: row for row in dialogues["nodes"]}
        speakers = {row["ref"]: row for row in dialogues["speakers"]}
        site_context = (
            json.loads(args.native_site_context.read_text())
            if args.native_site_context
            else {}
        )
        site_sources = {row["id"]: row for row in site_context.get("sources", [])}
        site_floors = {
            int(identity): floor
            for identity, floor in site_context.get("floors", {}).items()
        }
        for manifest in args.manifest:
            declaration = json.loads(manifest.read_text())
            if declaration.get("schema") == "native-story-conversations-v1":
                document = conversation_story_authoring.extend(
                    document,
                    definitions,
                    node_index,
                    speakers,
                    declaration,
                    site_sources=site_sources,
                    site_floors=site_floors,
                )
            else:
                document = conversation_authoring.extend_delivery_chain(
                    document, definitions, node_index, declaration
                )
    raw = (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode()
    if args.output:
        args.output.write_bytes(raw)
    result = dict(
        applied=False,
        definitions=len(document["definitions"]),
        bindings=len(document["bindings"]),
        deliveries=len(document.get("turnins", [])),
        source_sha256=hashlib.sha256(raw).hexdigest(),
    )
    if args.apply:
        database = Database(
            os.environ["WAKFU_DATABASE_URL"],
            password_file=os.environ.get("WAKFU_DATABASE_PASSWORD_FILE"),
        )
        try:
            with database.connection() as db:
                with db.transaction():
                    result.update(publish(db, document), applied=True)
        finally:
            database.close()
    print(json.dumps(result))


if __name__ == "__main__":
    main()
