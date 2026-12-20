"""Durable group availability and generation-safe fight reservations.

Instantiate once at server startup with recover=True to release reservations
whose in-memory fights were lost. Defeated groups are never revived by recovery.
PostgreSQL migrations own tables; no DDL is issued during runtime.
"""

from psycopg.types.json import Jsonb
from psycopg.pq import TransactionStatus
from datetime import datetime, timezone
import time
from copy import deepcopy
from threading import RLock
from weakref import WeakValueDictionary
from wakfu_server.combat_groups import Groups


class _ApproachPause:
    """Shared only by callers walking to this group. Never a fight claim."""

    def __init__(self, key):
        self.key = key
        self.until = time.monotonic() + 15


class PersistentGroups:
    def __init__(self, store, *, recover=False, clock=time.time):
        self.store = store
        self.lock = RLock()
        self.clock = clock
        self._approaches = WeakValueDictionary()
        if recover:
            self.recover_reservations()

    def pause_wander(self, key):
        """Hold the public group's position while an attack walk is pending.

        The caller owns the only strong reference, so canceling the walk also
        drops its pause. Concurrent approaches share the original deadline.
        """
        if key[1] != 0:
            return None
        with self.lock:
            pause = self._approaches.get(key)
            if pause is None or time.monotonic() >= pause.until:
                pause = self._approaches[key] = _ApproachPause(key)
            return pause

    @staticmethod
    def _members(row):
        from wakfu_server.monster_minigame_policy import ordinary_group_members

        return ordinary_group_members(
            row["members"], instance_id=row.get("instance_id", 0)
        )

    def register(self, map_id, instance_id, group_id, members):
        with self.lock, self.store.connection() as db, db.transaction():
            return self.register_transaction(db, map_id, instance_id, group_id, members)

    def register_transaction(self, db, map_id, instance_id, group_id, members):
        """Register in the caller's transaction; caller owns locking and commit.

        This permits durable world births and their receipts to commit together.
        It never publishes packets or starts a fight.
        """
        if db.info.transaction_status != TransactionStatus.INTRANS:
            raise ValueError("Group registration requires an active transaction")
        from wakfu_server.npc_actor_identity_repair import (
            actor_aliases,
            aliased_members,
        )

        members = aliased_members(
            members, actor_aliases(db, (map_id, instance_id, group_id))
        )
        validator = Groups()
        key = validator.register(map_id, instance_id, group_id, members)
        canonical = validator.groups[key]["members"]
        db.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
            ("monster-population:" + ":".join(map(str, key[:2])),),
        )
        inserted = db.execute(
            "INSERT INTO combat_groups(map_id,instance_id,group_id,members,status) "
            "VALUES(%s,%s,%s,%s,'available') ON CONFLICT(map_id,instance_id,group_id) "
            "DO NOTHING RETURNING group_id",
            (*key, Jsonb(canonical)),
        ).fetchone()
        if inserted is None:
            row = db.execute(
                "SELECT members,instance_id FROM combat_groups WHERE map_id=%s AND instance_id=%s AND group_id=%s",
                key,
            ).fetchone()
            if self._members(row) != canonical:
                raise ValueError("Conflicting existing group")
            return key
        for member in canonical:
            claimed = db.execute(
                "INSERT INTO combat_group_members(map_id,instance_id,monster_id,group_id) "
                "VALUES(%s,%s,%s,%s) ON CONFLICT(map_id,instance_id,monster_id) "
                "DO NOTHING RETURNING monster_id",
                (map_id, instance_id, member["id"], group_id),
            ).fetchone()
            if claimed is None:
                raise ValueError("NPC identity already exists in this map instance")
        return key

    def register_seed(self, map_id, instance_id, group_id, members):
        """Keep persisted positions while checking the seed identity and stats."""
        validator = Groups()
        key = validator.register(map_id, instance_id, group_id, members)
        with self.store.connection() as db:
            row = db.execute(
                "SELECT members,ecology_admin_removed_ids FROM combat_groups WHERE map_id=%s AND instance_id=%s AND group_id=%s",
                key,
            ).fetchone()
        if row is None:
            return self.register(*key, members)

        persisted = row["members"]
        removed = set(row.get("ecology_admin_removed_ids", ()))
        if removed:
            from wakfu_server.npc_actor_identity_repair import (
                actor_aliases,
                aliased_members,
            )

            with self.store.connection() as db:
                members = aliased_members(members, actor_aliases(db, key))
            # Administrative tombstones authorize omissions, while surviving
            # seeds and offspring still require their original native receipts.
            members = [member for member in members if member["id"] not in removed]
            persisted = [member for member in persisted if member["id"] not in removed]

        def identity(member):
            return {k: v for k, v in member.items() if k not in ("x", "y", "z")}

        from .monster_minigame_policy import ordinary_group_members

        visible_persisted = ordinary_group_members(persisted, instance_id=instance_id)
        visible_seeds = ordinary_group_members(members, instance_id=instance_id)
        if [identity(m) for m in visible_persisted] != [
            identity(m) for m in visible_seeds
        ]:
            from wakfu_server.monster_maturation import reconcile_seed

            # Old durable groups can retain excluded roots; new groups never
            # stored them. Keep a historical seed when its ID still exists,
            # including a former excluded root matured through real receipts.
            persisted_ids = {member["id"] for member in persisted}
            visible_seed_ids = {member["id"] for member in visible_seeds}
            reconciliation_seeds = [
                member
                for member in members
                if member["id"] in persisted_ids | visible_seed_ids
            ]
            return reconcile_seed(self.store, key, reconciliation_seeds, persisted)
        return key

    def move_members(self, key, expected_members, moved_members):
        """Persist positions only when the available roster still matches."""
        from wakfu_server.achievements.source_quest_encounters import (
            is_source_owned_group,
        )

        expected_members, moved_members = list(expected_members), list(moved_members)
        if not moved_members or len(expected_members) != len(moved_members):
            raise ValueError("Invalid group movement roster")
        for old, new in zip(expected_members, moved_members):
            if {k: v for k, v in old.items() if k not in ("x", "y", "z")} != {
                k: v for k, v in new.items() if k not in ("x", "y", "z")
            }:
                raise ValueError("Wandering may only change positions")
        validator = Groups()
        validator.register(*key, moved_members)
        # Both single and bulk wander apply under self.lock. Keep claims,
        # harvesting and other group lifecycle operations independent.
        pause = self._approaches.get(key)
        if pause is not None and time.monotonic() < pause.until:
            return False
        with self.store.connection() as db:
            db.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                ("monster-population:" + ":".join(map(str, key[:2])),),
            )
            row = db.execute(
                "SELECT members,instance_id FROM combat_groups WHERE map_id=%s "
                "AND instance_id=%s AND group_id=%s AND status='available' FOR UPDATE",
                key,
            ).fetchone()
            if row is None or list(self._members(row)) != expected_members:
                return False
            if is_source_owned_group(db, key, row["members"]):
                return False
            moved_by_id = {member["id"]: member for member in moved_members}
            durable_members = [
                moved_by_id.get(member["id"], member) for member in row["members"]
            ]
            return (
                db.execute(
                    "UPDATE combat_groups SET members=%s,revision=revision+1 "
                    "WHERE map_id=%s AND instance_id=%s AND group_id=%s "
                    "AND status='available' AND members=%s RETURNING group_id",
                    (Jsonb(durable_members), *key, Jsonb(row["members"])),
                ).fetchone()
                is not None
            )

    def wander_snapshot(self, map_id, instance_id):
        """Project living rosters from one fresh read under the wander lock.

        The spatial predicates ignore defeated groups but fighting groups
        still occupy cells. Each JSON roster belongs to this query alone.
        """
        with self.store.connection() as db:
            return [
                dict(
                    key=(map_id, instance_id, row["group_id"]),
                    status=row["status"],
                    members=members,
                )
                for row in db.execute(
                    "SELECT group_id,status,members,instance_id FROM combat_groups "
                    "WHERE map_id=%s AND instance_id=%s AND status<>'defeated'",
                    (map_id, instance_id),
                )
                if (members := self._members(row))
            ]

    def snapshot(self, map_id=None, instance_id=None):
        if (map_id is None) != (instance_id is None):
            raise ValueError("Group snapshot requires map and instance together")
        with self.store.connection() as db:
            return [
                dict(
                    key=(row["map_id"], row["instance_id"], row["group_id"]),
                    status=row["status"],
                    members=deepcopy(self._members(row)),
                )
                for row in db.execute(
                    (
                        "SELECT * FROM combat_groups"
                        if map_id is None
                        else "SELECT * FROM combat_groups WHERE map_id=%s AND instance_id=%s"
                    ),
                    () if map_id is None else (map_id, instance_id),
                )
                if self._members(row)
            ]

    def available(self, map_id, instance_id):
        with self.store.connection() as db:
            result = [
                dict(
                    key=(r["map_id"], r["instance_id"], r["group_id"]),
                    members=deepcopy(self._members(r)),
                )
                for r in db.execute(
                    "SELECT g.* FROM combat_groups g WHERE g.map_id=%s "
                    "AND g.instance_id=%s AND g.status='available' AND ("
                    "NOT EXISTS (SELECT 1 FROM dungeon_room_runs r "
                    "WHERE r.instance_id=g.instance_id) OR EXISTS ("
                    "SELECT 1 FROM dungeon_room_runs r "
                    "JOIN dungeon_room_spawn_receipts s ON s.instance_id=r.instance_id "
                    "AND s.room_order=r.current_room WHERE r.instance_id=g.instance_id "
                    "AND r.status='active' AND s.asset_map_id=g.map_id "
                    "AND s.group_id=g.group_id) OR EXISTS ("
                    "SELECT 1 FROM dungeon_optional_access a JOIN dungeon_room_runs r "
                    "USING(instance_id) JOIN dungeon_instances i USING(instance_id) "
                    "WHERE a.instance_id=g.instance_id AND a.asset_map_id=g.map_id "
                    "AND a.group_id=g.group_id AND a.status='available' "
                    "AND r.status='completed' AND i.status='active') OR EXISTS ("
                    "SELECT 1 FROM dungeon_postboss_nodes n JOIN dungeon_room_runs r "
                    "USING(instance_id) JOIN dungeon_instances i USING(instance_id) "
                    "WHERE n.instance_id=g.instance_id AND n.asset_map_id=g.map_id "
                    "AND n.group_id=g.group_id AND n.status='available' "
                    "AND n.catalog_hash=r.catalog_hash AND r.status='completed' "
                    "AND i.status='active')) AND ("
                    "NOT EXISTS (SELECT 1 FROM objectives_challenge_runs c WHERE c.instance_id=g.instance_id) "
                    "OR EXISTS (SELECT 1 FROM objectives_challenge_runs c WHERE c.instance_id=g.instance_id "
                    "AND c.map_id=g.map_id AND c.group_id=g.group_id AND c.status='available' "
                    "AND c.returned_at IS NULL)) ORDER BY g.group_id",
                    (map_id, instance_id),
                )
                if self._members(r)
            ]
            from wakfu_server import owned_quest_pools

            keys = {row["key"] for row in result}
            result.extend(
                row
                for row in owned_quest_pools.available(db, map_id, instance_id)
                if row["key"] not in keys
            )
            if map_id in (516, 747) and instance_id > 0:
                from wakfu_server.achievements import (
                    pandalucia_meka_encounter,
                    spring_temple,
                )

                personal = (
                    pandalucia_meka_encounter.available(db, instance_id)
                    if map_id == 516
                    else spring_temple.available_groups(db, self.store, instance_id)
                )
                keys = {row["key"] for row in result}
                result.extend(
                    dict(
                        key=(row["map_id"], row["instance_id"], row["group_id"]),
                        members=deepcopy(self._members(row)),
                    )
                    for row in personal
                    if (row["map_id"], row["instance_id"], row["group_id"]) not in keys
                    and self._members(row)
                )
            if map_id == 1002 and instance_id > 0 and result:
                from wakfu_server import owned_story_encounters

                return owned_story_encounters.visible_bovis_groups(
                    db, instance_id, result
                )
            if (map_id, instance_id) == (1409, 0):
                from wakfu_server import misty_sanctuary_controller

                return misty_sanctuary_controller.active_groups(
                    db, result, now=self.store.now()
                )
            if (map_id, instance_id) == (458, 0):
                from wakfu_server.achievements import madrague_sand_hunt

                return madrague_sand_hunt.active_groups(
                    db, result, now=self.store.now()
                )
            if (map_id, instance_id) == (527, 0):
                from wakfu_server.objectives import local_pirate_crew

                return local_pirate_crew.active_groups(db, result)
            return result

    def claim(self, key, generation, fight_id):
        if (
            not isinstance(generation, str)
            or not generation
            or type(fight_id) is not int
            or not 0 < fight_id < 2**31
        ):
            raise ValueError("Invalid fight lease")
        with self.lock, self.store.connection() as db:
            row = db.execute(
                "SELECT * FROM combat_groups WHERE map_id=%s AND instance_id=%s AND group_id=%s AND status='available' FOR UPDATE",
                key,
            ).fetchone()
            if row is None:
                raise ValueError("Group is unavailable")
            members = self._members(row)
            if not members:
                raise ValueError("Group has no eligible ordinary monsters")
            if any(
                member.get("environmental_world_action_only") is True
                for member in members
            ):
                raise ValueError(
                    "Environmental interaction targets cannot enter combat"
                )
            revision = row["revision"] + 1
            db.execute(
                "UPDATE combat_groups SET status='fighting',generation=%s,fight_id=%s,revision=%s WHERE map_id=%s AND instance_id=%s AND group_id=%s",
                (generation, fight_id, revision, *key),
            )
            return (key, generation, fight_id, revision), members

    def finish(self, lease, *, defeated, db=None):
        if type(defeated) is not bool:
            raise ValueError("Outcome must be explicit")
        key, generation, fight_id, revision = lease
        if db is None:
            with self.lock, self.store.connection() as connection:
                return self.finish(lease, defeated=defeated, db=connection)
        if db.info.transaction_status != TransactionStatus.INTRANS:
            raise ValueError("Group settlement requires an active transaction")
        from wakfu_server.achievements.rii_free_practice import (
            retire_used as retire_practice,
        )

        if retire_practice(
            db, key, fight_id=fight_id, generation=generation, revision=revision
        ):
            return True
        from wakfu_server.item_test_spawns import retire_used

        if retire_used(
            db, key, fight_id=fight_id, generation=generation, revision=revision
        ):
            return True
        cursor = db.execute(
            "UPDATE combat_groups SET status=%s,generation=NULL,fight_id=NULL,revision=revision+1,defeated_at=%s WHERE map_id=%s AND instance_id=%s AND group_id=%s AND status='fighting' AND generation=%s AND fight_id=%s AND revision=%s",
            (
                "defeated" if defeated else "available",
                (
                    datetime.fromtimestamp(self.clock(), timezone.utc)
                    if defeated
                    else None
                ),
                *key,
                generation,
                fight_id,
                revision,
            ),
        )
        return cursor.rowcount == 1

    def release_session(self, generation):
        with self.lock, self.store.connection() as db:
            rows = list(
                db.execute(
                    "SELECT * FROM combat_groups WHERE status='fighting' AND generation=%s FOR UPDATE",
                    (generation,),
                )
            )
            from wakfu_server.item_test_spawns import retire_used
            from wakfu_server.achievements.rii_free_practice import (
                retire_used as retire_practice,
            )

            for prior in rows:
                retire_practice(
                    db,
                    (prior["map_id"], prior["instance_id"], prior["group_id"]),
                    fight_id=prior["fight_id"],
                    generation=generation,
                    revision=prior["revision"],
                )
                retire_used(
                    db,
                    (prior["map_id"], prior["instance_id"], prior["group_id"]),
                    fight_id=prior["fight_id"],
                    generation=generation,
                    revision=prior["revision"],
                )
            db.execute(
                "UPDATE combat_groups SET status='available',generation=NULL,fight_id=NULL,revision=revision+1 WHERE status='fighting' AND generation=%s",
                (generation,),
            )
            released = []
            for prior in rows:
                key = (prior["map_id"], prior["instance_id"], prior["group_id"])
                current = db.execute(
                    "SELECT members,status,instance_id FROM combat_groups WHERE map_id=%s "
                    "AND instance_id=%s AND group_id=%s",
                    key,
                ).fetchone()
                if current is None:
                    continue
                members = self._members(current)
                if current["status"] == "available" and members:
                    released.append(dict(key=key, members=members))
            return released

    def respawn(self, key):
        with self.lock, self.store.connection() as db:
            row = db.execute(
                "SELECT * FROM combat_groups WHERE map_id=%s AND instance_id=%s AND group_id=%s AND status='defeated' FOR UPDATE",
                key,
            ).fetchone()
            if row is None:
                raise ValueError("Only defeated groups can respawn")
            members = self._members(row)
            if not members:
                raise ValueError("Group has no eligible ordinary monsters")
            if row.get("ecology_admin_removed_ids"):
                raise ValueError("Administratively removed groups cannot respawn")
            if tuple(key[:2]) == (1409, 0):
                from wakfu_server import misty_sanctuary_controller

                if misty_sanctuary_controller.is_source_group(db, key, row["members"]):
                    raise ValueError("Defeated sanctuary groups cannot respawn")
            if db.execute(
                "SELECT 1 FROM developer_item_test_groups WHERE map_id=%s "
                "AND instance_id=%s AND group_id=%s",
                key,
            ).fetchone():
                raise ValueError("Finite developer test groups cannot respawn")
            if db.execute(
                "SELECT 1 FROM objectives_challenge_runs WHERE map_id=%s "
                "AND instance_id=%s AND group_id=%s",
                key,
            ).fetchone():
                raise ValueError("Finite challenge groups cannot respawn")
            from wakfu_server.objectives.hunts import is_hunt

            if is_hunt(db, key):
                raise ValueError("Finite public hunt groups cannot respawn")
            db.execute(
                "UPDATE combat_groups SET status='available',generation=NULL,fight_id=NULL,revision=revision+1,defeated_at=NULL WHERE map_id=%s AND instance_id=%s AND group_id=%s",
                key,
            )
            return members

    def recover_reservations(self):
        """Startup-only abort of lost fights. Never call on a live second worker."""
        with self.lock, self.store.connection() as db:
            from wakfu_server.item_test_spawns import retire_used
            from wakfu_server.achievements.rii_free_practice import (
                retire_used as retire_practice,
            )

            retired = 0
            for row in db.execute(
                "SELECT * FROM combat_groups WHERE status='fighting' FOR UPDATE"
            ).fetchall():
                retired += int(
                    retire_practice(
                        db,
                        (row["map_id"], row["instance_id"], row["group_id"]),
                        fight_id=row["fight_id"],
                        generation=row["generation"],
                        revision=row["revision"],
                    )
                )
                retired += int(
                    retire_used(
                        db,
                        (row["map_id"], row["instance_id"], row["group_id"]),
                        fight_id=row["fight_id"],
                        generation=row["generation"],
                        revision=row["revision"],
                    )
                )
            cursor = db.execute(
                "UPDATE combat_groups SET status='available',generation=NULL,fight_id=NULL,revision=revision+1 WHERE status='fighting'"
            )
            return retired + cursor.rowcount
