"""Native public/party chat with authoritative identities and recipients."""
import struct
from threading import Lock

from wakfu_server.characters.nation_state import load as load_nation


# NN carries eEY.d(), distinct from the UI's aOd ordinal. ALL (1) is its
# own pipe and never a wildcard. ML language order is FR, EN, ES, PT.
_ADMIN, _ALL, _TRADE = 0, 1, 3
_COMMUNITY, _RECRUITMENT = 4, 8
_PIPES = frozenset((_ADMIN, _ALL, _TRADE, *range(4, 12)))


def _pipe(opcode, language):
    if opcode == 13831:
        return _COMMUNITY + language
    if opcode == 13188:
        return _RECRUITMENT + language
    return {12116: _ADMIN, 13074: _TRADE}.get(opcode)


def payload(account_id, character, text, *, language_mask, community):
    name, content = character["name"].encode("utf-8"), text.encode("utf-8")
    if (
        type(account_id) is not int
        or not 0 < account_id < 2**63
        or not 1 <= len(name) <= 127
        or not 1 <= len(content) <= 2048
        or type(language_mask) is not int
        or not 1 <= language_mask <= 15
        or type(community) is not int
        or not 1 <= community <= 4
    ):
        raise ValueError("Invalid channel chat payload")
    return (
        bytes((len(name),))
        + name
        + struct.pack(">BBqB", language_mask, community, account_id, 0)
        + struct.pack(">h", len(content))
        + content
    )


