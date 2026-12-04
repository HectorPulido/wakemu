"""Native NPC dialogue catalog and authoritative, explicit dialogue sessions.

Native node IDs never imply graph edges. Graphs must come from verified server
contracts. This module does not execute client Lua or grant quest rewards.
"""
from functools import lru_cache
import struct

OPEN_REQUEST = 12535
CHOICE_REQUEST = 12058
OPEN_RESPONSE = 12969
NODE_RESPONSE = 12218
NPC_SPEAKER = 2
EXIT_CHOICE_TYPE = 10


class UnavailableDialogueChoice(ValueError):
    """A native option is visible but its server transition is not available."""


class DialogueSpeakerUnavailable(ValueError):
    """The current speaker can no longer authorize the conversation."""


def interactions_enabled():
    """Keep NPC appearance while unqualified conversations remain disabled."""
    return False


def disabled_response(session=None):
    """Release a stale native conversation using its terminal node response."""
    if session is not None:
        session.close()
    return NODE_RESPONSE, struct.pack(">i", 0)


def add_native_exits(graph, nodes, allowed_nodes):
    """Close on the catalog's unconditional exit choices in published nodes."""
    for node_id in allowed_nodes:
        for choice in nodes[node_id]["choices"]:
            if choice["type"] == EXIT_CHOICE_TYPE and not choice.get("criteria"):
                graph.setdefault((node_id, choice["id"]), 0)


def _reviewed_scripted_speakers(speakers):
    """Include exact native script actions used by reviewed quest speakers.

    The main aMb export retains type-four dialogue actions. The Enurado
    Banker uses native type one for its server script. Reuse its actor model
    and menu action while the qualified quest placement owns the dialogue.
    """
    banker = {
        "ref": 3119,
        "min_level": 151,
        "max_level": 151,
        "visual_id": 30,
        "actions": [{"type": 1, "id": 572, "criteria": "IsAchievementRunning(1995)"}],
    }
    sadida = (
        (5160, 100, 1129, 9813),
        (5161, 1100010, 1130, 9812),
    )
    from wakfu_server.achievements import spring_temple

    abomination = {
        "ref": spring_temple.ABOMINATION,
        "min_level": 20,
        "max_level": 20,
        "visual_id": 120202880,
        "actions": [
            {
                "type": 1,
                "id": spring_temple.USE_PETARD,
                "criteria": spring_temple.ABOMINATION_CRITERION,
            }
        ],
    }
    expected = [banker, abomination]
    for reference, visual, action, objective in sadida:
        expected.append(
            {
                "ref": reference,
                "min_level": 1,
                "max_level": 1,
                "visual_id": visual,
                "actions": [
                    {
                        "type": 1,
                        "id": action,
                        "criteria": (
                            "IsAchievementRunning(4721) and IsAchievementObjectiveComplete(9811)"
                            f" and not IsAchievementObjectiveComplete({objective})"
                        ),
                    }
                ],
            }
        )
    by_ref = {row["ref"]: row for row in speakers}
    for reviewed in expected:
        reference = reviewed["ref"]
        if reference in by_ref and by_ref[reference] != reviewed:
            raise ValueError(
                "Native scripted NPC action differs from its reviewed prototype"
            )
    return [*speakers, *(row for row in expected if row["ref"] not in by_ref)]


@lru_cache(maxsize=1)
def catalog():
    from .npc_catalog import document

    data = document("npc_dialogues")
    data["speakers"] = _reviewed_scripted_speakers(data["speakers"])
    data["node_index"] = {int(node["id"]): node for node in data["nodes"]}
    return data


def decode_request(opcode, body):
    if opcode == OPEN_REQUEST and len(body) == 13:
        node_id, speaker_type, speaker_id = struct.unpack(">ibq", body)
        return {
            "node_id": node_id,
            "speaker_type": speaker_type,
            "speaker_id": speaker_id,
        }
    if opcode == CHOICE_REQUEST and len(body) == 8:
        node_id, choice_id = struct.unpack(">ii", body)
        return {"node_id": node_id, "choice_id": choice_id}
    raise ValueError("Malformed or unsupported NPC dialogue request")


class DialogueSession:
    """One player's offered node, bound to a server-authorized nearby NPC.

    authorize_node and authorize_choice must evaluate native criteria against
    authoritative player state. Nonempty criteria fail closed by default.
    A graph maps (node_id, choice_id) to target node ID or None for closing.
    """

    def __init__(
        self, nodes=None, graph=None, authorize_node=None, authorize_choice=None
    ):
        self.nodes = catalog()["node_index"] if nodes is None else nodes
        self.graph = {} if graph is None else graph
        self.authorize_node = authorize_node or (lambda node: not node.get("criteria"))
        self.authorize_choice = authorize_choice or (
            lambda choice: not choice.get("criteria")
        )
        self.node_id = None
        self.speaker_id = None
        self.authorize_speaker = None
        self.previous_choice_id = None

    def _node(self, node_id):
        node = self.nodes.get(node_id)
        if node is None or not self.authorize_node(node):
            raise ValueError("Unknown or unavailable dialogue node")
        return node

    def open(self, node_id, speaker_id, authorize_speaker, *, speaker_type=NPC_SPEAKER):
        if type(speaker_type) is not int or speaker_type not in (1, NPC_SPEAKER):
            raise ValueError("Unsupported native dialogue speaker type")
        self._node(node_id)
        if not authorize_speaker(speaker_id, node_id):
            raise ValueError("NPC is unavailable or outside interaction range")
        payload = struct.pack(">ibq", node_id, speaker_type, speaker_id)
        self.node_id, self.speaker_id = node_id, speaker_id
        self.authorize_speaker = authorize_speaker
        self.previous_choice_id = None
        return OPEN_RESPONSE, payload

    def choose(self, node_id, choice_id):
        if self.node_id is None or node_id != self.node_id:
            raise ValueError("Stale or unsolicited dialogue choice")
        if not self.authorize_speaker(self.speaker_id, node_id):
            self.close()
            raise DialogueSpeakerUnavailable(
                "NPC is no longer available or in interaction range"
            )
        node = self._node(node_id)
        # Native UI emits -1 for a terminal node; -2 only advances local text.
        if choice_id == -1 and not node["choices"]:
            self.close()
            return None
        choice = next((row for row in node["choices"] if row["id"] == choice_id), None)
        # A fast double click can carry the previous choice with the new node.
        # Do not suppress a choice that the current node actually offers.
        if choice is None and choice_id == self.previous_choice_id:
            return None
        if choice is None or not self.authorize_choice(choice):
            raise ValueError("Dialogue choice was not offered")
        edge = (node_id, choice_id)
        if edge not in self.graph:
            raise UnavailableDialogueChoice(
                "Native server dialogue transition is not accredited"
            )
        target = self.graph[edge]
        if target is None:
            self.close()
            # Choices that close the conversation still need the native
            # terminal node response; otherwise the client keeps a stale UI.
            return NODE_RESPONSE, struct.pack(">i", 0)
        if target == 0:
            # Native captured terminal responses explicitly carry node zero.
            self.close()
            return NODE_RESPONSE, struct.pack(">i", 0)
        self._node(target)
        payload = struct.pack(">i", target)
        self.previous_choice_id = choice_id
        self.node_id = target
        return NODE_RESPONSE, payload

    def close(self):
        self.node_id = None
        self.speaker_id = None
        self.authorize_speaker = None
        self.previous_choice_id = None
