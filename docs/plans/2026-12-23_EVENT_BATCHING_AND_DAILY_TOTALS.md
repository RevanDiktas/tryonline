# Event batching and daily totals (plan, 2026-12-23)

Goal: take The Sting's volume (about 100x La Fam: 5-6 M events a month, peaks on sale days) without
losing events or slowing the size card, and make the brand dashboard open in about a second instead of
a minute. Nothing here is built yet. Line references are from production commit dd51a5e.

## What happens today

Ingest (browser to database):
- `size-finder.html` `track()` (:1260) and `test-viewer.html` `track()` (:1166) send one POST
  `/api/events/track` per event. test-viewer's fetch is not keepalive, so events on page close are lost.
- `/track` (events.py:118) does 2-5 database round trips per event: an uncached brand lookup
  (supabase.py:570), the insert, and for size/cart/purchase events a tryon_sessions select plus update.
- `tryon-traffic.js` `count()` (:186) sends an anonymous `/store-beacon` for every page view without
  consent. Each one becomes a full analytics_events row, and visit beacons run a JSON-path dedupe query.
- Interaction points are already batched (tryon-collect.js, tryon-traffic.js: every 10 s, 200 points
  or page hide, sendBeacon). That pattern is what the rest should copy.
- **The backend runs as one uvicorn process** (railway.toml, Dockerfile) and uses the sync Supabase client
  inside `async` handlers, so it does one database call at a time.
- Rate limits are per shopper (checked 2026-12-23): frontend/middleware.ts passes the shopper's
  address with TRYON_PROXY_SECRET, set on Vercel and Railway. The 5-minute source log
  (rate_limit.py, 862fb12) showed `events:proxy=7, other:edge=43`. If `events:edge` ever appears,
  the secret broke and shoppers share Vercel's bucket.

Dashboard (database to brand):
- `chat.load_facts` loads 365 days of raw rows per store: analytics_events twice (`load`, `_read_places`),
  plus tryon_sessions, order_lines, session_body_inputs, interaction_points. For La Fam that's about
  600k rows and over a minute. The cache lasts 10 minutes, per process.
- `dashboard.build` and the 13 chat tools then count in Python. Every number they show can be computed
  from per-day (and per-hour) counts, except a free-text product title search and the per-line
  same-size-vs-other-size return comparison, which pre-split counts can cover.
- The six older tabs (analytics.py, 20 endpoints) scan raw events the same way (120 s cache).
- There is no `(shop_domain, created_at)` index on analytics_events, and no rollup tables. The
  sweeper loop (collection/jobs.py, every 300 s) plus `claim_daily_job` is the place for a nightly job.

## Part A: batching (ingest)

A0. Done before this plan: shopper addresses already reach the limiter (see above).

A1. **`POST /api/events/batch`**: up to 50 events per request, the same `AnalyticsEvent` validation
  per event (a bad event is dropped and counted, not the whole batch), text/plain accepted so sendBeacon
  works, one rate-limit hit per batch. One bulk insert into analytics_events.
  Session updates are merged per session (one update per session per batch, not per event).
  `/track` stays for cached old clients.

A2. **One shared queue in the browser.** `tryon-collect.js` gets `TC.queue(event)`; the card and the
  PDP viewer enqueue instead of fetching. Flush every 5 s, at 20 events, and on pagehide/visibilitychange
  through sendBeacon (keepalive fetch fallback). Consent gating stays as it is (`TC.event`).

A3. **Fewer round trips per event.** Brand id by shop from a TTL cache (it never changes); store
  beacons go through the same batch insert; the visitor dedupe gets an index on
  `(shop_domain, event_type, (event_data->>'visitor_id'))` or moves to the daily counter in A4.

A4. **Consent-free page counts become counters, not rows.** `{t:'n'}` beacons increment
  `store_counts_daily (shop, day, kind) count` through one upsert. They don't need a row each, and
  they are most of the volume.

A5. **Runtime.** Ingest handlers become plain `def` (FastAPI runs them in its thread pool, so a slow
  database call no longer blocks other requests). uvicorn `--workers 3`. The in-memory caches and
  limiter become per worker, which is acceptable: limits get looser by 3x, not stricter. No Redis or
  Celery queue: after batching the database sees a few bulk inserts a second at peak, which Postgres
  handles. Add a queue only if the load test says so.

## Part B: daily totals (dashboard)

B1. **Three rollup tables** (migration 018, RLS on, service role only, all keyed by Amsterdam day):
  - `rollup_sessions` (shop, day, hour, country, city, size_given, fit_asked, sold_out, device) → sessions
  - `rollup_order_lines` (shop, day, hour, country, city, product_id, category, size_bought,
    same_size_as_given, source_name) → lines, items, revenue_eur, discount_eur, returned, returned_no_reason
  - `rollup_orders` (shop, day, hour, country) → orders, revenue_eur (distinct orders can't be summed
    from line rows)

B2. **Builder.** One SQL function `rollup_day(shop, day)` that deletes and rebuilds that day from raw
  rows, so it's safe to run again. The sweeper runs it after midnight for yesterday (claim_daily_job).
  Returns and refunds change old orders, so the refund webhook marks that order's day in
  `rollup_dirty_days` and the sweeper rebuilds marked days every 5 minutes. A backfill script builds
  the past year once per store.

B3. **Today.** Rolling windows include today, so the dashboard adds today's raw rows (small) to the
  rollups.

B4. **Switch the overview and chat.** A `RollupSource` gives `dashboard.build` and the chat tools the
  same aggregates they compute now. The raw path stays for drill-downs (product title search). The
  switch happens only after a check script runs both paths on La Fam for 7/30/90/180/365 days and
  every number matches.

B5. **Older tabs** (analytics.py) move to the rollups afterwards. Out of scope for the first round.

B6. **Index** `analytics_events (shop_domain, created_at)` created concurrently, for the builder and
  the raw today/drill-down reads.

## Order and checks

1. B6 index, B1-B3 rollups + backfill for La Fam, then the B4 check script; switch when it matches.
2. A1-A5 batching, with tests that replay a recorded La Fam day through `/batch` and compare row counts.
3. Load test: replay 100x a real La Fam sale day against a preview backend, watch latency and errors.
