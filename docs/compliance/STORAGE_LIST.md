# TryOn: what we store on the shopper's device

For brands configuring their cookie banner (Shopify Customer Privacy, Cookiebot, OneTrust, ...).
Written 2026-12-05 from the code on branch `feature/data-pipeline`
(`shopify_app/extensions/tryon-widget/`, `shopify_app/extensions/tryon-pixel/`, and in `frontend/public/`
the files `size-finder.html`, `test-viewer.html`, `ar-tryon.html` and `tryon-collect.js`).
Update it whenever a key is added.

**Categories.** *Strictly necessary* covers storage that only makes a feature the shopper asked for
work within this visit, and their sign-in. *Preferences* covers keeping the shopper's own size
answers past this visit; it is written to localStorage only when Shopify's
`preferencesProcessingAllowed()` is true (with the same fail-closed loading and EEA blank-decision
rule, applied to `currentVisitorConsent().preferences`). Without that consent the same answers live
in sessionStorage for this visit only, and on a preferences refusal the lasting copies are moved
there. *Analytics* covers everything that identifies a visitor for measurement. Analytics
storage is written only after Shopify's Customer Privacy API reports analytics consent
(`analyticsProcessingAllowed()`). That consent check fails closed:

- We wait for the API, at most 3 seconds.
- An error counts as a refusal.
- In the EEA, the UK and Switzerland, a visitor with no recorded decision counts as a refusal.

On a refusal, every analytics key below is deleted.

**No cookies are set by our script on the store's domain.** The widget's iframes run on
`tryon.global`. Browsers partition that iframe storage per store (third-party storage
partitioning), so it cannot be read on another store or on tryon.global itself.

## On the store's domain (written by the theme app extension)

| Key | Storage | Set by | Purpose | Category | Lifetime | Before consent? |
|---|---|---|---|---|---|---|
| `tryon_vid` | localStorage | tryon-traffic.js | Random visitor id (`v_` + 32 hex). It links widget sessions to orders and is read by the checkout pixel. | Analytics | Until deleted; removed on refusal | **No** |
| `tryon_vid_first` | localStorage | tryon-traffic.js | When that id was made. Used for the "returning visitor" flag. | Analytics | As `tryon_vid` | **No** |
| `tryon_sids` | localStorage | tryon-traffic.js | The last 10 widget session ids, read by the checkout pixel for Buy it now and Shop Pay orders (which skip the cart). | Analytics | Until deleted; removed on refusal | **No** |
| `tryon_sent_visit`, `tryon_sent_used` | localStorage | tryon-traffic.js | Date of today's visit / used beacon, so each is sent once a day. | Analytics | Overwritten daily; removed on refusal | **No** |
| `tryon_consent_sent` | localStorage | tryon-traffic.js | The last consent answer we logged, so an unchanged answer is not logged again. | Analytics (consent record) | Until deleted; removed on refusal | **No** |
| `tryon_touch` | sessionStorage | tryon-traffic.js | The first outside referrer host and UTM tags of this browsing session. | Analytics | Tab session; removed on refusal | **No** |
| `tryon_size_profile` | localStorage with preferences consent, else sessionStorage | tryon-size.js, tryon-button.liquid (via tryon-traffic.js) | The shopper's own size-quiz answers (gender, height, weight, age band, shape, fit), so the size appears again on the next product. A copy is kept here because Safari can drop the iframe's storage. Never sent for analytics. | Preferences | localStorage: until deleted, removed on a preferences refusal. sessionStorage: this visit. | **No** (sessionStorage only, after the quiz) |
| `tryon_size_known` | localStorage with preferences consent, else sessionStorage | tryon-size.js | Flag ("1"): this shopper has a size, so load the size card quietly and show their size by the size picker. | Preferences | As above | **No** (sessionStorage only) |
| `tryon_3d_handles:<shop>` | sessionStorage | tryon-button.liquid | Cache of which products have a 3D garment, so the right button shows. It holds product handles and no personal data. | Strictly necessary | 10 minutes / tab session | Yes |
| Cart attributes `_tryon_visitor_id`, `_tryon_session_id`, `_tryon_session_ids` | Shopify cart (server side, not device storage) | tryon-traffic.js via `/cart/update.js` | Link the order to the widget sessions. Hidden at checkout because of the leading underscore. | Analytics | Life of the cart / order | **No** |
| Line property `_tryon_session_id` | Shopify cart line | tryon-cart.js, tryon-size.js, tryon-button.liquid | The widget session on the line the widget added. | Analytics | Life of the line / order | **No** (only with analytics consent) |
| Line properties `_tryon_size`, `_tryon_source` | Shopify cart line | tryon-cart.js, tryon-size.js, tryon-button.liquid | The size the widget recommended and which widget added it. No identifier. | Strictly necessary (ID-free) | Life of the line / order | Yes |
| Line property `_tryon_c` (`1`) | Shopify cart line | tryon-cart.js, tryon-size.js | Written only next to `_tryon_session_id`, only with analytics consent: records that the id was written with consent. No identifier of its own. | Analytics (written only with consent) | Life of the line / order | Yes |

