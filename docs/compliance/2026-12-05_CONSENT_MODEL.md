# Consent and compliance model — TryOn widget, 2026-12-05

Decision (Revan, 2026-12-05): align with what the rules and standards require, using the competitors' live behaviour as evidence rather than as the bar. Not legal advice; confirm with counsel before contracting.

## What the competitors actually do (live test, 2026-12-05)
Headless Chromium, nl-NL, Amsterdam timezone, Dutch IP; 3 Faslet stores (Petrol Industries, Rino & Pelle, Undiemeister) and 3 eComID stores (aim'n, Jeanerica, Adoore). Keys only recorded, no personal data, no orders. Raw results: `/Volumes/SanDisk/.cache/compliance-test/` (local), scripts in `/Volumes/SanDisk/.cache/pw/scripts/`.

- **Neither shows its own consent prompt.** That part matches what we do: the store's banner is the consent surface.
- **eComID waits for the store's banner** (read through Shopify's Customer Privacy API). Before consent: only the size query on the final step, with the merchant id; no shopper id, no events, nothing stored. After consent: funnel events (step names, not answer values) and answers saved on the device.
- **Faslet ignores the banner.** A persistent per-device `user_id` and a per-step analytics stream carrying height, weight, age band and body-shape answers were sent before any choice and after an explicit "reject all". Answers were stored in localStorage and re-sent on the next page after reject.
- **Trap observed:** on Undiemeister, Cookiebot was installed but not synced to Shopify; Shopify reported no banner region and `analyticsProcessingAllowed() = true` for an EU visitor.

Conclusion: eComID's model is the defensible one and is what we build. Faslet's is not ("a competitor does it" is no defence; the exposure lands on the merchant as controller, Fashion ID C-40/17).

## Rules this rests on
- ePrivacy Art 5(3) + EDPB Guidelines 2/2023 (v2.0, 7 Oct 2024): localStorage, pixels and scripted reads of device information are "access", personal data or not. https://edpb.europa.eu/system/files/2024-10/edpb_guidelines_202302_technical_scope_art_53_eprivacydirective_v2_en_0.pdf
- WP194 (2012): exempt only what is strictly necessary for the service the user asked for; user-input storage ends with the session; first-party analytics are not exempt. https://ec.europa.eu/justice/article-29/documentation/opinion-recommendation/files/2012/wp194_en.pdf
- Netherlands, Telecommunicatiewet 11.7a + Autoriteit Persoonsgegevens: analytics with "geen of geringe gevolgen" for privacy need no consent; tracking needs consent. https://www.autoriteitpersoonsgegevens.nl/themas/internet-slimme-apparaten/cookies (verify the statute text on wetten.overheid.nl)
- France, CNIL audience-measurement exemption: site-owner-only, anonymous statistics, no cross-site id, ≤13-month tracker, ≤25-month data. https://www.cnil.fr/fr/cookies-solutions-pour-les-outils-de-mesure-daudience. Germany (TDDDG §25) has no analytics exemption.
- GDPR: height/weight/age/shape may be read as health data (Art 4(15), CJEU C-184/20 indirect inference, C-21/23 broad reading). No regulator has ruled on sizing data specifically. Treat as possibly sensitive.
- Shopify: Customer Privacy API; Web Pixels `customer_privacy` gating (omitting it defaults to tracking; all-false marks a pixel "strictly necessary", never do that to dodge consent); Protected Customer Data levels 1–2; compliance webhooks.
- Standards (ISO/IEC 27001:2022, 27701, SOC 2) set no consent rule; they require the basis to be decided, recorded and controlled (records of processing, DPIA, retention, processor contracts, sub-processor list, deletion).

## Our model (implemented on feature/data-pipeline)

| Data | Basis | Before consent | With analytics consent | Retention |
|---|---|---|---|---|
| Quiz answers to compute the size the shopper asked for | Art 6(1)(b)/(f); no health inference | Computed in the browser; not stored server-side | Stored per session in `session_body_inputs` (adults only) | 24 months (anonymous) |
| ID-free counts (pdp_view, widget_shown/opened, size_shown, cart_ok/fail) | 6(1)(f); no identifier, nothing on the device | Sent | Not sent (consented beacons count instead) | 25 months |
| Visitor id (localStorage), session ids for the pixel | Consent | None | Set | Purged on reject |
| Session context, interactions, quiz-answer events | Consent | None | Collected | Interactions 180 days |
| Cart attributes linking session → order; checkout pixel | Consent | None (line property only when the widget itself adds to cart) | Set; pixel runs (Shopify-gated) | Order data term |
| Order/refund/return webhooks, hashed email | Brand's 6(1)(f); we are processor | n/a (server-side) | Joined only to consented sessions | Contract term; redact on request |
| Under 18 | — | Size still shown | Nothing stored; prior rows for the session deleted | — |

Guards: fail closed until the consent API answers (≤3 s); in EEA/UK/CH a blank decision is "not allowed" whatever Shopify's default says; reject purges ids and queues; body data never becomes BMI/health categories or marketing audiences; no pooled cross-brand models until the DPA covers it.

## Still to do (business, not code)
1. DPA template with the brand (Art 28(3)), putting banner configuration and consent collection on the merchant (as eComID's DPA §10.2 does), with onboarding checks: banner synced to Shopify's Customer Privacy API, EEA covered, reject on the first layer.
2. Sub-processor list with locations and transfer mechanisms (Supabase, Railway, Vercel, RunPod: US transfers → DPF/SCCs).
3. Records of processing (Art 30(2)) and a DPIA (body data, photos/3D avatars, behavioural analytics).
4. Storage list for brands' banners: `docs/compliance/STORAGE_LIST.md`.
5. Publish retention periods and the photo retention limit in the privacy notice.
6. Optional later: NL/FR analytics-exemption mode (per-store first-party id before consent under the exemption conditions), gated by market.
