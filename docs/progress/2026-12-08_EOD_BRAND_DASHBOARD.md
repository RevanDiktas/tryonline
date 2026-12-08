# 2026-12-08 end of day: brand dashboard preview, live on La Fam's data

Branch: `feature/data-pipeline` (worktree `/Volumes/SanDisk/mvp_pipeline-data`). **Nothing committed, nothing deployed.**
The demo ran locally through a key-gated Cloudflare quick tunnel. It is shut down, and that URL is gone.

## Where it ended

Revan: "This looks way better… for the rest really good." His last change request was that scrolling over the globe should scroll the page, not zoom, and that the globe should start less zoomed in. Both are done and checked in a browser: a mouse-wheel scroll over the globe moved the page by 600 px.

## What was built today

### Backend (`backend/app/services/intelligence/`)
- **`chat.py`**: 12 fixed metric tools on the engine's Dataset (all channels, gross EUR, letter sizes XS–XXL kept apart from number sizes, Amsterdam time). Claude Opus 5.5 (low effort, strict tools, at most 6 tool rounds) only puts the numbers the tools return into words. Answers are at most two sentences, with charts plus a globe focus. The data is cached for 10 minutes.
- **`dashboard.py`**: everything the overview shows for any date range:
  - totals, and the period before it of the same length
  - a daily series (weekly past 120 days)
  - countries and cities, with sizes given vs sizes bought
  - sold-out moments, fit asked vs sold, the weekday × hour heatmap, buy hours
  - how often people bought the recommended size
  - the top 20 products, and the data gaps
  
  `parse_range`: Amsterdam calendar days, end date inclusive, at most 2 years.
- **`geo.py` + `geo_places.json`** (57,576 places, 2.4 MB): real city coordinates from GeoNames (CC BY 4.0; **credit is required on the page before it goes live**). Rebuilt by `backend/scripts/build_geo_places.py`; it now includes alternate names for cities over 200k people (so Den Haag → The Hague). A visit without a known city is counted as unplaced, never put at a made-up spot.
- **Routes** (`app/api/routes/intelligence.py`):
  - `POST /chat` and `GET /dashboard` need a brand login.
  - `POST /preview/chat` and `GET /preview/dashboard` return 404 unless `INTELLIGENCE_PREVIEW_SHOP` is set, the caller is on localhost, and there is no `x-forwarded-for` header.
- **Tests**: `tests/intelligence/test_chat.py`, 16 pass. They cover the tool numbers, the tool loop, the dashboard range and previous period, city placement, the inclusive and bounded date range, and the route gates.
- `requirements.txt`: `anthropic>=1.17,<2`.

### Frontend
- **`app/brand/preview/page.tsx`** (dev-only, behind `MOCK_ENABLED`; 404 in production builds):
  - **No boxes.** Whitespace and type only. Same header, tabs and chart colours as /brand.
  - **Chat always on the left**, resizable (320–760 px, saved in localStorage). An answer's charts take over the top of the right side, with "Back to overview"; an earlier answer can be shown again.
  - **Date range**: 7D / 30D / 90D / 6M / 1Y, plus a two-month calendar with shortcuts (this month, last month, Black Friday week, since orders started). Every number reloads for the range.
  - **Overview, in order**:
    - four headline numbers (with trend line and change vs the period before)
    - six facts computed from the data (click for "why")
    - the 720 px globe with a clickable country list and top cities; a country opens its numbers and size chart
    - "If you make 100 pieces" (production split by country)
    - behaviour: heatmap, buy hours, sold-out sizes, fit asked vs sold
    - sizes given vs bought, orders and size-check series, and the data gaps in one line
  - **Garments tab**: a borderless table of best sellers on live data.
- **`components/analytics/RegionalSizeGlobe.tsx`** (shared with the live /brand; new props only, nothing changes there):
  - `points` (every city), `focus`, `onSelect`, `start`, `homeDist`.
  - When it plots every city, wheel zoom is off and the country view sits at distance 6.5 so the sphere stays round.
