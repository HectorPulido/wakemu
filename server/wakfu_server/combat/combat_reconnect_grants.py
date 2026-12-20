"""Give owned reconnect grants one constructor, after native ACTION binding.

Native13912 does not execute649. Exclude grants from both reset snapshots,
then publish their exact retained carriers after ACTION and the final reset.
Canonical retained payloads and execution flags are never modified.
"""

import struct

from .combat_effect_removal import _identity_fields
from .combat_remote_effects import decode_remote_effects, encode_remote_effects


class ReconnectGrantProjection:
    def __init__(self, carrier_packets, *, fight=None):
        self._fight = fight
        self._carriers = {}
        self._projected = set()
        self._final_projected = set()
        self.other_carriers = []
        self.grant_carriers = []
        for opcode, body in carrier_packets:
            if opcode != 12613 or len(body) < 19:
                self.other_carriers.append((opcode, body))
                continue
            effect_class, size = struct.unpack_from(">ih", body, 13)
            if effect_class != 649:
                self.other_carriers.append((opcode, body))
                continue
            if size <= 0 or len(body) != 19 + size or body[12] != 0:
                raise ValueError("Invalid evaluated reconnect grant carrier")
            payload = body[19:]
            fields = _identity_fields(payload)
            uid = fields.get(1)
            if type(uid) is not int or uid <= 0 or uid in self._carriers:
                raise ValueError("Duplicate or missing reconnect grant UID")
            self._carriers[uid] = payload
            self.grant_carriers.append((opcode, body))

    def effects(self, actor_id, effects, *, final=False):
        retained = []
        records = (
            effects if isinstance(effects, tuple) else decode_remote_effects(effects)
        )
        for record in records:
            if record.effect_class != 649:
                retained.append(record)
                continue
            fields = _identity_fields(record.payload)
            uid = fields.get(1)
            target = fields.get(7)
            if isinstance(target, int) and target >= 1 << 63:
                target -= 1 << 64
            if (
                target != actor_id
                or uid in (self._final_projected if final else self._projected)
                or self._carriers.get(uid) != record.payload
            ):
                raise ValueError("Reconnect grant lacks its exact retained carrier")
            if final and uid not in self._projected:
                raise ValueError("Final reconnect grant lacks its bootstrap projection")
            (self._final_projected if final else self._projected).add(uid)
        # myF has a signed short length. Repeated area replacement retains
        # earlier eYQ creators in Qf after their Qs objects are gone. They
        # have no visual to restore and must never be replayed as carriers.
        # Keep even these inert records when the complete projection fits.
        if (
            self._fight is not None
            and 2 + sum(10 + len(r.payload) for r in retained) > 32767
        ):
            areas = getattr(self._fight, "native_owned_area_effects", {})
            active = getattr(self._fight, "native_effect_areas", {})
            retired = {
                (area["effect_class"], bytes.fromhex(area["payload"]))
                for area in areas.values()
                if area.get("executed") is True
                and area.get("native_private_area") is None
                and area["area_uid"] not in active
            }
            retained = [
                r for r in retained if (r.effect_class, r.payload) not in retired
            ]
        return encode_remote_effects(retained)

    def verify_complete(self, *, final=False):
        projected = self._final_projected if final else self._projected
        if projected != set(self._carriers):
            raise ValueError("Reconnect grant projection omitted a live carrier")
