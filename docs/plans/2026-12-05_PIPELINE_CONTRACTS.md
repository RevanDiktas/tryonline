# Data pipeline contracts — 2026-12-05

Shared contract for the parallel build on branch `feature/data-pipeline` (worktree `/Volumes/SanDisk/mvp_pipeline-data`). Schema: `backend/migrations/013_order_lines_and_session_context.sql` (verified in a rolled-back transaction on production; not applied). Plan and gap list: `2026-12-05_ATTRIBUTION_AND_DATA_PIPELINE.md`.

Ground rules for every workstream:
- Consent: nothing beyond anonymous counts is collected unless `Shopify.customerPrivacy.analyticsProcessingAllowed()` is true (or the API is absent, i.e. no banner). The iframe learns consent from the parent page via postMessage `TRYON_CONSENT {analytics:boolean}`; default false inside the iframe until told.
- No raw email, name, phone or address stored anywhere new. Email only as `sha256(DATA_HASH_PEPPER + lower(trim(email)))`; when `DATA_HASH_PEPPER` is unset, store nothing.
- IP: never written to new tables. Country/city derived server-side as today.
- All new tables are service-role only (RLS on, no policies). Backend writes through `supabase_service.client`.
- Do NOT deploy, push, apply migrations, or touch the live Shopify store. Do not edit files owned by another workstream.

## 0. Amendments after review (2026-12-05, binding; override anything below)
1. **Consent fails closed.** The storefront calls `Shopify.loadFeatures([{name:'consent-tracking-api', version:'0.1'}], cb)` and waits for the callback (max 3 s). Until it resolves, or if it errors, collect nothing new and do not create/write the localStorage visitor id. Allowed = `analyticsProcessingAllowed()` true. "API absent" only means allowed when `Shopify.loadFeatures` itself does not exist (non-Shopify host, e.g. our /demo). Re-check on `visitorConsentCollected`. Every localStorage write of the visitor id is behind this gate.
2. **Email hash:** hex `sha256(DATA_HASH_PEPPER || lower(trim(email)))`, one helper `backend/app/services/collection/hashing.py`, used everywhere.
3. **Under 18: store nothing.** body-inputs with age < 18 or band "<18" → 204, no row (DB CHECK also rejects it). No interaction or body data is linked to that session afterwards.
4. **One cart-outcome fact:** `store-beacon` `cart_ok` / `cart_fail` is the single source. `cart_add_confirmed` / `cart_add_failed` are dropped from the track enum.
5. **Beacon field names:** text/plain beacons use short keys (`sid`, `vid`, `shop`) to stay small; JSON APIs use `session_id`, `visitor_id`. Backend maps both.
6. **order_lines** also stores `customer_id`, `source_name`, `discount_amount`, `unit_price_eur`, `checkout_token`. Attribution and return rates count `source_name = 'web'` only; pos/draft orders are stored with attribution `none` and excluded from rates.
7. **Web Pixel (new):** extension `shopify_app/extensions/tryon-pixel/` (owner: widget-collection) subscribes to `checkout_completed`, reads `tryon_vid` and the recent session list (`tryon_sids`, written by tryon-traffic.js next to the cart attributes) via `browser.localStorage`, and POSTs `{shop, vid, sids, checkout_token, order_id}` to `POST /api/events/checkout-pixel` (owner: backend-collection; text/plain, always 204, known shops only) → `checkout_links`. The orders/paid handler looks up `checkout_links` by checkout_token/order_id; the pixel endpoint also re-attributes existing `order_lines` for that order if it arrives second. Ladder: line_property → cart_session (cart attrs OR pixel session_ids match the product) → visitor (cart attr OR pixel vid) → none.
8. **Compliance:** customers/redact deletes order_lines by (shop, customer_id) and by email hash, then cascades by their session_ids/visitor_ids to session_body_inputs, interaction_points, consent_log, checkout_links, shopper_brand_stats. shop/redact deletes every new-table row for the shop, including brand_signals/actions/outcomes/model_runs. customers/data_request returns those rows as JSON to the shop's contact path (log + store an export record; no email sending).
9. **No pooled cross-brand models** (`model_runs.shop_domain` must be set) until the DPA covers it.
10. **Intelligence honesty:** every action carries `payload.impact_low_eur` / `payload.impact_high_eur` (interval), a minimum evidence_n per signal (from the power analysis), and impact is labelled "estimated". `realised_eur` comes only from a difference-in-differences against comparable untouched products (control), never plain pre/post. `autonomy_level` above `suggest` requires ≥5 accepted actions of that type with positive DiD outcomes.
11. **Retention:** `purge_expired_pipeline_data()` (in 013) runs daily via `run_intelligence.py --purge` (or pg_cron, 015 opt-in). Analytics_events indexes moved to 014 (`CONCURRENTLY`).
12. **Shopify scopes needed** (user decision, merchants must re-approve): read_returns, read_products, read_inventory; read_all_orders for >60-day backfill; Protected Customer Data level 2 for the email hash. Build so each feature degrades cleanly without its scope.

