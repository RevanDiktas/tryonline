# 2026-12-31 end of day: brand dashboard reads stored daily totals, new layout with returns and CO2

## In one line

The brand dashboard no longer reads a year of raw rows on first load (about a minute). It reads one
stored row per store per day. The server work dropped from 31 s to 0.5 s, but a live load still
takes 2.7–3.6 s, because Railway runs in California and the database in Ireland. It opens on today's
numbers, puts orders and size-button uses side by side, and shows returns, returns avoided and CO2.
The chat is still down: the Anthropic key on Railway is revoked.

## What shipped (feature/analytics, Vercel + Railway, live)

| Commit | What |
|---|---|
| 8546430 | Daily totals: `dashboard_daily` (migration 018), counted by the same code as before, merged per range. Sweeper rebuilds today, yesterday until final, and any day a refund touches. New layout. Returns on the day they came back. CO2 at 0.6 kg per return |
| e117eb0 | Fix: the live read crashed on the returns-estimate days and fell back to the slow path. A test now runs `overview()` on stored rows |
| 2c88676 | Sweeper keeps product/catalogue caches warm, so a brand's first visit doesn't pay for them (the first live load after the deploy took 2.9 s cold) |

Database (via the claude.ai Supabase connector, project `cykwthsbrylonconqlfz`):
- 018 applied: `dashboard_daily`, `dashboard_daily_state`, index `order_lines (shop_domain, updated_at)`.
- 019 built concurrently, valid: `analytics_events (shop_domain, created_at, id)`.
- Backfilled: La Fam 400 days, RaminStudios (ph2360-eq) 120 days. Other stores have no orders and
  stay on the raw path until backfilled.

## Speed

| | Before | Now |
|---|---|---|
| Server work for one overview, La Fam (laptop against production) | 31 s raw load + 30–95 ms counting | 0.5–0.7 s (1.9 s first call, cold) |
| First live request after deploy (RaminStudios, cold caches) | about a minute | 2.9 s, before the warm-cache fix |
| **Live, La Fam, warm caches** (Railway HTTP log `totalDuration`, Revan clicking through at 14:00) | about a minute | **7D 2.7 s · 30D 3.6 s · 90D 2.7 s** |
| Live, RaminStudios (almost no data), warm | — | 2.7 s |

**Not yet under 2 s, and the cause is distance, not data.** Railway runs the backend in `us-west2`
(California); Supabase is in `eu-west-1` (Ireland). Each of the 6–8 database calls per load crosses the
Atlantic. That's the steady ~2.7 s whatever the store size. The same code from the Netherlands takes
0.5 s. Every other endpoint pays the same, the size card for EU shoppers included.

Fix options:
1. Move the Railway service to an EU region (`europe-west4`, Amsterdam). Settings change + redeploy.
   Speeds up every endpoint. Needs Revan's OK and a check that the service has no attached volume.
2. One SQL function that returns all of a dashboard's rows in a single call (about 2 round trips
   instead of 6–8). Roughly 1 s even from California. Small migration.

## Layout (Revan's choices, 2026-12-31)

- Today strip on top: orders, size-button uses, items returned, returns avoided, CO2, each with yesterday.
- Orders | size-button uses: two columns, big total, change vs the period before, daily chart.
- Items returned | returns avoided (estimate) | CO2 prevented.
- Screenshots: `~/Downloads/brand_dashboard_2026-12-31/`.

## Definitions

- **Ranges are whole Amsterdam days**: 7D = today and the 6 days before. Previous period = the same
  number of days just before.
- **Returns count on the day they came back** (Revan), not on the order day. La Fam, 30 days: 46 items,
  3.4% of items sold in the period. Before, recent periods showed almost no returns, because returns
  arrive 16–70 days after the order.
- **Returns avoided (estimate)**: online size-button buyers vs online buyers of the same products
  without it, on orders at least 37 days old (30-day return window + 7). The range's length is shifted
  back 37 days. La Fam today: **0**, because size-button buyers returned 5.1% and others 4.4%, on only
  39 size-button items. A comparison, not proof of cause, and the page says so.
- **CO2: 0.6 kg CO2e per avoided return.** Covers reverse transport, handling and repackaging. Sources:
  University of Bamberg EUROM 2022 (795 kt over 1.3 bn items in DE) and Roichman et al. 2024,
  *Resources, Conservation & Recycling* 210:107811 (EU, 0.32–0.67 kg per item). The "~5 kg" in older
  docs (FASHION_FOR_GOOD_APPLICATION_DRAFT.md) has no source and is about 8x too high. It only appears
  if production emissions of discarded returns are added. Remove it from anything sent to brands.

## Checked

- Raw vs daily on La Fam's real data (`scripts/check_dashboard_daily.py`, windows ending at midnight):
  every number matches for 7/30/90/180/365 days. One bug found and fixed: a shopper returning more than
  12 h later was counted on two days.
- Live read vs raw (`scripts/time_dashboard_daily.py`): match for 7/30/90/365 days, including today
  and yesterday.
- 119 intelligence tests pass. TypeScript is clean.
- Railway's sweeper rebuilt both stores a minute after the deploy.
- `/api/intelligence/dashboard` without a login: 401.
- Refund capture works: the webhook sets `returned_qty` on the right line.

## Found along the way

- **Chat 502**: every call fails with `401 invalid x-api-key`. The Railway key is the same as
  `mvp_pipeline/backend/.env`, and Anthropic rejects both. A new key is needed (Revan: another time).
- The old raw loader capped each table at 400k rows (`MAX_ROWS`), which would have started cutting off
  the 1-year view.
- Railway CLI warns that `railway.toml` is deprecated after 2027-01-01. Today's builds still worked.

## Open

- **Under 2 s live**: move Railway to the EU (option 1 above), then measure again; add the single-call
  SQL function (option 2) if still needed.
- **New stores** (The Sting) need `scripts/backfill_dashboard_daily.py SHOP` once. Better: have the
  sweeper backfill stores without stored days on its own.
- Backfill costs 0.9–3 s per day from the laptop.
- Chat tools still load raw Facts (round 2: move them onto the daily rows).
- Six older tabs still have boxes and the "What should I do this week?" panel.
- Ingest batching (part A of `docs/plans/2026-12-23_EVENT_BATCHING_AND_DAILY_TOTALS.md`) before
  The Sting's volume.
