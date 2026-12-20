-- The existing scope index serves player refresh. These two queues are
-- scanned by event id across scopes, skipping all settled history.
CREATE INDEX environmental_live_expiry
    ON environmental_event_instances(instance_id) INCLUDE (deadline_ms)
    WHERE state IN ('proposed','active');
CREATE INDEX environmental_pending_cleanup
    ON environmental_cleanup_outbox(instance_id)
    WHERE completed_at_ms IS NULL;
