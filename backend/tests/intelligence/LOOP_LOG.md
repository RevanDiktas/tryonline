# Intelligence stress-test loop log

Harness: `tests/intelligence/evaluate.py` (recall / precision per signal on planted truth),
`power_analysis.py` (volume sweep), `backtest.py` (models), a null p-value calibration check
(per test family, fraction of p < .05 / .01 / .001 on null worlds). Every iteration: run → list
every miss and false positive → why (which assumption broke) / what (which pattern) / where
(scenario, seed, subject) → fix the METHOD → rerun everything. No threshold was moved to pass a
test; the one business bar per signal (materiality) was fixed up front in `config.Settings`.

Scoring: an emitted finding is TP (matches planted truth), *allowed* (a true knock-on of the
planted pattern, decided from generator parameters before scoring), or FP (anything else,
including forbidden subjects such as Simpson's product A). Recall counts planted patterns found.

---

## Iteration 1 — 5 seeds — recall 0.908, FDR 0.595

| What | Where | Why | Fix |
|---|---|---|---|
| 156 size_curve FPs | every scenario, product × region | (a) generator planned stock without the recommendation noise and with Dirichlet(400) error, so the "null" stock was genuinely 5–10% off; (b) product × region curves had n ≈ 150, where the TV of a noisy curve is biased upward by ~0.05 | generator plans stock on measured demand, error Dirichlet(3000); regions tested **pooled over products** (region vs rest, stratified by product); product curves brand-wide only |
| 19 fit_drift, 16 return_hotspot FPs at p ≈ 7e-4 | all scenarios | one flat BH over ~1,000 tests: dozens of near-zero size-curve p-values relaxed the cut-off for every other signal | FDR per run kept, but no kind may ride on another (see iteration 2) |
| fit_drift noise | XL/XXL "too large" | bracketed orders send the extra size back by design — not fit evidence | bracketed lines excluded from fit tests |
| 12 segment FPs, 5 misses | "shoppers up to 85 kg" everywhere | baseline was product × region; size-edge effects leaked in. Truth matcher measured recall against all sessions instead of those who ordered | segment baseline = same product × size × region; matcher uses the signal's universe |

## Iteration 2 — 5 seeds — recall 0.911, FDR 0.255

| What | Where | Why | Fix |
|---|---|---|---|
| segment FPs "shoppers up to 87 kg" | chart_offset, region_curve, sold_out | **within** the last size heavier shoppers can never be "too small", so body predicts size returns inside a size. General truth: bodies at the edge of their size bracket return more for size, for every group | segment signal uses **non-size returns only**; size returns belong to fit signals / size engine |
| null size_curve at TV 0.105, n = 65–360 | null_small | TV of a noisy curve is biased upward ~0.5·Σ√(2/π)√(p(1−p)/n) | TV debiased for sampling noise (quadrature) |
| hotspots at n ≈ 750, effect +6.5 pts | null_large | rho leave-one-out dropped the largest other contribution ("trim") → under-estimated real product spread | trimming removed |
| 2 lost_demand misses, q = 0.17 at p = 0.006 | sold_out | global BH over ~1,000 tests drowned a 1-test family; per-kind BH on top made it worse; and a 100-session prior (rho = 0 → max shrinkage) pulled a 60% abandon below materiality | **two-stage hierarchical FDR** (Benjamini–Bogomolov: families by Simes + BH, then BH inside at q·R/m); single comparisons get the weak prior (rho = 0 means *unknown* there, not *homogeneous*) |

## Iteration 3 — 10 seeds — recall 1.000, FDR 0.118

| What | Where | Why | Fix |
|---|---|---|---|
| product hotspots +7–9 pts, n 450–1,200 | sold_out, region_curve, bracketing, simpson | the generator draws product non-size return propensity with logit sd 0.3; these products' TRUE rate is 2.3× the median — real outliers nobody planted on purpose | generator records products whose true excess clears the engine's own materiality bar as *allowed* (fixed from parameters, before scoring) |
| funnel source / device, bracketing device / region FPs at p ~ 1e-4 | null_small, small_n | **calibration check**: small families (2–4 subjects) rejected 10–30× too often at p < .001 — the test treated the rest-of-family baseline as known, but with 3 devices the rest is as noisy as the subject | Var(x − e) = Var(x) + Var(e): baseline sampling variance folded into an effective rho, exact beta-binomial kept. After: every family within ~1–2× nominal except size_curve (real differences) |

Null calibration after the fix (null + null_small, 20 seeds; nominal .05 / .01 / .001):
bracketing:device .050/.000/.000, funnel:source .042/.033/.000, return_hotspot:product .061/.007/.000,
fit_drift:variant .033/.005/.0004, return_hotspot:variant .039/.007/.0007, chart .049/.012/.000.

## Iteration 4 — 20 seeds — recall 0.978, FDR 0.059

All null runs: 0 FP (null), 6 FP in 3/20 (null_small), 1 FP (null_large). Simpson: product A never
flagged, region FR always found. small_n: silent. Remaining:
- **lost_demand recall 0.80** (4 misses, p 0.008–0.035, n 79–172 sold-out sessions). Not a method
  error: conversion halves (0.18 → 0.09); detecting that at α ≈ 0.01 with 80% power needs ≈ 170
  sold-out sessions (two-proportion power formula) — matches the volume sweep below.
- style_shift: 3 FPs from ONE null_small run (seed 15): two products with identical attributes
  both drew high in the second half (joint z ≈ 4.3). Checked: no time dependence in the null.
- regional size curve NL in null_small: the rest-of-brand reference is itself small → G statistic
  deflated by the design effect 1 + n/n_rest and TV debiased with the reference's noise too.

## Iteration 5 — 20 seeds — recall 0.967, FDR 0.039 (after the GDPR rewrite)

Compliance: no BMI or health index anywhere; segments are found and labelled in garment terms
(height as a length need, the size the size finder recommended, room at chest / waist / hips,
fit preference, age band). Planted segment redefined accordingly ("women up to 165 cm who need
M or larger return 22 pts more for non-size reasons"). Segment recall 0.90 with fit features
only; FPs 0. Only consented sessions joined to orders (sessions marked not consented skipped).

## Iteration 6 — small brands (15 widget sessions/day, 20 seeds) — FDR 0.353 → 0.061

The power sweep showed 0.3–0.6 unrelated FPs per run at small volume, where a false alert costs
the most trust. 39 of 47 were regional size curves (FR, BE): those regions really differ from
the rest by TV ≈ 0.07 (below the 0.10 bar); the G-test asks "is it off at all?" (yes), and the
point estimate's noise (sd ≈ 0.03 at 300 size checks) put a 0.07 truth over the bar ~16% of the
time per region. **Fix: test the claim being made** — minimum-effect tests, H0 "off by less than
the materiality bar": parametric bootstrap at the boundary for size curves (both samples redrawn),
normal tail for style shifts (null shifts of 0.045 had cleared a 0.04 bar). Recall at that volume
fell 0.48 → 0.34: claiming "10% of units in the wrong sizes" needs more data than claiming "different".

Also from the La Fam dry run: (1) an action with €0 impact (no price joins: sessions keyed by
handle) → rule: no computable money = signal only, no action; (2) a return-risk GBM promoted on
a log-loss gain of 0.0018 with ~20 held-out returns → promotion now needs the paired-bootstrap
90% interval of the per-line log-loss gain to exclude zero; (3) HistGradientBoosting crashed on an
all-missing column (no body data) → uninformative columns dropped; (4) funnel readiness counted
the rarest device → second-largest group.

## Iteration 7 — 20 seeds, final methods

Overall **recall 0.950, FDR 0.017** (171 TP, 3 FP, 180 planted; 13 scenarios × 20 seeds).

| signal | planted | TP | FN | FP | recall | precision |
|---|---|---|---|---|---|---|
| size_curve | 20 | 20 | 0 | 0 | 1.00 | 1.00 |
| fit_drift | 20 | 20 | 0 | 1 | 1.00 | 0.95 |
| chart_mismatch | 20 | 20 | 0 | 1 | 1.00 | 0.95 |
| return_hotspot | 20 | 20 | 0 | 1 | 1.00 | 0.95 |
| bracketing | 20 | 20 | 0 | 0 | 1.00 | 1.00 |
| lost_demand | 20 | 14 | 6 | 0 | 0.70 | 1.00 |
| segment | 20 | 18 | 2 | 0 | 0.90 | 1.00 |
| funnel_leak | 20 | 20 | 0 | 0 | 1.00 | 1.00 |
| style_shift | 20 | 19 | 1 | 0 | 0.95 | 1.00 |

Null worlds: null 0 FP / 20 runs, null_small 0 / 20, null_large 1 / 20 (fit_drift p09:M, p = 3e-5,
n = 331). Simpson: region FR found 20/20, the misleading product never flagged. small_n: nothing
emitted with confidence >= 0.5 (nothing emitted at all). runs_small never called a chart problem.

Remaining misses, with the reason:
- lost_demand 6 misses (p 0.003–0.035 on 72–172 sold-out checks): power-limited, see the table —
  the standard world sits at the 80%-power volume. Between iteration 4 and 7 two more misses: the
  minimum-effect tests now select fewer FDR families, so the within-family cut q·R/m is stricter.
  That is the cost of controlling FDR per family; accepted rather than loosened.
- segment 2 misses: seed 1 found "shoppers up to 168 cm who wear M or larger" (p = 5e-7) — right
  place, but men under 168 cm dilute it below the 50% member-precision the matcher demands; seed 6
  p = 0.015 on the held-out half (power).
- style_shift seed 9: green rose by 4.9 points against a 4-point bar; the minimum-effect test
  (correctly) will not claim > 4 points from that.

Unit tests (test_stats, test_actions, test_outcomes, test_routes): 30 passed.

---

## Power analysis — data a brand needs before each signal is trustworthy

Planted effect sizes are the standard ones in `synthetic.SCENARIOS`. Volume = widget sessions a
day (outside-the-widget orders scale with it, 0.3 lines per session); 180-day window, 10 seeds per
cell. "Need" = smallest volume with recall >= 0.8. Brand-level totals are per 180 days.

| signal (planted effect) | needs, per subject | brand volume at that point (180 d) |
|---|---|---|
| return_hotspot (a region +25 pts) | **160 orders** with a known outcome | ~940 web order lines, 1,800 widget sessions |
| fit_drift (one size cut 4.5 cm small) | **45 orders of that product size** with a return reason | ~7,500 web lines, 2,200 orders via size finder |
| chart_mismatch (every size ~1 size small) | **135 orders of the product** | ~3,800 web lines, 1,100 via size finder |
| size_curve (a region ~0.75 size larger) | **1,350 size checks** in the region | ~3,800 web lines, 7,200 widget sessions |
| bracketing (a group orders 2 sizes 30%) | **210 orders via size finder** in the group | ~1,150 orders via size finder |
| funnel_leak (25% cart failures on a device) | **~2,000 visits on the second device** (4,750 on the leaking one) | 7,200 widget sessions |
| lost_demand (a size sold out, 60% walk away) | **~140 size checks that met the sold-out size** | 27,000 widget sessions |
| segment (+22 pts non-size returns) | **~4,000 orders via size finder** (160 in the group's held-out half) | 14,000 web lines |
| style_shift (green share x3 over 6 months) | **~7,200 product visits per half-year** | 14,400 widget sessions |

Recall by volume (sessions/day 10 / 20 / 40 / 80 / 150 / 300):
return_hotspot .8/1/1/1/1/1 · chart_mismatch .1/.7/.9/1/1/1 · fit_drift 0/0/.1/1/1/1 ·
size_curve .4/.4/.9/1/1/1 · bracketing 0/.6/1/1/1/1 · funnel_leak .5/.7/1/1/1/1 ·
lost_demand 0/0/.1/.3/.8/1 · segment 0/0/0/.5/.8/1 · style_shift .2/.3/.5/.8/.9/1.
False positives per run at 10–20 sessions/day after iteration 6: 0.0–0.3 (before: 0.3–0.6).

**What this means for sales (La Fam scale).** La Fam (collection backfill, last 60 days): 2,012 paid
orders, 2,952 lines, 1,875 web, **34 line_property + 68 inferred** attributed lines, 34 returned (1
attributed), 86 of 102 labelled lines bought the recommended size. Order volume alone (~5,600 web
lines / 180 d) already supports product return hotspots and, once sizes are on order lines,
chart_mismatch on best-sellers. Everything that needs the size finder joined to the order
(fit_drift by size, bracketing groups, segments) needs on the order of 1,000–4,000 attributed
orders per half-year — 10–40x today's ~300 per half-year. The attribution fix (cart attributes +
checkout pixel) is the unlock, not more modelling.

## Models (backtests, time split, held-out later 30%, 8 seeds)

Return risk per order line (planted world "all" / null world, mean of 8 seeds, held-out = last 30% by time):

| model | AUC | log-loss | Brier | ECE | promoted |
|---|---|---|---|---|---|
| baseline: brand rate | 0.500 / 0.500 | — | — | — | — |
| baseline: product × size (shrunk) | 0.540 / 0.530 | 0.581 / 0.548 | 0.196 / 0.181 | — | — |
| HistGradientBoosting | **0.667 / 0.668** | **0.534 / 0.504** | **0.176 / 0.164** | 0.014 / 0.014 | 8/8 / 4/8 |
| MLP (32-16) | 0.648 / 0.643 | 0.554 / 0.517 | 0.183 / 0.168 | 0.043 / 0.026 | 0 / 0 |

The GBM learns what the baselines cannot: the gap between the size bought and the size
recommended, bracketing, and body inputs. In the null world the GBM still beats the baseline on
log-loss, but 4 of 8 seeds fail the calibration rule (ECE within 0.01 of the baseline's) and are
not promoted. The MLP is never promoted: its log-loss is worse than the GBM's and it is less calibrated.
Since iteration 6, promotion also needs the paired-bootstrap 90% interval of the log-loss gain to
exclude zero. Labels exclude `attribution = 'inferred'` lines by default (their joined body /
recommendation may belong to someone else); `include_inferred=True` down-weights them by confidence.

Size-demand forecast (shares per product × size, next third of the window): Dirichlet (brand
prior + sold units + 0.5 × size checks) MAE 0.026 / 0.023 vs naive last-period 0.035 / 0.032;
promoted 16/16. Segments: KMeans k = 2 by silhouette, bootstrap ARI 0.986 (stable, >= 0.75).

Outcome measurement (test_outcomes.py, 10 seeds each): DiD recovers a −10 pt effect within ±3 pts
with no confound, with a +8 pt seasonal swing, and with eight high-return launches. With the
seasonal swing, plain before/after reports returns UP for an action that cut them 4 points;
DiD reports −4. A null effect is called "did:positive" in ≤ 2/10 runs.

---

## Review — money overstatements and scope (independent second review, 2026-12-05)

Each item: a failing test first (`test_review.py`), then the cause fixed. All 15 reproductions failed
before their fix (one extra guard, "no promotion on shuffled labels", passed before and after).

| # | Overstatement (shown by the failing test) | Cause | Fix |
|---|---|---|---|
| 16 | 30 outcome rows after 30 nightly runs; an *inconclusive* €20 counted as saved | outcomes inserted every run; summary summed all rows | upsert on (action_id, metric), latest only; outcomes carry `verdict` and `realised_eur_low`; "saved" = positive verdicts at the low bound |
| 17 | product + size hotspot on the same lines: €129.60 claimed vs €81 for one claim; headline summed midpoints (150 vs 40) | every action priced on all its lines | each order line's avoidable returns claimed by at most one action, highest priority first (`share_unclaimed`); headline = sum of low bounds |
| 18 | style shift €1,824 on a value selling 10 units/month (cap €96) | multiplied by the relative change, unbounded | absolute share change x brand units, capped at the value's own units |
| 19 | 500 SEK read as €500 | catalogue price fallback ignored currency | EUR only (`unit_price_eur`, or a price whose currency IS EUR); otherwise "not priced yet", €0 |
| 20 | a 3-day sell-out produced a restock action (x10 to a month) | `max(1, days)` | no action under 14 days sold out; scaling never from less than 14 days |
| 21a | regression-to-the-mean world, action does nothing: old before-window gave delta −6.6 pts, "positive" 5/12 | before-window was the 30 days before the decision, inside the detection window the subject was selected on | before-window ends where detection began (payload carries the detection window; the engine loads further back for outcomes). Same worlds: delta 0.0, positive 2/12 (≈ the 10% expected at an 80% bound) |
| 21b | chart fix measured against its own (treated) category | control = same category | fix_size_chart scope = category, control = other categories |
| 21c | restock measured on the whole product (a third of the effect, on 3x the sessions) | product-level sessions | sessions that wanted that size; control = same size on other products |
| 22 | baseline picked on the held-out window; 2 models tested uncorrected; line-level bootstrap; 21-day maturity < 30-day return policy | — | baseline picked on the training tail; Holm over the 2 candidates; bootstrap by order; maturity = return window (30) + 7 = 37 days |
| 23 | another brand's chart rewritten by chart_id | update filtered by id only | select and update filtered by the shop's brand_id; foreign id -> 409, nothing written |
| 24 | run limit in one worker's memory; synchronous run; /readiness reran every signal | — | runs recorded in the database (`model_runs` row, model `intelligence_run`), limit counted there; run in a background task, `GET /run/{id}`; readiness from per-signal count functions (the same ones the signals report), cached 10 min |

Dashboard items, each with a test: minors (`<18`, legacy `15-24`) dropped from everything (a test injects 400 of
them who all return one product: signals, actions and money identical, the strings appear nowhere); a stale
column index printed "<18" under a "mostly 25-34" label (fixed: one modal-age function for both); `dismiss_reason`
/ `reason_code`; `snoozed` count and `snoozed_at`; thousands separators; titles written to fit (no cutting);
plain `impact_basis` with `calc_text`; segment ids on /segments; numbered `steps`.

**Effect on recovery (20 seeds, same 13 scenarios): recall 0.950, FDR 0.017 — unchanged.** Null worlds now
0 / 0 / 0 false findings (was 0 / 0 / 1). The 37-day maturity removed the null_large fit_drift FP (a late return
counted as kept had tilted one size). Models (8 seeds): GBM AUC 0.672 vs product×size 0.545, promoted 7/8 in the
planted world and 5/8 in the null world (was 8/8 and 4/8: Holm and order-clustering are stricter); MLP 0/16;
size-demand 16/16; segments ARI 0.986.

## Review round 3 (2026-12-06)

Failing test first for each (`test_review.py`, "round 3"; production-path tests use `fakedb.py`, a supabase-py
stand-in with column projection, missing columns 42703, a missing unique index 42P10, and injected failures).

| # | What the failing test showed | Fix |
|---|---|---|
| I1 | the production loader selected `id,action_type,status,decided_at,executed_at,dedupe_key,payload`: no `dismiss_reason`, no `snoozed_until`; already_done / not_priority / snooze / wrong_data were all ignored in production (MemoryStore hid it) | one loader, `store.load_action_history`, used by both the data source and the store; selects `dismiss_reason` and `snoozed_until` (falls back to `payload.snoozed_until` when the column is missing). Tested on the Supabase path with and without the column |
| I2 | the exact example (100 lines, only M bad: 20 lines at +0.5): 18 returns claimed for 10 real; with the product first, the M action vanished | suppressed actions removed before allocation; most specific subject claims first; a partly-claimed action is priced on the excess of its own free lines (Σ returned − expected over unclaimed lines, from per-line expectations `stats.row_expected`), and kept only if that leftover is significant on its own (z ≥ 1.645), else dropped and listed in the specific action's `payload.also_explains`. Example: 10 claimed (truth 10), M kept; with other sizes truly worse (+0.1): both kept, 18 claimed (truth 18) |
| I3 | a "buy more green" and a failed-add-to-cart `review_product` were measured on return_rate | metric from the signal kind: style_shift → not_measurable, lost_demand (cart) → conversion on the variant, target_segment and group-level bracketing → not_measurable |
| I4 | without 013's round-2 part: `/actions` read as TablesMissing; the outcome upsert failed with 42P10; a failure mid-save left signals behind | `schema.py`: REQUIRED_COLUMNS / OPTIONAL_COLUMNS / REQUIRED_UNIQUE (for scripts/check_schema.py) and a column probe cached on the client; optional columns dropped from selects and writes (snooze → payload, verdict / low bound → notes); 42P10 → delete + insert; actions written last in one statement, and on any failure this run's signals and model runs are deleted |
| I5 | summary had no measurement state | `measuring`, `positive`, `negative`, `inconclusive`, `not_measurable` counts (latest outcome per acted-on action) |
| I6 | region hotspot price averaged unpriced lines as €0 (€50 instead of €100) | mean over priced lines only |