13. **Compliance study (2026-12-05, docs/compliance/2026-12-05_CONSENT_MODEL.md).** (a) In EEA/UK/CH regions (`customerPrivacy.getRegion()`), a blank `currentVisitorConsent().analytics` counts as NOT allowed even when `analyticsProcessingAllowed()` is true: a banner not synced to Shopify reports "allowed". (b) Without consent, only ID-free counts: store-beacon `{t:"n", shop, k, product_id}`, k ∈ pdp_view | widget_shown | widget_opened | size_shown | cart_ok | cart_fail → event `store_count_<k>`; any vid/sid makes the server drop it; no IP, no raw UA, only device_class. (c) A reject removes tryon_vid, tryon_sids and queued data. (d) Body data is never turned into BMI or health categories, never used for marketing; segments are described in size/fit terms. (e) Checkout pixel: scopes write_pixels + read_customer_events; activated by webPixelCreate at install and `scripts/activate_pixel.py` for existing installs.

## 1. Collection API (owner: backend-collection; caller: widget-collection)

### POST /api/events/tryon-session (extended, JSON)
Existing body plus optional:
```
visitor_id: str (^[A-Za-z0-9_-]{8,64}$), product_handle: str, shopify_product_id: str (digits),
source: "size_finder"|"tryon"|"ar",
context: { device_class?, os?, browser?, viewport? "390x844", connection_type?, locale?, timezone?,
           local_hour? 0-23, local_weekday? 0-6, referrer_host?, utm? {source,medium,campaign,content,term},
           is_returning?: bool, consent_analytics?: bool }
```
Server fills device_class/os/browser from User-Agent (+ Sec-CH-UA-* headers) when absent. `product_id` stays as sent for backward compatibility; when it is non-numeric and `product_handle` is absent, it is copied to `product_handle`.

### POST /api/events/track (extended)
Optional `visitor_id`, `product_handle`. If `product_id` is non-numeric it is moved to `product_handle` and `product_id` is set from `shopify_product_id` in metadata when present. Event types added to the enum: `size_chart_viewed, viewer_rotated, viewer_zoomed, scroll_depth, page_dwell, cart_add_confirmed, cart_add_failed, mcp_recommend_size, mcp_find_products, quiz_answer`.

### POST /api/events/body-inputs (JSON, 30/min)
```
{ session_id: uuid, shop_domain: str, visitor_id?: str, user_id?: uuid,
  gender?: "female"|"male"|"other", height_cm?: 120-230, weight_kg?: 30-250,
  age_band?: "<18"|"18-24"|"25-34"|"35-44"|"45-54"|"55-64"|"65+",
  shape?: {chest?:-1|0|1, belly?:-1|0|1, hips?:-1|0|1}, fit_preference?: "tight"|"regular"|"loose" (or the quiz's own values),
  estimate?: {chest_cm?, waist_cm?, hips_cm?}, source: "quiz"|"passport"|"measure", consent_analytics: true }
```
Rejected (204, nothing stored) if `consent_analytics` is not true. Upsert on session_id. `<18` stored as band only.