class Channels:
    def __init__(self, store, world):
        self.store = store
        self.world = world
        self._subscriptions = {}
        self._lock = Lock()

    def clear_subscriptions(self, account_id, generation):
        with self._lock:
            self._subscriptions.pop((account_id, generation), None)

    def set_subscription(self, account_id, generation, character_id, pipe, *, enabled):
        if type(pipe) is not int or pipe not in _PIPES:
            raise ValueError("Unknown chat subscription")
        # The client configures its filters before World.join. Resolve the
        # selected lease and its current rights together, without row locks.
        with self.store.connection() as db:
            lease = db.execute(
                "SELECT a.is_admin,p.language_mask,t.value AS policy "
                "FROM sessions s JOIN accounts a ON a.id=s.account_id "
                "LEFT JOIN account_chat_preferences p ON p.account_id=s.account_id "
                "LEFT JOIN settings t ON t.name='chat_channel_policy' "
                "WHERE s.account_id=%s AND s.generation=%s AND s.character_id=%s "
                "AND s.expires_at>%s",
                (account_id, generation, character_id, self.store.now()),
            ).fetchone()
        if lease is None:
            raise ValueError("Chat subscription session is stale")
        if enabled and pipe in (_ADMIN, _ALL) and lease["is_admin"] is not True:
            raise ValueError("Restricted chat subscription")
        if enabled and pipe >= _COMMUNITY:
            mask = lease["language_mask"]
            if mask is None and type(lease["policy"]) is dict:
                mask = lease["policy"].get("language_mask")
            if (
                type(mask) is not int
                or not 1 <= mask <= 15
                or not mask & (1 << (pipe % 4))
            ):
                raise ValueError("Chat language is not enabled")
        key = (account_id, generation)
        with self._lock:
            # aNT.evO only sends filter changes. A hero handoff keeps this
            # selection and its filters. Returning to selection clears them.
            # SQL above still checks the current main for every request.
            pipes = self._subscriptions.get(key)
            if pipes is None:
                # The admin default is always subject to the live SQL role.
                pipes = self._subscriptions[key] = {_ADMIN}
            if enabled:
                pipes.add(pipe)
            else:
                pipes.discard(pipe)

    def _receives(self, row, pipe):
        if pipe is None:
            return True
        with self._lock:
            pipes = self._subscriptions.get((row["account_id"], row["generation"]))
            # Sessions that never advertised filters retain legacy delivery.
            return pipes is None or pipe in pipes

    def minimum_interval(self):
        with self.store.connection() as db:
            row = db.execute(
                "SELECT value FROM settings WHERE name='chat_channel_policy'"
            ).fetchone()
        value = (
            row["value"].get("minimum_interval_ms")
            if row is not None and type(row["value"]) is dict
            else None
        )
        if type(value) is not int or not 1 <= value <= 60000:
            raise ValueError("Invalid channel chat rate policy")
        return value / 1000

    def handle(self, opcode, request, account_id, generation, character_id):
        if opcode not in (13074, 13224, 13188, 13831, 12116, 13702, 12387):
            raise ValueError("Unsupported chat channel")
        live = self.world.live_identity(character_id=character_id)
        if live is None or live[0] != generation or live[1]["account_id"] != account_id:
            raise ValueError("Chat sender session is stale")
        if type(request.get("text")) is not str:
            raise ValueError("Invalid channel chat text")
        text = request["text"].strip()
        if not text or "\x00" in text:
            raise ValueError("Invalid channel chat text")
        # Console commands only execute through the existing authenticated
        # local-chat command dispatcher, never through another chat channel.
        if text.startswith("!"):
            raise ValueError("Usa el canal local para los comandos de pruebas.")
        with self.store.connection() as db:
            self.store.lock_character(db, account_id, generation, character_id)
            row = db.execute(
                "SELECT value FROM settings WHERE name='chat_channel_policy'"
            ).fetchone()
            policy = None if row is None else row["value"]
            if (
                type(policy) is not dict
                or type(policy.get("version")) is not int
                or policy["version"] != 1
                or type(policy.get("maximum_bytes")) is not int
                or not 1 <= policy["maximum_bytes"] <= 2048
            ):
                raise ValueError("Invalid chat channel policy")
            if len(text.encode("utf-8")) > policy["maximum_bytes"]:
                raise ValueError("Chat message is too long")
            preferences = db.execute(
                "SELECT language_mask,community FROM account_chat_preferences WHERE account_id=%s",
                (account_id,),
            ).fetchone()
            preferences = policy if preferences is None else preferences
            mask, community = preferences["language_mask"], preferences["community"]
            language = request.get("language_id") if opcode in (13188, 13831) else None
            if opcode in (13188, 13831):
                if (
                    type(language) is not int
                    or not 0 <= language <= 3
                    or not mask & (1 << language)
                ):
                    raise ValueError("El idioma no está habilitado para esta cuenta.")
            # Capture current leases and rights in one round trip. send_to
            # still requires the exact generation to be present in World.
            pipe = _pipe(opcode, language)
            query = "SELECT s.account_id,s.character_id,s.generation FROM sessions s "
            condition = "WHERE s.character_id IS NOT NULL AND s.expires_at>%s"
            params = [self.store.now()]
            if opcode == 12116:
                admin = db.execute(
                    "SELECT is_admin FROM accounts WHERE id=%s", (account_id,)
                ).fetchone()
                if admin is None or not admin["is_admin"]:
                    raise ValueError(
                        "El canal administrativo requiere una cuenta administradora."
                    )
                query += "JOIN accounts a ON a.id=s.account_id AND a.is_admin "
            elif opcode in (13702, 12387):
                nation_id = load_nation(db, character_id)
                from wakfu_server.chat_sender_eligibility import require

                sender = (
                    self.store.character(account_id, character_id, db)
                    if opcode == 12387
                    else live[1]
                )
                require(opcode, character=sender, nation_id=nation_id)
                query += "LEFT JOIN character_chat_nations n ON n.character_id=s.character_id "
                condition += " AND COALESCE(n.nation_id,0)=%s"
                params.append(nation_id)
            elif opcode == 13224:
                membership = db.execute(
                    "SELECT party_id FROM player_party_members WHERE character_id=%s",
                    (character_id,),
                ).fetchone()
                if membership is None or request["group_id"] != membership["party_id"]:
                    raise ValueError("No perteneces a ese grupo.")
                query += "JOIN player_party_members m ON m.character_id=s.character_id "
                condition += " AND m.party_id=%s"
                params.append(membership["party_id"])
            elif language is not None:
                query += (
                    "LEFT JOIN account_chat_preferences p ON p.account_id=s.account_id "
                )
                condition += " AND (COALESCE(p.language_mask,%s) & %s)<>0"
                params.extend((policy["language_mask"], 1 << language))
            recipients = db.execute(query + condition, params).fetchall()
            packet = payload(
                account_id, live[1], text, language_mask=mask, community=community
            )
            if opcode in (13188, 13831):
                packet = bytes((language,)) + packet
            if opcode == 12116:
                # NP prepends eEY.ADMIN_CHANNEL (0) to the common NQ body.
                packet = struct.pack(">i", 0) + packet
        response = {
            13074: 626,
            13224: 606,
            13188: 769,
            13831: 655,
            12116: 762,
            13702: 632,
            12387: 758,
        }[opcode]
        return sum(
            self.world.send_to(row["character_id"], row["generation"], response, packet)
            for row in recipients
            if self._receives(row, pipe)
        )
