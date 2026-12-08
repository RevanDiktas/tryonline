# Attribution fix and shopper data pipeline — plan, 2026-12-05

Goal: every widget interaction joins to the order line it produced and to whether that line came back, so the brand dashboard and the demand / return models have labels. Collection follows the store's consent banner (Shopify Customer Privacy API): full tracking with analytics consent, anonymous counts without.

## What is broken today (measured on La Fam, 2026-10-06 → 2026-12-05)

| Signal | Count | Linked |
|---|---|---|
| Widget add-to-carts with a session | 133 | 34 reach an order |
| Same item bought within 7 days, no link | ~92 | upper bound, see note |
| `_tryon_visitor_id` on orders | 0 of 2,026 | — |
| `store_visit` / `store_widget_used` beacons | 0 rows | — |
| Returns | 136 | 2 (inherit from purchase) |

Note: the add-to-cart event records the page's variant, not the size added, so variant matching overcounts.

## Root causes (verified on the artifact)

1. **La Fam runs extension `la-fam-11`, built before commit 0e8da29 (2026-10-08).** `tryon-traffic.js` 404s on La Fam's CDN path; the live `tryon-size.js` lacks the `TryonTraffic.used()` call. Visitor beacon and visitor cart attribute have never run there.
2. **The session is only ever a line property.** Order 18723776725322 etc.: the bought line is not the line the widget added (shopper re-added via theme, switched size, or new cart), so `_tryon_*` properties are gone. Linked orders 18714998866250 / 18501729419594 show the properties survive when the widget's line is the one bought, and coexist with the store's `_mr` app. `webhooks.py::_get_session_id_from_order` reads a cart-level `_tryon_session_id`, but nothing writes one.
3. **Join keys disagree.** Widget events store `product_id` = URL handle (`miss-b-t-shirt-black`); orders and refunds store the numeric Shopify id. Events cannot join to orders by product.
4. **No confirmation of the widget's own add-to-cart.** `add_to_cart` is tracked in the iframe before the parent page's `cart/add.js` runs; a rejected add still counts.
5. **Return reason is only the refund note** (empty in the samples). Line-level return reasons live on Shopify Returns (`returns/*` webhooks, `read_returns` scope).

## Fix, in order

### A. Join keys (frontend + extension)
- Blocks pass the numeric `product.id` and the size's resolved `variant.id` into the iframe URL and cart messages; events store numeric `product_id`, keep the handle in `product_handle`.
- `add_to_cart` event carries `variant_id` of the size added.

### B. Cart-level attribution that survives cart edits (extension)
- `TryonTraffic.used(sessionId)`: writes cart attributes `_tryon_visitor_id`, `_tryon_session_id` (latest) and `_tryon_session_ids` (last 10, comma list) via `cart/update.js`. Cart attributes persist through line removal, re-adds and size changes.
- Called on size result, on try-on start and on widget add-to-cart, from `tryon-size.js`, `tryon-button.liquid`, `tryon-cart.js`.
- After the parent's `cart/add.js`: beacon `cart_ok` / `cart_fail` with session id and resolved variant id.
- Size finder and viewer include `session_id` in `TRYON_SIZE_RESULT`.
- All gated on `analyticsProcessingAllowed()` (already in `tryon-traffic.js`).

### C. Webhook attribution per order line (backend)
`order_lines` table, one row per paid line, written by `orders/paid`:
- `attribution`: `line_property` (exact) → `cart_session` (session in cart attrs touched this product) → `visitor` (widget visitor, other product) → `none`.
- Columns: shop, order_id, line_id, product_id, variant_id, size_bought, quantity, price, session_id, visitor_id, user_id, size_recommended, recommendation_basis/score, is_bracketed, country/city, device class, created_at.
- `refunds/create` and `returns/*` update `returned_qty`, `return_reason`, `returned_at`, `days_to_return` on the matching line.
- `store-beacon` accepts optional `sid` so visitors join to sessions.

### D. Deploy and verify
- Backend + frontend on `feature/analytics` (auto-deploys Railway + Vercel).
- La Fam extension via `shopify.app.lafam.toml` on Node 20, test on the live store before and after: cart attributes present in `/cart.js`, beacon rows land, a test order produces an `order_lines` row with `attribution` set.

### E. Backfill
Historical orders re-fetched from the Admin API; lines matched to sessions by numeric product + size + time window, marked `attribution='inferred'` with a confidence, never mixed with exact labels.

## Data pipeline beyond attribution (after A–E)
Tables `visitors`, `sessions` (device class, OS/browser via client hints, viewport, connection, timezone, locale, referrer/UTM, returning), `interaction_points` (element-relative click/touch heatmap, batched), `consent_log`; all with RLS, indexes, retention. Gap list from competitor policies added below once read.

## Gap list vs Faslet and eComID (policies read 2026-12-05)

Sources: faslet.me/privacy-policy (17 Nov 2026), faslet.me/data-processing-terms (18 Aug 2026); ecomid.com/legal/privacy-policy (30 Nov 2026), ecomid.com/legal/merchant/data-protection-terms (12 Nov 2026), trust.ecomid.com/subprocessors. ("Fastlet" does not exist; fastlet.com is parked. Faslet is the Rotterdam size advisor.)

| Data | Faslet | eComID | TryOn today | Action |
|---|---|---|---|---|
| Height, weight, age, gender, fit pref per session | yes (pseudonymised) | yes | **signed-in only (28); 1,266 anonymous quizzes keep answers in localStorage** | **Add**: `session_body_inputs`, pseudonymised, consent-gated. Biggest gap. |
| Body shape | — | yes | quiz shape answers, not stored | in `session_body_inputs` |
| Return status, date, reason per line | flags | yes | refund note only | `order_lines` + `returns/*` webhooks |
| Order line: product, size, colour, price, country | flags | yes | purchase JSON, no size/colour columns | `order_lines` |
| Size recommendations received | yes | yes | events | keep; join by session |
| Cart events, sizes added (Size Alert) | — | yes | widget add only, unconfirmed | `cart_ok`/`cart_fail` beacon + resolved variant |
| Bracketing (multi-size orders) | — | implied | `is_bracketed` per order | per line in `order_lines` |
| Clicks, hovers, dwell, scroll, open/close | click paths | yes (consent) | dwell on try-on only | `interaction_points` + scroll/dwell events |
| Device, browser, OS, IP | yes | yes | UA + IP | parse to device class/OS/browser columns; truncate IP |
| Carrier / connection type | yes | — | no | `navigator.connection.effectiveType` (Chromium) |
| Device language, time-of-day / weekday | yes | — | no | locale + local hour/weekday on session |
| Referrer / landing page | — | path | no | referrer + UTM on session |
| Individual return rate across shops | — | eComID Score | no | per-shopper return rate within a brand first; cross-brand only for account holders, never for return fees |
| Post-hoc order matching by email / customer id | — | yes | no | hash order email ↔ TryOn account email (signed-in shoppers) |
| Style preferences (colours, patterns, materials) | — | yes | no | derive from viewed/bought/returned items; optional question later |
| Family/child profiles | — | yes | no | product feature, not tracking; later |
| Agent chat / search queries | — | yes | MCP calls | log MCP `recommend_size` / `find_products` as events |
| Photo retention limit | 72 h stated | — | unstated | set and publish a limit for selfie/body photos |

## Models
Return-risk per order line and size-curve demand per product × region, gradient boosting first; small neural net once a few thousand exact-attributed lines exist.