### POST /api/events/interactions (text/plain beacon, always 204, 60/min)
```
{ shop, sid?, vid?, product_id?, surface: "pdp"|"size_finder"|"viewer"|"ar",
  points: [{ k: kind, el?: element, x?: 0..1, y?: 0..1, v?: number, t?: ms }] }  // ≤200 points, ≤32 KB
```
kinds: click, tap, hover, scroll, dwell, rotate, zoom, open, close, size_chart_view. Unknown shop → dropped.

### POST /api/events/consent (text/plain beacon, always 204)
`{ shop, vid, analytics, marketing?, preferences?, sale_of_data?, region? }` → consent_log row only when different from that visitor's last row.

### POST /api/events/store-beacon (extended)
Types: `visit, used, cart_ok, cart_fail`. Optional `sid` (uuid), `variant_id` (digits), `size`. cart_ok/cart_fail are not deduped per day.

### Cart contract (storefront)
Cart attributes (survive line edits): `_tryon_visitor_id`, `_tryon_session_id` (latest), `_tryon_session_ids` (comma list, newest last, ≤10). Line properties unchanged: `_tryon_session_id`, `_tryon_size`, `_tryon_source`. Amended 2026-12-08 (review 4): with analytics consent the widget writes `_tryon_c=1` next to `_tryon_session_id`. Older extensions (la-fam-11) wrote the session id on every line without asking, so for a consent-unknown session the server links through the line property only when the line is marked (or a consent_log yes exists); the backfill links unmarked history before `--legacy-until` (Revan, 2026-12-08). A withdrawn cart visitor blocks every path, line property included.

## 2. Orders and returns (owner: backend-collection)
- `orders/paid` keeps writing the `purchase` event and also upserts `order_lines` (one per line, on `(shop_domain, order_id, line_id)`). Attribution order: line_property (1.0) → cart_session (0.8, a session in `_tryon_session_ids` whose `shopify_product_id` or `product_handle` matches the line) → visitor (0.4) → none. Size from variant options (option named size/maat/taille/größe, else the option matching a size token). Colour from the colour option. `size_recommended`, basis, score copied from the session's last `size_recommended`/`size_finder_estimate_shown` event.
- `refunds/create` updates matching lines: `returned_qty`, `refunded_amount`, `returned_at`, `days_to_return`, `return_reason_note`.
- New `POST /api/webhooks/shopify/returns` for `returns/request|approve|close|decline`: line-level `return_reason`, `return_status`, `return_id`.
- `customers/redact` and `shop/redact`: delete/anonymise new-table rows for that customer (by email hash and Shopify customer id → order ids) / shop.
- Scripts: `backend/scripts/sync_product_attributes.py` (Admin API → product_attributes, keyword rules for category/colour_family/pattern/material/fit) and `backend/scripts/backfill_order_lines.py` (Admin API, `--dry-run` default, attribution `inferred` with confidence from product+size+time window).

## 3. Intelligence (owner: intelligence)
Package `backend/app/services/intelligence/`. A data-access layer returns plain lists/dicts (or numpy arrays) from Supabase OR from the synthetic generator, so every test runs offline.

Routes `backend/app/api/routes/intelligence.py`, mounted at `/api/intelligence`, every route `Depends(get_brand_shop)`:
```
GET  /actions?status=proposed|accepted|dismissed|executed|all
  → { actions: [{ id, action_type, title, rationale, payload, impact_eur, impact_basis, confidence,
                  priority, autonomy_level, status, created_at, decided_at,
                  signal: { kind, subject_type, subject_id, metrics, evidence_n, confidence } }],
      summary: { open, impact_eur_open, accepted_30d, dismissed_30d, accept_rate, realised_eur_30d } }
POST /actions/{id}/decision  { decision: "accept"|"dismiss"|"execute", reason?: str } → the action
GET  /signals?kind=          → { signals: [...] }
GET  /size-curve?product_id= → { product_id, title, n, basis, sizes: [{ size, demand_share, sold_share,
                                  stock, recommended_buy_share, return_rate, size_return_rate }] }
GET  /segments               → { segments: [{ id, label, share, n, body: {height_cm, weight_kg, age_band, gender},
                                  size_mix: {s:..}, return_rate, top_styles: {...} }] }
GET  /models                 → { runs: [ model_runs rows, newest first ] }
POST /run                    → { run_id, signals, actions } (brand-scoped, 2/hour)
```
CLI: `backend/scripts/run_intelligence.py --shop <domain> [--dry-run] [--synthetic <scenario>]`.

