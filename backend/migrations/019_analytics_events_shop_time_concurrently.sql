-- 019: the day builder reads one store's events for one day (shop_domain + created_at range, all event
-- types). CREATE INDEX CONCURRENTLY cannot run in a transaction: run this statement on its own.
CREATE INDEX CONCURRENTLY IF NOT EXISTS analytics_events_shop_time_idx ON analytics_events (shop_domain, created_at, id);
