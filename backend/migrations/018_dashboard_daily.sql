-- 018: per-store, per-day counters for the brand dashboard (plan 2026-12-31_DASHBOARD_2S_DAILY_RETURNS_CO2).
-- payload = dashboard.day_payload() for one Amsterdam calendar day; the overview adds days up instead of
-- reading a year of raw rows. Aggregates only: no session, visitor, order or customer ids are stored.
-- The service role writes and reads (backend only); RLS is on with no policies, so the anon and
-- authenticated keys see nothing.

CREATE TABLE IF NOT EXISTS dashboard_daily (
  shop_domain     text        NOT NULL,
  day             date        NOT NULL,          -- Europe/Amsterdam calendar day
  payload         jsonb       NOT NULL,
  version         smallint    NOT NULL DEFAULT 1,
  orders          integer     NOT NULL DEFAULT 0,
  items           integer     NOT NULL DEFAULT 0,
  revenue_eur     numeric(14,4) NOT NULL DEFAULT 0,
  first_order_at  timestamptz,
  built_at        timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (shop_domain, day)
);
ALTER TABLE dashboard_daily ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON dashboard_daily FROM anon, authenticated;

-- How far each store's order_lines changes have been folded into dashboard_daily (returns and refunds
-- change old days: the sweeper rebuilds the day of every line updated after this mark).
CREATE TABLE IF NOT EXISTS dashboard_daily_state (
  shop_domain       text        PRIMARY KEY,
  lines_seen_until  timestamptz NOT NULL,
  updated_at        timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE dashboard_daily_state ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON dashboard_daily_state FROM anon, authenticated;

-- The sweeper's change scan: lines of one store updated after a moment.
CREATE INDEX IF NOT EXISTS order_lines_shop_updated_idx ON order_lines (shop_domain, updated_at);