Appended by intelligence (2026-12-05, after amendment 0.10 and the section 4 design rule):
```
GET  /readiness              → { signals: [{ kind, label, have_n, need_n, unit, ready: bool, unlock_text }] }
       need_n = minimum evidence from the power analysis (backend/tests/intelligence/LOOP_LOG.md);
       unit = "orders" | "orders_with_size" | "size_finder_sessions" | "sessions";
       unlock_text e.g. "~120 more orders with the size finder until we can tell which sizes run small"
POST /actions/{id}/decision  also accepts { reason_code?: "wrong_data"|"already_done"|"not_priority"|"other" };
       stored in brand_actions.dismiss_reason as "<reason_code>: <reason>". Fed back into the engine:
       already_done → that dedupe_key is never proposed again; not_priority → not re-proposed for 30 days;
       wrong_data → that signal kind's confidence for this brand is multiplied by
       (1 + accepted) / (1 + accepted + 2 × wrong_data) over the kind's history.
Every action payload carries: impact_low_eur, impact_high_eur (80% interval), impact_label "estimated",
       impact_human, what_happens, evidence_label "strong"|"good"|"early", evidence_text.
       title is verb-first, ≤ 70 chars. realised_eur is difference-in-differences against untouched
       comparable products only.
```
(The readiness `unit` enum in the block above is superseded by 3b.4.)

### 3b. Settled shapes (intelligence, 2026-12-05; these are what the code returns)

All routes under `/api/intelligence`, all `Depends(get_brand_shop)` (`?shop=` when a user owns several stores).
Until migration 013 is applied, reads return the empty shape plus `note`; writes return 503.

1. **Decision** `POST /actions/{id}/decision`
   `{ decision: "accept"|"dismiss"|"execute"|"snooze", reason?: str ≤500, reason_code?: "wrong_data"|"already_done"|"not_priority"|"other", snooze_days?: 1..90 (default 7) }`
   → the action (shape below). `snooze` sets `status: "snoozed"` and `payload.snoozed_until` (ISO); it is not a
   decision (`decided_at` unchanged) and teaches the engine nothing; the action comes back after the date.
   `dismiss` stores `dismiss_reason = "<reason_code>: <reason>"` (reason_code defaults to `other`).
   `execute` on a non-executable action → 409; unknown id → 404. 422 on a bad body.
2. **Executable now**: `fix_size_chart` when a `brand_size_charts` row covers the product's category
   (execute rewrites that row: each size moves half a size, `payload.changes`); `add_fit_note` only when the shop
   granted `write_products` (none has: the app scope is `read_orders`, so it is never executable today).
   Everything else: accept = "mark as done". Every action carries `executable: bool`.
3. **Action object** (GET /actions, decision response):
   `{ id, action_type, title, rationale, payload, impact_eur, impact_basis, confidence, priority, autonomy_level,
      status, created_at, decided_at, executable, outcomes: [{ metric, baseline, observed, delta, realised_eur, n, measured_at }],
      signal: { kind, subject_type, subject_id, metrics, evidence_n, confidence } }`
   `status` ∈ proposed | accepted | dismissed | executed | snoozed | expired. `GET /actions?status=` accepts all of
   those plus `all`; sorted by priority desc. `outcomes` are difference-in-differences only, newest first.
4. **Readiness** `GET /readiness` → `{ signals: [{ kind, label, have_n, need_n, unit, ready, unlock_text }] }`,
   `unit` ∈ `orders_via_size_finder | orders_with_return_outcome | size_checks | shoppers | visits`.
   Every action also carries `payload.evidence_n` and `payload.evidence_unit` (same enum).
