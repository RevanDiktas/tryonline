# Dashboard under 2 seconds, daily numbers, returns avoided + CO2, chat fix (plan, 2026-12-31)

Revan's order (2026-12-31): the dashboard opens in 2 seconds at most; start with daily totals. Orders
and size-button uses sit side by side; returns, returns avoided and CO2 prevented sit side by side;
the daily numbers stand out. After that, fix the chat agent (check or swap the API).

## Revan's choices (2026-12-31)

- Daily numbers: **both** a today strip on top (today vs yesterday, large) and large day-by-day charts below.
- Orders and size-button uses: **two columns, one chart each**, same days on both.
- Returns avoided baseline: **size-button buyers vs non-button buyers of the same products**, labelled an estimate.
- Chat API key: **later**, not in this round.

## What is wrong today (checked 2026-12-31)

- **Load time:** `chat.load_facts` reads 365 days of raw rows per store (La Fam ~600k) with OFFSET
  paging (`data.py _paged`, 1000 rows a page), so every page makes Postgres skip all earlier rows. About
  a minute on first load, cached 10 min per process. The dashboard and the chat both wait on it.
- **Crashes:** Railway logs show `/api/intelligence/dashboard` failing with a Cloudflare
  `400 Bad Request` from `SupabaseSource.load` (chat.py:134), and `_read_places` failing the same way.
  The deep OFFSET pages are the likely cause; the rollups below avoid them.
- **Chat:** every `/api/intelligence/chat` call returns 502. Railway logs:
  `401 authentication_error: invalid x-api-key`. The key on Railway (fingerprint e17879a5) is the
  same as in `mvp_pipeline/backend/.env`, and Anthropic rejects it there too. It has been revoked or
  deleted. The code is fine; a new key is needed. No other key exists on this machine.
- **Railway notice:** the CLI says `railway.toml` (Config as Code) is deprecated and "existing files
  keep working until 2027-01-01". Check after the change that deploys still build; migrate if not.

## Step 1: daily totals (backend)

Design choice: one row per store per Amsterdam day holding that day's counters, built by **the same
Python code the dashboard uses now** (Dataset, derive_sessions, norm_size, eur, geo). The numbers then
match by construction rather than a second SQL definition.

1. **Migration 018** `dashboard_daily (shop_domain, day date, payload jsonb, built_at, primary key
   (shop_domain, day))`, RLS on, service role only. `dashboard_dirty_days (shop_domain, day)`.
2. **Builder** `intelligence/daily.py`: `build_day(shop, day)` loads that one day's raw rows (keyset
   paging on (created_at, id), not OFFSET) and writes counters: orders/items/revenue/returned; size-button
   uses; per country and per city (sessions, orders, items, revenue, returned, sizes given, sizes bought);
   sizes given/bought; sold out by size; fit asked; items sold by product fit; size checks by hour (heat);
   orders by hour; per product title (items, revenue, returned, sizes); traced and same-size counts;
   returns without reason; and the avoided-returns counts from step 3.
3. **Merge** `dashboard.build_from_days(rows, start, end)`: adds the day counters and returns the same
   JSON the overview reads now, plus the new fields. Weekly series beyond 120 days stays.
4. **When days are built:** the sweeper (collection/jobs.py, every 300 s) rebuilds today and any dirty
   day; the refund/return webhook marks the order's day dirty (returns change old days); after midnight
   yesterday is rebuilt once more. A backfill script builds the past year for every store.
5. **Range meaning:** presets become whole Amsterdam days including today (7D = today + 6 days before),
   not "now minus 7×24 h". The calendar picker already uses whole days.
6. **Check before switching:** a script builds La Fam both ways (raw vs daily) for 7/30/90/180/365 days
   and every number must match. Only then does `/dashboard` read the daily rows.
7. **Speed target:** under 2 s from opening /brand to numbers on screen, measured in a browser
   (Playwright) against production, cold and warm. Also checked: login/brand lookup on the request path,
   and the globe and chat code not blocking the first paint.

The chat keeps its raw Facts in this round but no longer blocks the dashboard: keyset paging,
loaded in the background, served from cache. Moving the chat tools onto the daily rows is round 2.

## Step 2: layout (frontend, after Revan picks the direction)

- A "today" row on top with the day's numbers, large.
- Orders and size-button uses side by side over the same days.
- Returns, returns avoided and CO2 prevented side by side.
- No boxes (standing rule). Shared component stays `components/brand-overview/Workspace.tsx`.

## Step 3: returns avoided and CO2

- **Counts per day:** lines traced to a size check, and how many of those were returned; the same for
  lines not traced; plus same-size vs other-size returns among traced lines.
- **Avoided returns = (return rate of the comparison group − return rate of size-button buyers) × items
  bought by size-button buyers**, never below zero. Shown as an estimate with the comparison named.
- **CO2:** kg CO2e per avoided return, with the factor and its primary source shown next to the number.
  Our docs say ~5 kg (FASHION_FOR_GOOD_APPLICATION_DRAFT.md), with no source; find the primary source first.
- **Return coverage first:** La Fam shows 1.6% of items returned in 90 days against 25–40% in the
  industry. Check refunds/create, POS and returns handled outside Shopify before showing any avoided number.
  If coverage is incomplete, the dashboard says so next to the number.

## Step 4: chat agent

New Anthropic key (Revan creates it in the Anthropic console) → set ANTHROPIC_API_KEY on Railway →
ask a question on the live dashboard. If the key works but answers are slow, the remaining cause is
the Facts load (step 1 makes that a background load).

## Deploy

Branch from origin/feature/analytics (862fb12) in the brand worktree; migration 018 applied by me
on prod after Revan's OK; push to feature/analytics deploys Vercel + Railway; verify live.
