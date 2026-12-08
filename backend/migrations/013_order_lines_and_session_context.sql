-- 013: join every widget session to the order line it produced and whether it came back
--
-- Plan: docs/plans/2026-12-05_ATTRIBUTION_AND_DATA_PIPELINE.md
--
-- order_lines          one row per paid order line (orders/paid), updated by refunds/create
--                      and returns/* so each line carries its outcome. This is the label
--                      table for return-risk and size-demand models.
--   attribution        how the line was tied to a widget session, most to least exact:
--                        line_property  the line carries _tryon_session_id (widget added it)
--                        cart_session   a session in the cart attributes touched this product
--                        visitor        the cart came from a widget visitor, other product
--                        inferred       backfill: product + size + time window only
--                        none           no widget involvement found
--   attribution_confidence  1.0 for line_property; lower for the rest; backfill sets its own
--
-- session_body_inputs  what the shopper told the size quiz in this session (no account
--                      needed): gender, height, weight, age band, shape answers, fit
--                      preference. Pseudonymous: keyed by session, never by name or email.
--                      Written only when the store's banner allows analytics.
--
-- tryon_sessions gains the context that joins sessions to visitors, orders and devices.
-- analytics_events gains visitor_id and product_handle (product_id becomes the numeric
-- Shopify id going forward; the handle moves to its own column).
--
-- All written through the backend (service role) only: RLS on, no policies.
-- Apply on a Supabase branch first. Idempotent.

-- ---------------------------------------------------------------- order_lines
CREATE TABLE IF NOT EXISTS order_lines (
  id                      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  shop_domain             text NOT NULL,
  brand_id                uuid,
  order_id                text NOT NULL,
  line_id                 text NOT NULL,
  ordered_at              timestamptz NOT NULL,
  product_id              text,
  variant_id              text,
  sku                     text,
  title                   text,
  size_bought             text,
  colour                  text,
  quantity                integer NOT NULL DEFAULT 1,
  unit_price              numeric,
  currency                text,
  -- attribution
  attribution             text NOT NULL DEFAULT 'none'
                          CHECK (attribution IN ('line_property','cart_session','visitor','inferred','none')),
  attribution_confidence  numeric,
  session_id              uuid,
  visitor_id              text,
  user_id                 uuid,
  -- what the widget said, copied from the session at order time
  size_recommended        text,
  recommendation_basis    text,
  recommendation_score    numeric,
  -- order context
  is_bracketed            boolean NOT NULL DEFAULT false,
  bracket_sizes           text[],
  country                 text,
  city                    text,
  device_class            text,
  customer_email_hash     text,          -- hex sha256(DATA_HASH_PEPPER || lower(trim(email))); never the email; one helper: app/services/collection/hashing.py
  customer_id             text,          -- Shopify customer id, for customers/redact
  source_name             text,          -- web | pos | shopify_draft_order | <app id>; attribution rates use web only
  discount_amount         numeric,
  unit_price_eur          numeric,       -- unit_price converted at order time, for impact_eur
  -- outcome
  returned_qty            integer NOT NULL DEFAULT 0,
  return_reason           text,
  return_reason_note      text,
  returned_at             timestamptz,
  days_to_return          integer,
  refunded_amount         numeric,
  created_at              timestamptz NOT NULL DEFAULT now(),
  updated_at              timestamptz NOT NULL DEFAULT now(),
  UNIQUE (shop_domain, order_id, line_id)
);

CREATE INDEX IF NOT EXISTS order_lines_shop_ordered_idx   ON order_lines (shop_domain, ordered_at DESC);
CREATE INDEX IF NOT EXISTS order_lines_session_idx        ON order_lines (session_id) WHERE session_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS order_lines_visitor_idx        ON order_lines (visitor_id) WHERE visitor_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS order_lines_product_size_idx   ON order_lines (shop_domain, product_id, size_bought);
CREATE INDEX IF NOT EXISTS order_lines_attribution_idx    ON order_lines (shop_domain, attribution);
CREATE INDEX IF NOT EXISTS order_lines_email_hash_idx     ON order_lines (customer_email_hash) WHERE customer_email_hash IS NOT NULL;
CREATE INDEX IF NOT EXISTS order_lines_customer_idx       ON order_lines (shop_domain, customer_id) WHERE customer_id IS NOT NULL;

ALTER TABLE order_lines ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------- session_body_inputs
CREATE TABLE IF NOT EXISTS session_body_inputs (
  session_id     uuid PRIMARY KEY,
  shop_domain    text NOT NULL,
  visitor_id     text,
  user_id        uuid,
  gender         text CHECK (gender IN ('female','male','other')),
  height_cm      numeric CHECK (height_cm BETWEEN 120 AND 230),
  weight_kg      numeric CHECK (weight_kg BETWEEN 30 AND 250),
  age_band       text CHECK (age_band IN ('18-24','25-34','35-44','45-54','55-64','65+')),  -- under 18: nothing stored at all
  shape          jsonb,                 -- { chest|belly|hips: -1|0|1 }
  fit_preference text CHECK (fit_preference IN ('tight','regular','loose')),
  estimate       jsonb,                 -- implied chest/waist/hips cm, for reporting
  source         text NOT NULL CHECK (source IN ('quiz','passport','measure')),                  -- quiz | passport | measure
  created_at     timestamptz NOT NULL DEFAULT now(),
  updated_at     timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS session_body_inputs_shop_idx    ON session_body_inputs (shop_domain, created_at DESC);
CREATE INDEX IF NOT EXISTS session_body_inputs_visitor_idx ON session_body_inputs (visitor_id) WHERE visitor_id IS NOT NULL;

ALTER TABLE session_body_inputs ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------- tryon_sessions context
ALTER TABLE tryon_sessions ADD COLUMN IF NOT EXISTS visitor_id        text;
ALTER TABLE tryon_sessions ADD COLUMN IF NOT EXISTS product_handle    text;
ALTER TABLE tryon_sessions ADD COLUMN IF NOT EXISTS shopify_product_id text;
ALTER TABLE tryon_sessions ADD COLUMN IF NOT EXISTS source            text;     -- size_finder | tryon | ar
ALTER TABLE tryon_sessions ADD COLUMN IF NOT EXISTS device_class      text;     -- mobile | tablet | desktop
ALTER TABLE tryon_sessions ADD COLUMN IF NOT EXISTS os                text;
ALTER TABLE tryon_sessions ADD COLUMN IF NOT EXISTS browser           text;
ALTER TABLE tryon_sessions ADD COLUMN IF NOT EXISTS viewport          text;     -- e.g. 390x844
ALTER TABLE tryon_sessions ADD COLUMN IF NOT EXISTS connection_type   text;     -- 4g | 3g | wifi... (Chromium only)
ALTER TABLE tryon_sessions ADD COLUMN IF NOT EXISTS locale            text;
ALTER TABLE tryon_sessions ADD COLUMN IF NOT EXISTS timezone          text;
ALTER TABLE tryon_sessions ADD COLUMN IF NOT EXISTS local_hour        smallint;
ALTER TABLE tryon_sessions ADD COLUMN IF NOT EXISTS local_weekday     smallint; -- 0 = Sunday
ALTER TABLE tryon_sessions ADD COLUMN IF NOT EXISTS referrer_host     text;
ALTER TABLE tryon_sessions ADD COLUMN IF NOT EXISTS utm               jsonb;
ALTER TABLE tryon_sessions ADD COLUMN IF NOT EXISTS is_returning      boolean;
ALTER TABLE tryon_sessions ADD COLUMN IF NOT EXISTS consent_analytics boolean;

CREATE INDEX IF NOT EXISTS tryon_sessions_visitor_idx ON tryon_sessions (visitor_id) WHERE visitor_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS tryon_sessions_shop_product_idx ON tryon_sessions (shop_domain, shopify_product_id);

-- ---------------------------------------------------------------- analytics_events keys
ALTER TABLE analytics_events ADD COLUMN IF NOT EXISTS visitor_id     text;
ALTER TABLE analytics_events ADD COLUMN IF NOT EXISTS product_handle text;

-- Indexes on analytics_events are in 014 (CREATE INDEX CONCURRENTLY, outside a transaction).

-- ================================================================ collection, round 2
-- Rows Faslet / eComID collect that we did not (see plan, "Gap list").

-- Returns: line-level reason from Shopify Returns (returns/* webhooks, read_returns scope).
-- Reasons use Shopify's enum: SIZE_TOO_SMALL, SIZE_TOO_LARGE, UNWANTED, NOT_AS_DESCRIBED,
-- WRONG_ITEM, DEFECTIVE, STYLE, COLOR, OTHER, UNKNOWN.
ALTER TABLE order_lines ADD COLUMN IF NOT EXISTS return_status text;   -- requested | open | closed | declined
ALTER TABLE order_lines ADD COLUMN IF NOT EXISTS return_id     text;
CREATE INDEX IF NOT EXISTS order_lines_return_reason_idx ON order_lines (shop_domain, return_reason) WHERE returned_qty > 0;

-- Consent: every change in the store's banner, so we can prove what we were allowed to do.
CREATE TABLE IF NOT EXISTS consent_log (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  shop_domain  text NOT NULL,
  visitor_id   text NOT NULL,
  analytics    boolean NOT NULL,
  marketing    boolean,
  preferences  boolean,
  sale_of_data boolean,
  region       text,                 -- what Shopify reported (e.g. EU, US-CA)
  source       text NOT NULL DEFAULT 'shopify_customer_privacy',
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS consent_log_visitor_idx ON consent_log (shop_domain, visitor_id, created_at DESC);
ALTER TABLE consent_log ENABLE ROW LEVEL SECURITY;

-- Interactions: batched behaviour on the product page and in the widget.
--   kind       click | tap | hover | scroll | dwell | rotate | zoom | open | close | size_chart_view
--   element    stable name of what was touched (size_button:m, gallery, size_chart, viewer, add_to_cart...)
--   x, y       position relative to that element, 0..1 (not page pixels), for heatmaps
--   value      kind-specific number: scroll depth 0..1, dwell ms, zoom factor, rotate degrees
CREATE TABLE IF NOT EXISTS interaction_points (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  shop_domain text NOT NULL,
  session_id  uuid,
  visitor_id  text,
  product_id  text,
  surface     text NOT NULL CHECK (surface IN ('pdp','size_finder','viewer','ar')),        -- pdp | size_finder | viewer | ar
  kind        text NOT NULL CHECK (kind IN ('click','tap','hover','scroll','dwell','rotate','zoom','open','close','size_chart_view')),
  element     text,
  x           real,
  y           real,
  value       real,
  t_ms        integer,              -- ms since the page / widget opened
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS interaction_points_shop_product_idx ON interaction_points (shop_domain, product_id, created_at DESC);
CREATE INDEX IF NOT EXISTS interaction_points_session_idx      ON interaction_points (session_id) WHERE session_id IS NOT NULL;
ALTER TABLE interaction_points ENABLE ROW LEVEL SECURITY;

-- Products: attributes that let behaviour be read as style (colour, pattern, material,
-- category, fit), synced from Shopify (options, tags, product_type, metafields).
CREATE TABLE IF NOT EXISTS product_attributes (
  shop_domain     text NOT NULL,
  product_id      text NOT NULL,     -- numeric Shopify id
  handle          text,
  title           text,
  category        text,              -- tops | bottoms | outerwear | dresses | knitwear | accessories | footwear
  colour          text,
  colour_family   text,              -- black | white | grey | blue | red | green | yellow | pink | purple | brown | beige | multi
  pattern         text,              -- solid | stripe | check | dot | print | logo | other
  material        text,
  fit             text,              -- slim | regular | relaxed | oversized
  price           numeric,
  currency        text,
  sizes           text[],
  stock_by_size   jsonb,             -- { "s": 4, "m": 0, ... }
  updated_at      timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (shop_domain, product_id)
);
CREATE INDEX IF NOT EXISTS product_attributes_handle_idx ON product_attributes (shop_domain, handle);
ALTER TABLE product_attributes ENABLE ROW LEVEL SECURITY;

-- Shopper return rate inside one brand (eComID computes one across brands and uses it for
-- return fees; we keep it per brand and never use it to price anything for the shopper).
CREATE TABLE IF NOT EXISTS shopper_brand_stats (
  shop_domain          text NOT NULL,
  shopper_key          text NOT NULL,   -- visitor_id, or 'u:'||user_id, or 'e:'||email hash
  orders               integer NOT NULL DEFAULT 0,
  lines                integer NOT NULL DEFAULT 0,
  lines_returned       integer NOT NULL DEFAULT 0,
  size_returns         integer NOT NULL DEFAULT 0,
  bracketed_orders     integer NOT NULL DEFAULT 0,
  style_affinity       jsonb,            -- { colour_family: {...}, pattern: {...}, category: {...} } shares 0..1
  first_order_at       timestamptz,
  last_order_at        timestamptz,
  updated_at           timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (shop_domain, shopper_key)
);
ALTER TABLE shopper_brand_stats ENABLE ROW LEVEL SECURITY;

-- ================================================================ intelligence layer
-- signals: what the engine found, one row per finding per run.
-- actions: what the brand should do about it, with money attached and a lifecycle.
-- action_outcomes: what happened after, measured against the baseline. The accept→outcome
-- record is what lets actions move from "proposed" to "auto" per brand and action type.
CREATE TABLE IF NOT EXISTS brand_signals (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  shop_domain   text NOT NULL,
  run_id        uuid NOT NULL,
  kind          text NOT NULL,      -- size_curve | fit_drift | return_hotspot | bracketing | lost_demand | segment | funnel_leak | style_shift | chart_mismatch
  subject_type  text NOT NULL,      -- product | variant | size | segment | region | device | brand
  subject_id    text,
  metrics       jsonb NOT NULL,     -- numbers behind the finding
  evidence_n    integer NOT NULL,   -- rows it rests on
  confidence    numeric NOT NULL,   -- 0..1
  window_start  date NOT NULL,
  window_end    date NOT NULL,
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS brand_signals_shop_kind_idx ON brand_signals (shop_domain, kind, created_at DESC);
ALTER TABLE brand_signals ENABLE ROW LEVEL SECURITY;

CREATE TABLE IF NOT EXISTS brand_actions (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  shop_domain      text NOT NULL,
  signal_id        uuid REFERENCES brand_signals(id) ON DELETE SET NULL,
  dedupe_key       text NOT NULL,   -- kind:subject, so a re-run updates instead of duplicating
  action_type      text NOT NULL,   -- adjust_size_curve | fix_size_chart | add_fit_note | restock_size | review_product | target_segment | fix_funnel | bracketing_nudge
  title            text NOT NULL,
  rationale        text NOT NULL,   -- why, in one or two sentences, with the numbers
  payload          jsonb NOT NULL,  -- machine-readable change (e.g. new size curve, note text)
  impact_eur       numeric,         -- expected value per 30 days
  impact_basis     text,            -- how impact_eur was computed
  confidence       numeric NOT NULL,
  priority         numeric NOT NULL,-- impact × confidence, for sorting
  autonomy_level   text NOT NULL DEFAULT 'suggest',  -- suggest | one_click | auto
  status           text NOT NULL DEFAULT 'proposed', -- proposed | accepted | dismissed | executed | expired
  decided_by       uuid,
  decided_at       timestamptz,
  dismiss_reason   text,
  executed_at      timestamptz,
  expires_at       timestamptz,
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_at       timestamptz NOT NULL DEFAULT now(),
  UNIQUE (shop_domain, dedupe_key)
);
CREATE INDEX IF NOT EXISTS brand_actions_feed_idx ON brand_actions (shop_domain, status, priority DESC);
ALTER TABLE brand_actions ENABLE ROW LEVEL SECURITY;

CREATE TABLE IF NOT EXISTS action_outcomes (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  action_id       uuid NOT NULL REFERENCES brand_actions(id) ON DELETE CASCADE,
  measured_at     timestamptz NOT NULL DEFAULT now(),
  metric          text NOT NULL,      -- return_rate | size_return_rate | conversion | sold_out_views | revenue
  baseline        numeric,
  observed        numeric,
  delta           numeric,
  realised_eur    numeric,
  n               integer,
  notes           text
);
CREATE INDEX IF NOT EXISTS action_outcomes_action_idx ON action_outcomes (action_id, measured_at DESC);
ALTER TABLE action_outcomes ENABLE ROW LEVEL SECURITY;

-- model_runs: every model fit, with its validation, so we only ship models that beat the baseline.
CREATE TABLE IF NOT EXISTS model_runs (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  shop_domain   text,               -- null = pooled across brands (anonymised features only)
  model         text NOT NULL,      -- return_risk_gbm | return_risk_mlp | size_demand | segments
  trained_at    timestamptz NOT NULL DEFAULT now(),
  n_train       integer,
  n_valid       integer,
  metrics       jsonb NOT NULL,     -- auc, brier, logloss, baseline_*, mae ...
  beats_baseline boolean NOT NULL,
  promoted      boolean NOT NULL DEFAULT false,
  params        jsonb,
  feature_names text[]
);
ALTER TABLE model_runs ENABLE ROW LEVEL SECURITY;

-- ================================================================ hardening
-- analytics_events accepted inserts from anyone holding the anon key, bypassing the API's
-- validation and rate limit; nothing in the frontend writes it directly (checked 2026-12-05).
-- Training data must only arrive through the API.
DROP POLICY IF EXISTS "Users can insert own events" ON analytics_events;

-- ================================================================ updated_at
CREATE OR REPLACE FUNCTION pipeline_touch_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN NEW.updated_at := now(); RETURN NEW; END $$;
DO $$ DECLARE t text; BEGIN
  FOREACH t IN ARRAY ARRAY['order_lines','session_body_inputs','product_attributes','shopper_brand_stats','brand_actions'] LOOP
    EXECUTE format('DROP TRIGGER IF EXISTS %I ON %I', t || '_touch', t);
    EXECUTE format('CREATE TRIGGER %I BEFORE UPDATE ON %I FOR EACH ROW EXECUTE FUNCTION pipeline_touch_updated_at()', t || '_touch', t);
  END LOOP;
END $$;

-- ================================================================ retention
-- Defaults, to confirm with Revan and publish in the privacy notice:
--   interaction_points   180 days   raw behaviour; aggregates live on in brand_signals
--   session_body_inputs  24 months  anonymous shoppers only (account holders keep it with the account)
--   consent_log          36 months  proof of what we were allowed to do
--   order_lines          brand contract term; removed by shop/redact and customers/redact
-- Runs daily from pg_cron (015, opt-in) or from backend/scripts/run_intelligence.py --purge.
CREATE OR REPLACE FUNCTION purge_expired_pipeline_data() RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE a int; b int; c int;
BEGIN
  DELETE FROM interaction_points  WHERE created_at < now() - interval '180 days';                    GET DIAGNOSTICS a = ROW_COUNT;
  DELETE FROM session_body_inputs WHERE created_at < now() - interval '24 months' AND user_id IS NULL; GET DIAGNOSTICS b = ROW_COUNT;
  DELETE FROM consent_log         WHERE created_at < now() - interval '36 months';                   GET DIAGNOSTICS c = ROW_COUNT;
  UPDATE compliance_requests SET export = NULL, customer_id = NULL
    WHERE (export IS NOT NULL OR customer_id IS NOT NULL) AND topic = 'customers/data_request'
    AND (fetched_at IS NOT NULL OR created_at < now() - interval '30 days');
  RETURN jsonb_build_object('interaction_points', a, 'session_body_inputs', b, 'consent_log', c);
END $$;
REVOKE ALL ON FUNCTION purge_expired_pipeline_data() FROM PUBLIC, anon, authenticated;

-- ================================================================ checkout pixel links
-- Buy-it-now / Shop Pay / accelerated checkout skip the cart, so cart attributes never reach
-- the order. The TryOn Web Pixel (customer events, runs under Shopify's own consent gating)
-- reports checkout_completed with the visitor id it reads from the store's localStorage.
-- The pixel can arrive before or after orders/paid: whichever comes second links the order.
CREATE TABLE IF NOT EXISTS checkout_links (
  shop_domain     text NOT NULL,
  order_id        text,               -- from checkout.order.id when present
  checkout_token  text NOT NULL,
  visitor_id      text NOT NULL,
  session_ids     uuid[],             -- recent widget sessions of this visitor, newest last
  created_at      timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (shop_domain, checkout_token)
);
CREATE INDEX IF NOT EXISTS checkout_links_order_idx ON checkout_links (shop_domain, order_id) WHERE order_id IS NOT NULL;
ALTER TABLE checkout_links ENABLE ROW LEVEL SECURITY;
ALTER TABLE order_lines ADD COLUMN IF NOT EXISTS checkout_token text;

-- ================================================================ compliance records
-- Added by backend-collection (2026-12-05): contract amendment 8 asks customers/data_request
-- to "store an export record" and no table held one. One row per compliance webhook:
-- data_request rows carry the export (pseudonymous pipeline rows only, no email), redact rows
-- carry only counts. shop/redact removes the shop's rows here too.
CREATE TABLE IF NOT EXISTS compliance_requests (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  shop_domain  text NOT NULL,
  topic        text NOT NULL CHECK (topic IN ('customers/data_request','customers/redact','shop/redact')),
  request_id   text,               -- data_request.id from Shopify, when sent
  customer_id  text,
  export       jsonb,              -- data_request: the rows found; redact: { table: rows_deleted }
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS compliance_requests_shop_idx ON compliance_requests (shop_domain, created_at DESC);
ALTER TABLE compliance_requests ENABLE ROW LEVEL SECURITY;

-- ================================================================ review round 2 (2026-12-05)
-- Under-18 sessions are flagged in the database, not in one process's memory, so every
-- replica, restart and later order sees it (review #9).
ALTER TABLE tryon_sessions ADD COLUMN IF NOT EXISTS is_minor boolean NOT NULL DEFAULT false;

-- Compliance requests are recorded first and processed with retries, so a failure is
-- visible and retried instead of acknowledged and lost (review #14). The export is kept
-- only until the merchant fetches it or 30 days pass (review #15).
ALTER TABLE compliance_requests ADD COLUMN IF NOT EXISTS status       text NOT NULL DEFAULT 'pending';
ALTER TABLE compliance_requests ADD COLUMN IF NOT EXISTS attempts     integer NOT NULL DEFAULT 0;
ALTER TABLE compliance_requests ADD COLUMN IF NOT EXISTS last_error   text;
ALTER TABLE compliance_requests ADD COLUMN IF NOT EXISTS payload      jsonb;        -- the webhook body, minus raw email
ALTER TABLE compliance_requests ADD COLUMN IF NOT EXISTS processed_at timestamptz;
ALTER TABLE compliance_requests ADD COLUMN IF NOT EXISTS fetched_at   timestamptz;
CREATE INDEX IF NOT EXISTS compliance_requests_pending_idx ON compliance_requests (status, created_at) WHERE status IN ('pending','failed');

-- One measured outcome per action and metric, replaced on each run instead of piling up
-- (review #16: realised € was summed across runs).
DELETE FROM action_outcomes a USING action_outcomes b
  WHERE a.action_id = b.action_id AND a.metric = b.metric AND a.id < b.id;
CREATE UNIQUE INDEX IF NOT EXISTS action_outcomes_action_metric_uq ON action_outcomes (action_id, metric);
ALTER TABLE action_outcomes ADD COLUMN IF NOT EXISTS verdict text;   -- positive | inconclusive | negative
ALTER TABLE action_outcomes ADD COLUMN IF NOT EXISTS realised_eur_low numeric;

-- Snooze as a real column (it lived in payload).
ALTER TABLE brand_actions ADD COLUMN IF NOT EXISTS snoozed_until timestamptz;

-- ================================================================ review round 3 (2026-12-06), backend-collection
-- Compliance requests: claimed under a lease so the background task and the in-process
-- sweeper never process one twice (N3); redeliveries deduped on the data_request id, or on
-- the payload hash within 24 h when Shopify sends none.
ALTER TABLE compliance_requests ADD COLUMN IF NOT EXISTS processing_until timestamptz;
ALTER TABLE compliance_requests ADD COLUMN IF NOT EXISTS payload_hash     text;
CREATE UNIQUE INDEX IF NOT EXISTS compliance_requests_request_uq
  ON compliance_requests (shop_domain, topic, request_id) WHERE request_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS compliance_requests_dedupe_idx
  ON compliance_requests (shop_domain, topic, payload_hash, created_at DESC);
CREATE INDEX IF NOT EXISTS compliance_requests_lease_idx
  ON compliance_requests (processing_until) WHERE status = 'processing';

-- Daily jobs run once across replicas and restarts (N4): a guard row per job.
CREATE TABLE IF NOT EXISTS pipeline_job_runs (
  job          text PRIMARY KEY,          -- e.g. purge_expired_pipeline_data
  last_run_at  timestamptz NOT NULL
);
ALTER TABLE pipeline_job_runs ENABLE ROW LEVEL SECURITY;

-- The Web Pixel may report session ids without a visitor id (N7).
ALTER TABLE checkout_links ALTER COLUMN visitor_id DROP NOT NULL;