5. **Payload keys per action_type** (plus the common keys below):
   - `adjust_size_curve` `{ product_id | region, curve: {size: share}, current: {size: share}, per_product_curves? }`
   - `add_fit_note` `{ product_id, size, note, direction: "small"|"large" }`
   - `fix_size_chart` `{ product_id, chart_id|null, size, field, from_cm, to_cm, changes: [{size, field, from_cm, to_cm}]|null, shift_sizes, direction }`
   - `restock_size` `{ product_id, variant_id|null, size, units }`
   - `target_segment` `{ segment_id, label?, rule?, region? }` (labels are fit words only, never body or health terms)
   - `bracketing_nudge` `{ product_ids: [..]|null, segment }`
   - `review_product` `{ product_id|null, size?, top_reason? }` (style shifts: `product_id` null, `attribute, value, direction, product_ids`)
   - `fix_funnel` `{ device_class | source, step: "add_to_cart"|"cart_accepted"|"checkout" }`
   Common on every action: `impact_low_eur, impact_high_eur, impact_label: "estimated", impact_human`
   ("≈ 18 fewer returns a month" / "≈ 5 extra orders a month" / "≈ 93 units a month in the right size"),
   `what_happens, evidence_label: "strong"|"good"|"early", evidence_text ("based on 212 orders old enough to know if
   they came back"), evidence_n, evidence_unit, calc` (the exact inputs of impact_eur), `returns_avoided_30d` on
   return-reducing actions. `evidence_label`: strong = evidence_n ≥ 2 × need_n (power analysis) and the money
   interval within ±50%; good = ≥ need_n and within a factor ~3; else early. Never a fixed confidence cut-off.
   An action is only proposed when its money is computable (> €0); otherwise the finding stays a signal.
6. **Products** `GET /products` → `{ products: [{ product_id, title, n_size_checks, n_orders }] }` (products with any
   size check or web order, busiest first). `GET /size-curve?product_id=` — `product_id` is **required** (422 without,
   404 when unknown).
7. **Size-curve fields** confirmed: `stock` = units in stock now (null when unknown; the UI makes the share),
   `return_rate` = all returns of that size, `size_return_rate` = SIZE_TOO_SMALL / SIZE_TOO_LARGE returns only,
   `demand_share` from size checks (`basis: "body_inputs"`) or kept sales with size returns moved to the needed size
   (`basis: "corrected_sales"`), `recommended_buy_share` sums to 1.
8. **Summary** `{ open, impact_eur_open, accepted_30d, acted_on_30d (accepted + executed, decided in 30 d),
   dismissed_30d, total_30d (actions decided in the last 30 d; snoozes are not decisions), accept_rate (acted / (acted + dismissed)),
   realised_eur_30d (sum of DiD realised_eur measured in 30 d) }`. `accepted_30d` = `acted_on_30d` (kept for §3).
   `POST /run` → `{ run_id, n_signals, n_actions }` (2 per hour per store, 429 beyond).
9. **Segments** `GET /segments` → `{ segments: [{ id, label, share, n, body: {height_cm, weight_kg, age_band, gender},
   size_mix, return_rate, return_lines, top_styles: {colour_family: {...}} }], stable, k, measured_at }`.
   Labels are fit words ("Women 162-172 cm, wear S-M, mostly 25-34"); no BMI or health terms anywhere.
10. **Models** `GET /models` → `{ runs: [model_runs rows, newest first] }`; `shop_domain` always set (no pooling).

**3b addendum (review fixes + dashboard items, 2026-12-05; overrides 3b where they differ)**
- **Summary**: `impact_eur_open` = sum of open actions' `payload.impact_low_eur` (the headline; overlaps already
  removed); `impact_eur_open_mid` = sum of midpoints; `realised_eur_30d` = sum of `realised_eur_low` over outcomes
  with `verdict = "positive"` measured in 30 d, one per (action, metric); new `snoozed` = actions currently snoozed.
