"""Finish one overdue event or retry one pending cleanup per World poll."""

import time

from . import (
    environmental_cleanup,
    environmental_group_population,
    environmental_resource_population,
    environmental_storage as storage,
)


class DeferredExpiry:
    def __init__(self):
        self.after = 0
        self.next_scan = 0

    def poll(self, store, world):
        if time.monotonic() < self.next_scan:
            return
        now_ms = int(store.now().timestamp() * 1000)
        # The discovery transaction holds no locks across World reservations.
        # Revisit partial batches, busy scopes and failed rows on the next lap.
        with store.connection(timeout=0.05) as db:
            row = db.execute(
                """
                SELECT e.instance_id, e.map_id, e.world_instance_id
                FROM environmental_event_instances e
                WHERE e.instance_id = (
                    SELECT instance_id FROM (
                        (SELECT instance_id FROM environmental_event_instances
                         WHERE state IN ('proposed','active') AND deadline_ms <= %s
                           AND instance_id > %s ORDER BY instance_id LIMIT 1)
                        UNION ALL
                        (SELECT instance_id FROM environmental_cleanup_outbox
                         WHERE completed_at_ms IS NULL AND instance_id > %s
                         ORDER BY instance_id LIMIT 1)
                    ) candidates ORDER BY instance_id LIMIT 1
                )
                """,
                (now_ms, self.after, self.after),
            ).fetchone()
        if row is None:
            self.after = 0
            self.next_scan = time.monotonic() + 10
            return
        self.after = row["instance_id"]
        scope = row["map_id"], row["world_instance_id"]
        if world.scope_presence(*scope) is not None:
            return
        with world.scope_barrier(*scope):
            # Include registered players in combat or still loading a scene.
            if world.registered_scope_snapshot(*scope):
                return
            with store.connection(timeout=0.05) as db:
                if not storage._scope_lock(db, *scope, wait=False):
                    return
                db.execute("SET LOCAL lock_timeout = '25ms'")
                if (
                    db.execute(
                        "SELECT 1 FROM environmental_owned_groups o JOIN combat_groups g "
                        "ON (g.map_id,g.instance_id,g.group_id)=(o.map_id,o.world_instance_id,o.group_id) "
                        "WHERE o.instance_id=%s AND o.retired_at_ms IS NULL AND g.status='fighting' LIMIT 1",
                        (self.after,),
                    ).fetchone()
                    is not None
                ):
                    return
                storage._expire_locked(db, *scope, now_ms, event_id=self.after)
                cleanup = dict(
                    map_id=scope[0], instance_id=scope[1], now_ms=now_ms, vacancy=row
                )
                environmental_cleanup.release_memberships(db, **cleanup, limit=128)
                environmental_resource_population.cleanup(db, **cleanup, limit=16)
                environmental_group_population.cleanup(db, **cleanup, limit=16)
