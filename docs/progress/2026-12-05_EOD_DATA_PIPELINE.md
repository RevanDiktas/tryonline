# 2026-12-05 — Shopper data pipeline and brand action engine (end of day)

Branch `feature/data-pipeline`, worktree `/Volumes/SanDisk/mvp_pipeline-data`, branched from `origin/feature/analytics` (47a2772). **Nothing committed, pushed, deployed or applied.** The only production change today is `DATA_HASH_PEPPER` on Railway (set with `--skip-deploys`, live on the next deploy).

## Why
Every brand action and every model needs labels: body → size recommended → size bought → kept or returned. On La Fam those labels barely existed, so the first job was linking, the second was collecting what Faslet/eComID collect, the third was turning it into actions a brand can approve (SaaS → service-as-software).

## What we found (measured, La Fam)
- 133 widget add-to-carts since 6 Oct; 34 reach an order. 0 of 2,026 orders carry a visitor id; the traffic beacon has never recorded a row.
- Root causes: La Fam runs extension `la-fam-11`, built before the visitor/cart tagging commit (`tryon-traffic.js` 404s on its CDN); the session only lived on the widget's own cart line (lost when shoppers re-add, switch size or start a new cart); widget events used the URL handle while orders use numeric ids; add-to-cart was logged before the store accepted it; anonymous quiz answers never left the browser; return reasons were never captured.
- Last 60 days: 2,012 paid orders, 2,952 lines, of which 1,077 are POS (never reachable by the widget, now excluded from rates). 86 of 102 labelled lines bought the recommended size.

## What was built
**Schema** — `backend/migrations/013` (10 new tables + `checkout_links`, `compliance_requests`; columns on `tryon_sessions` / `analytics_events`; CHECKs, `updated_at` triggers, retention function), `014` (analytics_events indexes, `CONCURRENTLY`), `015` (opt-in pg_cron retention). Verified twice on production inside `BEGIN … ROLLBACK`; production unchanged. Closes the anon INSERT policy on `analytics_events`.

**Collection + attribution (backend)** — extended session/track/beacon endpoints; new body-inputs, interactions, consent, checkout-pixel endpoints; `order_lines` written by orders/paid, updated by refunds and the new returns webhook; attribution ladder line_property → cart_session → visitor → none, with confidence; backfill (dry-run default) infers 68 more lines; product attribute sync; Shopify privacy requests (redact/export) now actually cover every pipeline table plus `analytics_events` and `tryon_sessions` (they did nothing before, and the legacy routes logged raw emails); checkout pixel activation at install + `scripts/activate_pixel.py`.

**Widget (storefront)** — consent fails closed and waits for the store's banner; EEA/UK/CH visitor with no recorded decision = not allowed (catches banners not synced to Shopify); without consent only ID-free counts; reject wipes ids and queued data; cart attributes `_tryon_visitor_id / _tryon_session_id / _tryon_session_ids` survive cart edits; confirmed cart adds; numeric product ids; quiz answers sent after consent (nothing for under-18s; age band split into Under 18 / 18-24); session context and batched interactions; quiz answers remembered across visits only with "preferences" consent; Web Pixel for buy-it-now / Shop Pay. +7.4 KB gzip on the store page. Drape lock in test-viewer.html byte-identical.

**Intelligence engine** — signals: size curve, fit drift, size-chart mismatch, return hotspots, bracketing, lost demand (sold-out), body/fit segments, funnel leaks, style shifts. Shrinkage, two-stage FDR, Simpson guard, materiality-bar tests. Actions with € ranges, felt units, evidence labels, "what happens", dismiss-reason feedback, snooze, autonomy rule (≥5 accepted with positive measured outcomes). "Saved" measured by difference-in-differences vs untouched products. Models: return risk (baselines vs gradient boosting vs small neural net, promoted only when it beats baseline with a bootstrap gain and calibration), size-demand forecast, segment stability. API `/api/intelligence/*` brand-scoped; CLI `scripts/run_intelligence.py`.