**Checkout pixel** (`tryon-pixel`, a Shopify Web Pixel). It stores nothing. It reads `tryon_vid` and
`tryon_sids` on `checkout_completed`. Shopify runs it only with analytics consent
(`customer_privacy.analytics = true` in its extension toml).

**Without consent** the store page sends only aggregate counts: `{t:"n", shop, k, product_id}` with
`k` one of `pdp_view`, `widget_shown`, `widget_opened`, `size_shown`, `cart_ok`, `cart_fail`.
A count carries no identifier, writes no storage and has no dedupe.

## On tryon.global (inside the widget's iframes; partitioned per store when embedded)

| Key | Storage | Set by | Purpose | Category | Lifetime | Before consent? |
|---|---|---|---|---|---|---|
| `tryon_size_profile_v1` | localStorage with the store's preferences consent (`TRYON_CONSENT.preferences`), always sessionStorage | size-finder.html | The shopper's quiz answers, so they are not asked again. | Preferences | localStorage: until deleted, removed on a preferences refusal. sessionStorage: this visit. | **No** (sessionStorage only) |
| `tryon_size_fit` | as above | size-finder.html | The fit the shopper prefers (tighter / regular / looser). | Preferences | As above | **No** (sessionStorage only) |
| `tryon_size_profile_dirty` | as above | size-finder.html | Flag: these answers are newer than the copy on the shopper's account. | Preferences | As above | **No** (sessionStorage only) |
| `tryon_size_details` | local + session | size-finder.html | Height, weight and units typed during account onboarding, tied to that account. | Strictly necessary | Until the account changes | Yes, after they type them |
| `tryon_size_session` | local + session | size-finder.html | The shopper's TryOn sign-in (Supabase access / refresh token, user id, email). | Strictly necessary (sign-in) | Until sign-out or expiry | Yes, after sign-in |
| `tryon_widget_token` | local + session | size-finder.html, test-viewer.html | Sign-in token for the widget's API calls. | Strictly necessary (sign-in) | Until sign-out | Yes, after sign-in |
| `tryon_user_id`, `tryon_user_name` | local + session | size-finder.html, test-viewer.html | Signed-in shopper's id and first name, so they are recognised on the next product. | Strictly necessary (sign-in) | Until sign-out | Yes, after sign-in |
| `tryon_size_job` | local + session | size-finder.html | An avatar / measurement build in progress, so it is picked up after closing. | Strictly necessary | Until the build ends (max 25 min watch) | Yes, after a photo upload |
| `tryon_link_token` | local + session | size-finder.html, test-viewer.html | One-time token linking a sign-up in a popup back to this widget. | Strictly necessary (sign-in) | 1 hour | Yes, on sign-up |
| `tryon_switch_account` | localStorage | test-viewer.html | Flag: the shopper pressed "Sign out", so don't re-use this browser's session. | Strictly necessary | Until next sign-in | Yes, on sign-out |
| Supabase auth cookies (`sb-<project>-auth-token*`) | cookie, tryon.global | tryon.global sign-in pages (`/auth/*`), read by `/auth/me` | Sign-in on tryon.global itself. | Strictly necessary (sign-in) | Session / Supabase refresh lifetime | Yes, after sign-in on tryon.global |

The widget's analytics in these iframes (`tryon-collect.js`) store nothing on the device. These are
the visitor id from the store page, visit context, interaction points, quiz answers as events and
body inputs. They are held in memory and sent only after the store page reports analytics consent
(`TRYON_CONSENT`), and nothing is sent at all for a shopper who says they are under 18.

## Notes
- Decided 2026-12-05 (consent model, WP194): `_tryon_session_id` on the line only with analytics consent; `_tryon_size` / `_tryon_source` stay (ID-free). The size answers are preferences storage.
- Stores still running an older version of the extension never send `TRYON_CONSENT`, so the widget's iframe keeps the quiz answers for the visit only there; already stored lasting copies are left alone until a consent answer arrives.
