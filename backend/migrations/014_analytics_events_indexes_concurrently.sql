-- 014: indexes the pipeline joins need on analytics_events, built without blocking inserts.
-- CREATE INDEX CONCURRENTLY cannot run inside a transaction: apply this file on its own,
-- statement by statement (psql without -1, or the SQL editor one statement at a time).
CREATE INDEX CONCURRENTLY IF NOT EXISTS analytics_events_session_type_idx   ON analytics_events (session_id, event_type) WHERE session_id IS NOT NULL;
CREATE INDEX CONCURRENTLY IF NOT EXISTS analytics_events_visitor_idx        ON analytics_events (visitor_id) WHERE visitor_id IS NOT NULL;
CREATE INDEX CONCURRENTLY IF NOT EXISTS analytics_events_shop_type_time_idx ON analytics_events (shop_domain, event_type, created_at DESC);