**Dashboard** — `/brand/intelligence`: "What should I do this week?", top 3 verb-first actions, worth ≈ € range, evidence label, Do it / Mark as done / Not now / Doesn't apply; charts only as evidence; Explore tab; low-data state says what unlocks the next recommendation; top-3 module on `/brand`. (Alignment to the final API was in progress at end of day — see "State at close".)

**Compliance** — live test of 3 Faslet and 3 eComID stores (Dutch IP): eComID waits for the store's banner (our model); Faslet sends a persistent id and body answers even after "reject all" (not a standard to copy). Rules and standards summarised with sources in `docs/compliance/2026-12-05_CONSENT_MODEL.md`; every storage key in `docs/compliance/STORAGE_LIST.md`.

## Verification
| Suite | Result |
|---|---|
| Backend (collection 157 + intelligence 41) | 198 pass |
| Widget browser tests (fake Shopify storefront, consent matrix, adversarial) | 23 pass on my run; 27 after the last two consent changes (agent's run; rerun next session) |
| Checkout pixel unit tests | 8 pass |
| Engine stress test (13 scenarios × 20 seeds) | recall 0.95, false discovery 1.7%; 0 findings in standard/small null worlds |
| Return-risk model (held-out by time) | AUC 0.667 vs 0.540 best baseline; neural net 0.648, never promoted |
| La Fam read-only dry run | 0 actions (correct: no sizes, reasons or body data on orders yet); readiness shows 1 signal ready, others need 3–40× more data |

## Decisions made today (Revan)
Consent through the store's banner, aligned to the standard, not to competitors · add every row Faslet/eComID collect · dashboard is a call-to-action surface · split age band · set the pepper · ID-free counts before consent · session link on the widget's cart line only with consent · remembered quiz answers = preferences consent.

## Before deploy (needs Revan's go, in order)
1. Apply 013, then 014 (statement by statement), then decide on 015 (pg_cron).
2. Push `feature/data-pipeline` into `feature/analytics` → Railway + Vercel deploy (backend works before and after 013).
3. Deploy the La Fam extension (`shopify.app.lafam.toml`, Node 20); test on the live store: cart attributes in `/cart.js`, beacons land, consent reject wipes, a test order produces an `order_lines` row.
4. La Fam re-approves scopes: `read_returns`, `write_pixels`, `read_customer_events`. Then `scripts/activate_pixel.py --shop la-fam-ams.myshopify.com --write`.
5. `scripts/sync_product_attributes.py --write`, then `scripts/backfill_order_lines.py --write`.
6. Open scope decisions: `read_products` + `read_inventory` (stock in size curves), `read_all_orders` (backfill > 60 days), Protected Customer Data level 2 (email hash).

## Not done / known gaps
- Dashboard alignment to the final API and the second code review: finishing at close; results appended below.
- Join key for history: sessions before the widget update carry handles only; priced actions for old data need `product_attributes` synced first.
- `add_fit_note` can't execute until the app has `write_products`; `fix_size_chart` only where a brand size chart covers the category.
- Lost-demand signal is power-limited (recall 0.70 at standard volume).
- Business documents: DPA template (consent/banner on the merchant), sub-processor list, records of processing, DPIA, published retention periods and photo limit.
- La Fam's own banner not yet tested with the consent probe (`/Volumes/SanDisk/.cache/pw/scripts/consent_probe.js`).
- The widget's quiz answers stay visit-only on stores running the old extension until it's updated.

## State at close
(appended below when the running jobs report)

### Second code review (idle session, 2026-12-05) — blocks deploy until fixed
C = confirmed by reading code, S = suspected. Paths under backend/app unless noted.

**Attribution / security (wrong links are worse than missing ones)**
1. [C] Any UUID in the `_tryon_session_id` line property gets line_property/1.0 with no check that the session exists, is this shop's, matches the product or falls in the window; session lookups have no shop filter (attribution.py:521-524, supabase.py:1176/1190). Cross-tenant label leak. Fix: shop-filter, require same shop + product match + window, else none.
2. [C] Checkout pixel endpoint trusts caller-supplied order_id/sids and overwrites checkout_links (events.py:378-397). Fix: join only on the paid order's checkout_token, insert-only, reject foreign/late sids.
3. [C] Every consented page viewer becomes "visitor" 0.4 and gets the newest session attached even for unrelated products (attribution.py:541-549). Fix: visitor only if the visitor has a widget session; no session_id without a product match.
4. [C] /track accepts any shop/session/user_id and unbounded metadata; forged size_recommended poisons order_lines (events.py:75-116). Fix: known shop, session.shop == shop, cap metadata, proven user id.
5. [C] /tryon-session: no rate limit, no shop check, trusts body user_id (events.py:119-171).
6. [C] Rate limits key on the client-controlled first X-Forwarded-For hop (rate_limit.py:27-30).

**Consent**
7. [C] Server never enforces consent: /track stores visitor_id + raw UA/IP; store-beacon attaches visitor to sessions with consent_analytics=false (no shop check); /interactions doesn't check the session.
8. [C] Withdrawal clears localStorage but not the cart attributes; orders after "no" still link (tryon-traffic.js:167-171). Fix: blank the cart attributes on refusal; server ignores ids whose latest consent_log is false.
9. [C] Under-18 flag is per-process memory (events.py:39); lost on other replicas/restarts/day 2. Fix: persist tryon_sessions.is_minor, check in attribution.
10. [C] tryon-collect.js suppress() still sends visitor_id/context on session/events (line 225).
11. [S] tell() posts visitor_id with targetOrigin '*' (tryon-traffic.js:283). Use BASE origin.
12. [S] Pixel reads localStorage on the checkout origin; differing checkout domains get nothing. Test on La Fam.

**Compliance**
13. [C] redact/data_request only find data via order_lines: miss customers without order_lines and all user_id-keyed rows (supabase.py:1250-1288). Fix: resolve email hash → account → user_id.
14. [C] Errors swallowed with 200, no retry; inline against Shopify's 5 s deadline (webhooks.py:337-338). Fix: pending row first, async with retry, alert.
15. [C] data_request export stores full rows incl. raw IP/UA in compliance_requests, no retention, no delivery. Fix: strip, purge, merchant fetch.

**Intelligence (€ overstatement)**
16. [C] realised_eur summed across every run's outcome rows (~30× with nightly runs), incl. inconclusive/negative (store.py:338-340, 72-75). Fix: upsert (action_id, metric), latest only, positive DiD only, lower bound.
17. [C] Overlapping actions claim the same returns and impact_eur_open adds them (store.py:78, return_hotspot.py:44-48, actions.py:415-419). Fix: dedupe by product, headline low bound.
18. [C] style_shift multiplies by unbounded relative change (actions.py:337-338). Use capped absolute change.
19. [C] Non-EUR prices treated as EUR (data.py:528).
20. [C] lost_demand extrapolates one day ×30 (lost_demand.py:47-54). Require ≥14 days.
21. [C] DiD pre-period overlaps the detection window (regression to the mean looks like success); category-wide chart fixes contaminate the same-category control; restock measured at product level (outcomes.py:63/93-95, store.py:303-307/392-404).
22. [C] Model promotion: baseline picked on held-out set, no multiple-comparison correction, bootstrap ignores order clustering, 21-day maturity < 30-day return window (return_risk.py:146).
23. [S] execute updates brand_size_charts by payload chart_id without brand filter (store.py:392-405).
24. [S] POST /run limit is in-memory per worker and synchronous; /readiness reruns every signal.

Confirmed fine: BH/FDR maths, brand scoping of intelligence routes, idempotent order_lines upsert, client consent gating (fails closed, EEA undecided = no), line-property gating, pixel customer_privacy, drape lock untouched. LOOP_LOG.md is missing from the worktree.

**Next session order:** fix 1–10, 13–21, 23 (and 22/24 if time), add a test per finding, rerun all suites, ask for a third review pass, then the approved deploy order.

---

## 2026-12-06 — review rounds 2 and 3 fixed (end of day)

Still on `feature/data-pipeline`, uncommitted. Nothing deployed, no migration applied.

### Done today
- **Round-2 review (24 findings): all fixed test-first.** Collection #1–9 and #13–15: shop-scoped attribution, insert-only pixel links, server-enforced consent, a persisted minor flag, privacy requests through accounts, stripped exports. Widget #8, #10–12. Intelligence #16–24: no stacked "saved", overlap allocation, capped style shift, EUR only, 14-day sold-out floor, a fixed DiD design, stricter model promotion, brand-scoped size charts, a durable run limit.
- **Round-3 review: fixed.**
  - **N1 (blocker):** "consent unknown" was stored as a refusal, so every La Fam order would have gone unattributed. Consent is now three states (true / false / null), with `POST /api/events/session-consent` for late answers. Null sessions link through the line property or a consent_log row saying yes.
  - **N3/N4:** compliance requests are deduped, leased and swept every 5 min (`GET /health/compliance`), with a daily retention purge, and identifiers are nulled after processing.
  - **N5–N8:** legacy GDPR URLs run in the background; the minor flag needs a matching shop; the pixel accepts session ids without a visitor id; `scripts/check_schema.py`; a startup warning when the secrets are missing.
  - **I1–I6:** dismissals and snoozes honoured in production; allocation claims exactly the true excess; the outcome metric matches the action; the store degrades cleanly when part of 013 is missing; the summary counts outcomes by state.
- **Rate limit:** `frontend/middleware.ts` passes the shopper's real IP to the backend with a shared secret. Without it, every shopper behind the tryon.global → Railway rewrite would share one bucket. Verified locally with `next dev` against an echo server; still to verify on Vercel.
- **Fix to the earlier count beacon:** a function-local import made every non-count store beacon fail silently. The backend agent caught and fixed it.
- **Test plumbing:** `tests/`, `tests/collection` and `tests/intelligence` are now packages. Results no longer depend on run order.
- **Device split:** the dashboard reads `event_data.device_class`, since raw user agents are no longer stored.

### Verification (latest runs)
| Suite | Result | Run by |
|---|---|---|
| Backend, both orders | 301 pass | backend agent (my last full run before the round-3 fixes: 258/259, the failure was test plumbing, since fixed) |
| Intelligence | 77 pass; recall 0.950, FDR 0.017, null worlds 0/0/0 | intelligence agent |
| Widget browser / pixel | 37 / 10 pass | widget agent (my last run: 32/32 + 10/10, before N1) |
| Migration 013 (full, round 2 included) | passed on production in `BEGIN … ROLLBACK` with lock_timeout 3 s; production untouched afterwards | me, with Revan present |
| Frontend type-check; drape lock | clean; 0 drape lines changed in test-viewer.html | me |

**Note:** the first 013 rollback test (while Revan was away) waited on the Supabase tool's confirmation prompt and timed out. Nothing ran, and events kept flowing throughout (checked hour by hour).

### Secrets
- `DATA_HASH_PEPPER`: Railway (2026-12-05) + local `.env`.
- `TRYON_PROXY_SECRET`: Railway (2026-12-06, `--skip-deploys`) + local `.env`, fingerprint 96a63dced685. **Not yet on Vercel.** There's no Vercel CLI or project link on this machine: add it in the Vercel dashboard (Production + Preview), or `npx vercel login` and I set it.
- `app/config.py` now declares `tryon_proxy_secret`. Without that, the local `.env` key stopped the app loading; production was unaffected.

### Behaviour changes to know about
- `/track` stores nothing without a known shop: `/demo`, and `/embed` without a shop, no longer record events. Say if they should.
- A visit beacon whose visitor id was dropped no longer dedupes per visitor per day.
- Quiz answers on stores still running la-fam-11 last for the visit only until the extension update ships.

### Tomorrow, in order (deploy order approved by Revan 2026-12-05)
1. Rerun every suite myself on the final code. Final review pass of the round-3 diff (backend N1–N8, intelligence I1–I6).
2. Set `TRYON_PROXY_SECRET` on Vercel (Production + Preview).
3. Commit the branch; Vercel preview deploy; prove the client IP survives the rewrite on Vercel (watch the backend's rate-limit key source after step 5, or with a temporary header echo).
4. Apply 013 for real (Revan confirms the prompt), then 014 statement by statement, then `scripts/check_schema.py`. Decide on 015 (pg_cron); the in-process sweeper already runs the purge daily.
5. Push to `feature/analytics` → Railway + Vercel. Check startup has no secret warnings, `/health/compliance` is ok, and beacons land.
6. Deploy the La Fam extension (Node 20, lafam toml) and test on the live store: consent accept and reject, cart attributes, a test order → `order_lines`.
7. La Fam re-approves scopes (read_returns, write_pixels, read_customer_events), then `activate_pixel.py --write`, `sync_product_attributes.py --write`, `backfill_order_lines.py --write`.
8. Open decisions: read_products/read_inventory, read_all_orders, Protected Customer Data level 2; business documents (DPA, sub-processors, records of processing, DPIA, published retention and photo limit).

---

## 2026-12-08 — review round 4 fixed

Still on `feature/data-pipeline`, uncommitted. Nothing deployed, no migration applied.

### Done
- Reran every suite myself on the 12-06 code: backend 301 (both orders), widget 37, pixel 10, tsc clean, drape lock untouched.
- `TRYON_PROXY_SECRET` is now on Vercel (Revan set it).
- Round-4 review (fresh agent) found two consent blockers, both confirmed in code and fixed test-first (`tests/collection/test_review4.py`):
  - **R4-1:** the live la-fam-11 cart writes `_tryon_session_id` on every line, consent or not; the new backend had treated a line property as consent evidence. New widget lines carry `_tryon_c=1` next to the id, only with consent (tryon-cart.js, tryon-size.js, and the fallback handler in tryon-button.liquid). Live: unmarked + consent unknown links only with a consent_log yes.
  - **R4-2:** a withdrawn cart visitor now blocks the line-property path too; withdrawal checks the passed visitor, not only the session's own.
  - **R4-3:** inference follows the same three-state rule. **R4-4:** consent lookup fails closed (raises; the webhook write retries). **R4-6:** orders/paid answers first, writes order_lines in a worker thread with 3 tries. **R4-7:** compliance retries back off over ~22 h (8 attempts), then `gave_up` (excluded from the sweep, reported by `/health/compliance`); a failed row with no retry time is due.
  - Re-review: the pixel link landing mid-write is now applied (the write looks again after its upsert); `--legacy-until` cannot be in the future.
  - Not issues: #8 (FK is `ON DELETE SET NULL`, checked on prod), #10 (tryon_sessions has 2,515 rows; the index build is instant).
- **Decision (Revan, 2026-12-08):** past La Fam orders are linked anyway. `backfill_order_lines.py --legacy-until <time the new extension went live>` links unmarked line properties and consent-unknown inference for orders before that time. Withdrawal, refusal and minors still never link. Without the flag nothing unmarked links.

### Behaviour to know
- Between the backend deploy and the La Fam extension deploy, new La Fam orders arrive unmarked and stay unlinked live; the backfill with `--legacy-until` recovers them. Ship the extension soon after the backend.

### Still open (low)
- B: an order_lines write in flight when the process restarts is lost (only the backfill recovers it). Option: a daily reconcile of the last 3 days of orders per shop.
- F: the 013-missing fallback reads consent as null (harmless now).

### Later the same day
- Committed `aa76c8d` and pushed `feature/data-pipeline`; Vercel previews built for tryonline, tryonline-cx1g and tryon-shopify.
- #5 fixed (`881faf6`): every dismissal except a lapsed "not now" stays hidden and claims no order lines; "not now" is proposed again after 30 days.
- #9 fixed: a data_request export keeps its Shopify customer id until fetched or purged. **013 changed** (the purge now also clears `customer_id`): rerun the BEGIN … ROLLBACK test before applying it.
- Suites after #5/#9: collection 255, intelligence 85.

### Next, in order
Commit → Vercel preview (prove the client IP survives the rewrite) → apply 013 (Revan confirms) → 014 statement by statement → `check_schema.py` → push to feature/analytics → La Fam extension + live test → scope re-approval → activate pixel, sync products → `backfill_order_lines.py --legacy-until <extension go-live> --write`.