- **Access gate**:
  - `app/brand/preview/{access.ts, enter/route.ts, layout.tsx}`: the preview needs `PREVIEW_ACCESS_KEY`. Visiting `/brand/preview/enter?key=…` sets a cookie.
  - The `chat/` and `data/` routes forward to the preview endpoints on the backend.
  - The backend itself was never exposed through the tunnel.

## Numbers checked against live data (La Fam, 2026-12-08)
- **1 year**:
  - 2,037 size checks; 2,005 placed in 987 cities across 56 countries.
  - 32 checks have no city we could look up, and 472 order lines have no country (mostly in-store sales).
- **Last 30 days**:
  - Orders: 1,218 orders and 1,755 items (+88% vs the period before).
  - Revenue: €116,933.
  - Size checks: 1,053.
  - Returns: 9 items (0.5%).
  - 83% of traced purchases were in the size we gave.
- **Black Friday week** (23–29 Nov): 666 orders, €50,988.
- **Netherlands**: the size button gives L most often (33%), but M is bought most (36%).
- **Fit**: 32.6% of quiz answers ask for a loose fit, while 20.7% of fit-tagged items sold are relaxed or oversized.

## Open items, in order
1. **Commit** the data-worktree changes on `feature/data-pipeline`. Decide first whether `frontend/components/brand-preview/lafamGeo.ts` (superseded by the live data) gets deleted.
2. **Before deploying**:
   - Set `ANTHROPIC_API_KEY` on Railway.
   - Add the GeoNames credit to the page.
   - Move `geo_places.json` loading to start-up (now it loads on first use).
3. **Bring the preview into the real /brand**, behind the brand login, using `GET /api/intelligence/dashboard`. The remaining six tabs are placeholders in the preview.
4. **Garments catalogue numbers** (products 190, missing a fit tag 136, size charts 0, in 3D 44) are still sample values from `lafam.ts`. Wire them to the database.
5. **Data gaps** (carried over from 2026-12-05/08):
   - The widget should send a product id.
   - La Fam needs a cookie banner before visits can be linked across days.
   - Scopes, the nightly run and the size-mix defect are still open.
6. RunPod drape endpoint: set `workersMin` back to 0 (due after 2026-11-12, still open).

## Restarting the demo
Key: `/Volumes/SanDisk/.cache/lafam_dash/preview_key` (never put it in git). Logs go to `/Volumes/SanDisk/.cache/lafam_dash/`.
```bash
# backend :8000 (needs INTELLIGENCE_PREVIEW_SHOP; reads the key from the main repo's backend/.env)
cd /Volumes/SanDisk/mvp_pipeline-data/backend && export ANTHROPIC_API_KEY=$(grep -E '^ANTHROPIC_API_KEY=' /Volumes/SanDisk/mvp_pipeline/backend/.env | cut -d= -f2- | tr -d '"'"'"' ') && INTELLIGENCE_PREVIEW_SHOP=la-fam-ams.myshopify.com TMPDIR=/Volumes/SanDisk/.cache/tmp .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
# frontend :3456 (Node 20)
cd /Volumes/SanDisk/mvp_pipeline-data/frontend && PREVIEW_ACCESS_KEY=$(cat /Volumes/SanDisk/.cache/lafam_dash/preview_key) NEXT_PUBLIC_SUPABASE_URL=https://cykwthsbrylonconqlfz.supabase.co NEXT_PUBLIC_SUPABASE_ANON_KEY=preview-unused NEXT_PUBLIC_API_URL=http://localhost:9 NEXT_PUBLIC_INTELLIGENCE_MOCK=1 TMPDIR=/Volumes/SanDisk/.cache/tmp PATH=$HOME/.nvm/versions/node/v20.20.0/bin:$PATH ./node_modules/.bin/next dev -p 3456
# public link (new URL every time): open <url>/brand/preview/enter?key=<key>
cloudflared tunnel --no-autoupdate --url http://127.0.0.1:3456
```
Browser checks: `/Volumes/SanDisk/.cache/pw/*.mjs` (Playwright with chromium_headless_shell-1248). Screenshots are in `~/Downloads/lafam_dashboard_preview/`.