- **Outcomes** (`action.outcomes[]`): `{ metric, baseline, observed, delta, realised_eur, realised_eur_low, verdict:
  "positive"|"negative"|"inconclusive", n, measured_at }`, one row per (action_id, metric), replaced each run.
  Before-window = the 30 d before the DETECTION window; control outside the treated scope (chart fix = category).
- **Action object** adds `dismiss_reason` ("<reason_code>: <reason>"), `reason_code`, `snoozed_at`, `snoozed_until`
  (column `brand_actions.snoozed_until`; `snoozed_at` lives in the payload).
- **Payload** adds `steps: [..]` (numbered steps; `what_happens` is the one-line summary), `calc_text` (the formula,
  for "How we calculate this"; `impact_basis` is now one plain sentence), `priced: bool` (false → `impact_eur` 0,
  `impact_label: "not priced yet"`, `impact_human: "not priced yet"`), `detected_window_start/end`,
  `calc.share_unclaimed` (part of the order lines no higher-priority action already claims). `target_segment`
  adds `short_label`. Titles are written to fit 70 chars, never cut.
- **Segments**: each entry has `kind: "cluster"|"return_group"|"region"`; every `target_segment` action's
  `payload.segment_id` is an `id` on `/segments`.
- **Run**: `POST /run` → `{ run_id, status: "started", n_signals: null, n_actions: null }` at once (runs in the
  background; 2 per hour per store counted in the database); `GET /run/{run_id}` → `{ run_id, status:
  "running"|"done"|"failed", n_signals, n_actions, error }`.
- `GET /readiness` is computed from cheap counts and cached 10 min (same numbers the signals report).
- Minors: any session / line / body input with age band `<18` or legacy `15-24` is dropped from everything.
- Round 3 (2026-12-06): summary adds `measuring, positive, negative, inconclusive, not_measurable` (counts of
  acted-on actions by latest outcome). Outcome `metric` may be `"not_measurable"` (target_segment, style shifts,
  size curves, group-level bracketing). A broader action that a specific one explains is not proposed; the specific
  action lists it in `payload.also_explains: [dedupe_key]`. Schema needs for the deploy check:
  `app/services/intelligence/schema.py` → `REQUIRED_COLUMNS`, `OPTIONAL_COLUMNS`, `REQUIRED_UNIQUE`.

## 4. Dashboard (owner: dashboard)
`frontend/app/brand/intelligence/page.tsx` + methods in `frontend/lib/api.ts` (append-only section) + a nav entry + a compact top-3 actions module inserted near the top of `frontend/app/brand/page.tsx`. Consumes section 3 exactly.

Design rule (Revan, 2026-12-05): the dashboard is a call-to-action surface, not a report. Default view = "what to do this week": top actions as verb-first sentences, one number of why, € worth (≈, expected) vs € saved (measured only), Do it / Not now / Doesn't apply (structured reason, fed back to the engine). Charts only as evidence inside an action; exploration is a secondary tab; plain words, no statistical jargon; low-data states tell the brand what to do to unlock the next recommendation.

For the intelligence workstream this means each action must carry: a verb-first `title` (≤70 chars), a one-number `rationale`, a human `impact` unit in `payload.impact_human` (e.g. "≈ 18 fewer returns a month"), `payload.what_happens` (what "Do it" changes, or steps if we can't execute), `payload.evidence_label` ("strong" | "good" | "early"), and `payload.evidence_text` ("based on 212 orders"). `POST /actions/{id}/decision` accepts `reason_code`: wrong_data | already_done | not_priority | other.

## 5. Widget (owner: widget-collection)
Files: `shopify_app/extensions/tryon-widget/assets/{tryon-traffic.js,tryon-size.js,tryon-cart.js}`, `blocks/{tryon-button.liquid,find-my-size.liquid,tryon-ar-button.liquid}`, `frontend/public/{size-finder.html,test-viewer.html,ar-tryon.html}`. Calls sections 1 contracts only.
