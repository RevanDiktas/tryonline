"""
Synthetic fashion brand with PLANTED ground truth, for testing the engine offline.

The world (one brand, six months):
  shoppers   gender, height, weight, age band, shape answers, fit preference; chest
             from those + noise; regional body differences (NL/DE slightly larger, FR smaller)
  products   category, colour family, pattern, price, popularity, sizes XS..XXL, a nominal
             unisex chest chart, a per-size "cut" (how the garment really fits), a planned
             stock curve (expected demand + noise)
  sessions   widget sessions; 75% give body inputs and get a recommendation from the NOMINAL
             chart (the size engine does not know a garment is cut small); device and source
  funnel     add to cart -> cart ok / fail -> purchase -> order lines (+ bracketing: a second
             size in the same order) -> return with a reason after 3..18 days
  outside    orders that never touched the widget (attribution none), same fit physics

Planted patterns (each a knob, each with a known answer in Dataset.truth):
  runs_small      one size of one product is cut small: SIZE_TOO_SMALL returns concentrate on
                  it; some shoppers size up                        -> fit_drift  variant pid:M
  chart_offset    every size of one product runs ~one size small   -> chart_mismatch  product
  sold_out        one size sold out for the last 40% of the window -> lost_demand  variant
  region_curve    one region's bodies are ~0.75 size larger        -> size_curve  region
  bracketing      18-24 year olds order two sizes 30% of the time  -> bracketing segment
  device_leak     add-to-cart fails on mobile 25% of the time      -> funnel_leak  device
  style_shift     green items' share of demand triples over time   -> style_shift brand
  segment_returns shorter women (<= 165 cm) who need M or larger return 22 points more for
                  non-size reasons (proportions)                   -> segment
  simpson         FR returns everything more; product A sells mostly in FR and is, within
                  each region, slightly BETTER than average        -> return_hotspot region FR,
                                                                     never product A
Null scenarios plant nothing; small-n plants a strong effect on very little data.
"""
from __future__ import annotations

import math
import zlib
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import numpy as np

from app.services.intelligence.data import Dataset

SIZES = ["XS", "S", "M", "L", "XL", "XXL"]
BOUNDS = np.array([84.0, 90.0, 96.0, 102.0, 108.0])     # nominal chest chart (upper bounds)
LOWER = np.concatenate([[-np.inf], BOUNDS])
UPPER = np.concatenate([BOUNDS, [np.inf]])
TOL = 1.5                                               # garment ease, cm
REGIONS = ["NL", "DE", "BE", "FR"]
DEVICES = ["mobile", "desktop", "tablet"]
SOURCES = ["size_finder", "tryon", "ar"]
CATEGORIES = ["tops", "bottoms", "outerwear", "knitwear"]
CATEGORY_NOUN = {"tops": "tee", "bottoms": "trousers", "outerwear": "jacket", "knitwear": "jumper"}
COLOURS = ["black", "white", "grey", "blue", "green", "red", "beige"]
PATTERNS = ["solid", "stripe", "logo", "print"]
AGE_P = {"18-24": 0.22, "25-34": 0.33, "35-44": 0.22, "45-54": 0.14, "55-64": 0.07, "65+": 0.02}
NONFIT_REASONS = ["STYLE", "COLOR", "NOT_AS_DESCRIBED", "UNWANTED", "DEFECTIVE"]
NONFIT_P = [0.35, 0.15, 0.2, 0.25, 0.05]


@dataclass
class World:
    seed: int = 0
    n_products: int = 24
    days: int = 180
    end: datetime = datetime(2026, 12, 1, tzinfo=timezone.utc)
    sessions_per_day: float = 150.0
    outside_lines_per_day: float = 45.0
    body_rate: float = 0.75
    follow_rec: float = 0.8
    rec_noise_cm: float = 1.8
    self_noise_cm: float = 3.5
    region_p: tuple = (0.45, 0.25, 0.15, 0.15)
    region_chest_cm: tuple = (1.0, 0.5, 0.0, -1.0)       # mild real differences, not planted
    device_p: tuple = (0.66, 0.28, 0.06)
    source_p: tuple = (0.6, 0.32, 0.08)
    atc_base: float = 0.32
    cart_fail_base: float = 0.015
    buy_after_cart: float = 0.62
    bracket_base: float = 0.03
    fit_fail_return: float = 0.8
    nonfit_return_logit_mean: float = -2.6               # ~7% non-fit returns
    nonfit_product_sd: float = 0.3                       # products differ, nobody planted that
    # planted patterns (None = off)
    runs_small: Optional[dict] = None       # {"size": "M", "shift_cm": 4.5, "size_up": 0.3}
    chart_offset: Optional[dict] = None     # {"shift_cm": 4.0, "size_up": 0.25}
    sold_out: Optional[dict] = None         # {"size": "M", "from_frac": 0.6}
    region_curve: Optional[dict] = None     # {"region": "DE", "chest_cm": 4.5}
    bracketing: Optional[dict] = None       # {"age_band": "18-24", "rate": 0.3}
    device_leak: Optional[dict] = None      # {"device": "mobile", "cart_fail": 0.25}
    style_shift: Optional[dict] = None      # {"colour": "green", "start": 0.6, "end": 2.0}
    segment_returns: Optional[dict] = None  # {"gender": "female", "min_size": "L", "max_height": 165, "extra": 0.22}
    simpson: Optional[dict] = None          # {"region": "FR", "extra": 0.25, "share": 0.8, "within": 0.7}


SCENARIOS: dict[str, dict[str, Any]] = {
    "null": {},
    "null_small": {"sessions_per_day": 8.0, "outside_lines_per_day": 3.0},
    "null_large": {"sessions_per_day": 450.0, "outside_lines_per_day": 130.0},
    "runs_small": {"runs_small": {"size": "M", "shift_cm": 4.5, "size_up": 0.3}},
    "chart_offset": {"chart_offset": {"shift_cm": 4.0, "size_up": 0.25}},
    "sold_out": {"sold_out": {"size": "M", "from_frac": 0.6}},
    "region_curve": {"region_curve": {"region": "DE", "chest_cm": 4.5}},
    "bracketing": {"bracketing": {"age_band": "18-24", "rate": 0.3}},
    "device_leak": {"device_leak": {"device": "mobile", "cart_fail": 0.25}},
    "style_shift": {"style_shift": {"colour": "green", "start": 0.6, "end": 2.0}},
    "segment_returns": {"segment_returns": {"gender": "female", "min_size": "M", "max_height": 165.0, "extra": 0.22}},
    "simpson": {"simpson": {"region": "FR", "extra": 0.25, "share": 0.8, "within": 0.7}},
    "small_n": {"sessions_per_day": 6.0, "outside_lines_per_day": 2.0, "days": 90,
                "runs_small": {"size": "M", "shift_cm": 4.5, "size_up": 0.3}},
}
SCENARIOS["all"] = {k: v for name in ("runs_small", "chart_offset", "sold_out", "region_curve", "bracketing",
                                      "device_leak", "style_shift", "segment_returns")
                    for k, v in SCENARIOS[name].items()}


def _chest(rng, female: np.ndarray, h: np.ndarray, w: np.ndarray, shape_chest: np.ndarray) -> np.ndarray:
    base = np.where(female, 25 + 0.12 * h + 0.72 * w, 24 + 0.12 * h + 0.70 * w)
    return base + 1.5 * shape_chest + rng.normal(0, 2.5, len(h))


def _bodies(rng, n: int, region_codes: np.ndarray, w: World) -> dict[str, np.ndarray]:
    g = rng.random(n)
    gender = np.where(g < 0.62, "female", np.where(g < 0.98, "male", "other"))
    female = gender == "female"
    male_like = ~female
    h = np.where(female, rng.normal(167, 6.5, n), rng.normal(180, 7, n))
    # weight drawn per unit of height squared (simulation only; the engine never sees this ratio)
    ratio = np.where(female, np.exp(rng.normal(math.log(23), 0.14, n)), np.exp(rng.normal(math.log(24.5), 0.12, n)))
    weight = ratio * (h / 100) ** 2
    age = rng.choice(list(AGE_P), n, p=list(AGE_P.values()))
    shape = rng.choice([-1, 0, 1], (n, 3), p=[0.25, 0.5, 0.25])
    fit_pref = rng.choice(["tight", "regular", "loose"], n, p=[0.15, 0.6, 0.25])
    chest = _chest(rng, female, h, weight, shape[:, 0])
    reg_shift = np.array(w.region_chest_cm)[region_codes]
    if w.region_curve:
        reg_shift = reg_shift + np.where(region_codes == REGIONS.index(w.region_curve["region"]),
                                         w.region_curve["chest_cm"], 0.0)
    chest = chest + reg_shift
    # Taller/heavier for the region shift too, so body inputs carry the difference.
    weight = weight + reg_shift * 1.3
    return {"gender": gender, "height": h, "weight": weight,
            "age": age, "shape": shape, "fit_pref": fit_pref, "chest": chest}


def _eff(chest, fit_pref):
    return chest + np.select([fit_pref == "tight", fit_pref == "loose"], [-2.0, 3.0], 0.0)


def _nominal(c: np.ndarray) -> np.ndarray:
    return np.searchsorted(BOUNDS, c)


def generate(scenario: str = "all", seed: int = 0, shop: str = "synthetic.myshopify.com", **overrides) -> Dataset:
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown scenario {scenario!r}; one of {sorted(SCENARIOS)}")
    w = World(seed=seed, **{**SCENARIOS[scenario], **overrides})
    rng = np.random.default_rng(seed * 7919 + zlib.crc32(scenario.encode()) % 997)
    start = w.end - timedelta(days=w.days)
    P = w.n_products
    pids = [f"p{i:02d}" for i in range(P)]

    # ---------------------------------------------------------------- products
    popularity = np.exp(rng.normal(0, 0.45, P))
    atc_factor = np.exp(rng.normal(0, 0.15, P))
    nonfit_logit = rng.normal(w.nonfit_return_logit_mean, w.nonfit_product_sd, P)
    colours = [COLOURS[i % len(COLOURS)] for i in rng.permutation(P)]
    patterns = list(rng.choice(PATTERNS, P, p=[0.55, 0.2, 0.15, 0.1]))
    cats = list(rng.choice(CATEGORIES, P))
    prices = np.round(rng.uniform(40, 150, P) / 5) * 5
    cut = np.zeros((P, len(SIZES)))   # cm the garment runs small at each size

    order = np.argsort(-popularity)
    top = [int(i) for i in order[: max(4, P // 2)]]   # planted products come from the better sellers
    picks = list(rng.permutation(top))
    truth: dict[str, Any] = {"scenario": scenario, "seed": seed, "find": [], "allowed": [], "forbidden": []}

    def pick() -> int:
        return int(picks.pop(0))

    small_p = chart_p = sold_p = simpson_p = None
    if w.runs_small:
        small_p = pick()
        cut[small_p, SIZES.index(w.runs_small["size"])] = w.runs_small["shift_cm"]
        truth["find"].append({"kind": "fit_drift", "subject_id": f"{pids[small_p]}:{w.runs_small['size']}",
                              "direction": "small"})
        truth["allowed"] += [{"kind": k, "prefix": pids[small_p]} for k in ("return_hotspot", "size_curve", "fit_drift")]
        truth["forbidden"].append({"kind": "chart_mismatch", "subject_id": pids[small_p]})
    if w.chart_offset:
        chart_p = pick()
        cut[chart_p, :] = w.chart_offset["shift_cm"]
        truth["find"].append({"kind": "chart_mismatch", "subject_id": pids[chart_p], "direction": "small"})
        truth["allowed"] += [{"kind": k, "prefix": pids[chart_p]} for k in ("return_hotspot", "size_curve", "fit_drift")]
    if w.sold_out:
        sold_p = pick()
        truth["find"].append({"kind": "lost_demand", "subject_id": f"{pids[sold_p]}:{w.sold_out['size']}"})
        truth["allowed"] += [{"kind": k, "prefix": pids[sold_p]} for k in ("return_hotspot", "size_curve", "fit_drift")]
    if w.simpson:
        simpson_p = pick()
        nonfit_logit[simpson_p] = w.nonfit_return_logit_mean      # a typical product...
        truth["find"].append({"kind": "return_hotspot", "subject_id": w.simpson["region"]})
        truth["forbidden"] += [{"kind": "return_hotspot", "prefix": pids[simpson_p]}]
        truth["simpson_product"] = pids[simpson_p]
    if w.bracketing:
        truth["find"].append({"kind": "bracketing", "subject_id": f"age_band={w.bracketing['age_band']}"})
        truth["allowed"].append({"kind": "segment", "member_rule": "bracketing"})
    if w.device_leak:
        truth["find"].append({"kind": "funnel_leak", "subject_id": f"device={w.device_leak['device']}"})
    if w.style_shift:
        truth["find"].append({"kind": "style_shift", "subject_id": f"colour_family={w.style_shift['colour']}",
                              "direction": "rising"})
        truth["allowed"].append({"kind": "style_shift", "direction": "falling"})
        for i in range(P):
            if colours[i] == w.style_shift["colour"]:
                truth["allowed"] += [{"kind": k, "prefix": pids[i]} for k in ("size_curve",)]
    if w.segment_returns:
        truth["find"].append({"kind": "segment", "member_rule": "segment_returns"})
    if w.region_curve:
        truth["region_curve"] = w.region_curve["region"]

    # planned stock curve: expected demand of the null population, + noise per product
    mc = 40000
    mc_reg = rng.choice(len(REGIONS), mc, p=w.region_p)
    null_w = replace(w, region_curve=None)
    b = _bodies(rng, mc, mc_reg, null_w)
    # The brand plans stock on the demand it measures (recommended sizes, noise included),
    # with small per-product planning error: in the null the stock is right to within ~2%.
    planned = np.bincount(_nominal(_eff(b["chest"], b["fit_pref"]) + rng.normal(0, w.rec_noise_cm, mc)),
                          minlength=len(SIZES)) / mc
    stock_curves = np.array([rng.dirichlet(planned * 3000 + 0.5) for _ in range(P)])

    # ---------------------------------------------------------------- sessions
    n_sess = rng.poisson(w.sessions_per_day * w.days)
    t_days = np.sort(rng.uniform(0, w.days, n_sess))
    frac = t_days / w.days
    weights = np.tile(popularity, (n_sess, 1))
    if w.style_shift:
        mult = w.style_shift["start"] + (w.style_shift["end"] - w.style_shift["start"]) * frac
        for i in range(P):
            if colours[i] == w.style_shift["colour"]:
                weights[:, i] *= mult
    cum = np.cumsum(weights / weights.sum(1, keepdims=True), axis=1)
    prod = (rng.random(n_sess)[:, None] > cum).sum(1)
    prod = np.minimum(prod, P - 1)

    # visitors: some shoppers come back; a visitor's region is their home
    n_vis = max(1, int(n_sess * 0.8))
    vis_region = rng.choice(len(REGIONS), n_vis, p=w.region_p)
    visitor = rng.integers(0, n_vis, n_sess)
    if w.simpson:
        fr = REGIONS.index(w.simpson["region"])
        fr_vis = np.flatnonzero(vis_region == fr); other_vis = np.flatnonzero(vis_region != fr)
        on = np.flatnonzero(prod == simpson_p)
        to_fr = rng.random(len(on)) < w.simpson["share"]
        visitor[on[to_fr]] = rng.choice(fr_vis, to_fr.sum())
        visitor[on[~to_fr]] = rng.choice(other_vis, (~to_fr).sum())
    region = vis_region[visitor]
    device = rng.choice(len(DEVICES), n_sess, p=w.device_p)
    source = rng.choice(len(SOURCES), n_sess, p=w.source_p)
    body = _bodies(rng, n_vis, vis_region, w)
    has_body = rng.random(n_sess) < w.body_rate

    sessions, bodies_out, lines = [], {}, []
    order_no = 0
    sold_from = w.sold_out["from_frac"] if w.sold_out else 2.0
    sold_size = SIZES.index(w.sold_out["size"]) if w.sold_out else -1
    nonfit_p = 1 / (1 + np.exp(-nonfit_logit))

    def fit_result(p: int, size_i: int, c_eff: float) -> Optional[str]:
        lo = LOWER[size_i] - cut[p, size_i] - TOL
        hi = UPPER[size_i] - cut[p, size_i] + TOL
        if c_eff > hi:
            return "SIZE_TOO_SMALL"
        if c_eff < lo:
            return "SIZE_TOO_LARGE"
        return None

    def _in_segment(vi: int) -> bool:
        sr = w.segment_returns
        return bool(body["gender"][vi] == sr["gender"] and body["height"][vi] <= sr["max_height"]
                    and v_eff[vi] >= LOWER[SIZES.index(sr["min_size"])])

    def nonfit_prob(p: int, reg: int, vi: Optional[int]) -> float:
        q = nonfit_p[p]
        if w.simpson:
            if p == simpson_p:
                q = q * w.simpson["within"]
            if reg == REGIONS.index(w.simpson["region"]):
                q = q + w.simpson["extra"]
        if w.segment_returns and vi is not None:
            sr = w.segment_returns
            if _in_segment(vi):
                q = q + sr["extra"]
        return min(q, 0.95)

    def make_lines(p, sizes_bought, c_eff, ts, reg, dev, sid, vid, rec, vi, oid):
        """One order: one line per size. Bracketed orders keep the best fit."""
        out = []
        fits = [fit_result(p, s, c_eff) for s in sizes_bought]
        keep = 0
        if len(sizes_bought) > 1:
            ok = [i for i, f in enumerate(fits) if f is None]
            keep = ok[0] if ok else 0
        nf = nonfit_prob(p, reg, vi)
        for i, s in enumerate(sizes_bought):
            reason = None
            if len(sizes_bought) > 1 and i != keep:
                reason = "SIZE_TOO_LARGE" if s > sizes_bought[keep] else "SIZE_TOO_SMALL"
            elif fits[i] is not None and rng.random() < w.fit_fail_return:
                reason = fits[i]
            elif rng.random() < nf:
                reason = str(rng.choice(NONFIT_REASONS, p=NONFIT_P))
            ret_at = ts + timedelta(days=float(rng.uniform(3, 18))) if reason else None
            if ret_at is not None and ret_at > w.end:
                ret_at, reason = None, None     # not back yet: censored at the window end
            price = float(prices[p])
            out.append({
                "shop_domain": shop, "order_id": oid, "line_id": f"{oid}:{i}", "ordered_at": ts,
                "product_id": pids[p], "variant_id": f"{pids[p]}-{SIZES[s]}", "title": f"Product {p}",
                "size_bought": SIZES[s], "colour": colours[p], "quantity": 1,
                "unit_price": price, "unit_price_eur": price, "currency": "EUR", "source_name": "web",
                "attribution": "line_property" if sid else "none",
                "attribution_confidence": 1.0 if sid else None, "session_id": sid, "visitor_id": vid,
                "size_recommended": SIZES[rec] if rec is not None else None,
                "is_bracketed": len(sizes_bought) > 1,
                "bracket_sizes": [SIZES[x] for x in sizes_bought] if len(sizes_bought) > 1 else None,
                "country": REGIONS[reg], "device_class": DEVICES[dev] if dev is not None else None,
                "returned_qty": 1 if reason else 0, "return_reason": reason, "returned_at": ret_at,
                "days_to_return": (ret_at - ts).days if ret_at else None,
            })
        return out

    v_eff = _eff(body["chest"], body["fit_pref"])
    s_eff = v_eff[visitor]
    s_rec = _nominal(s_eff + rng.normal(0, w.rec_noise_cm, n_sess))
    s_self = _nominal(s_eff + rng.normal(0, w.self_noise_cm, n_sess))
    s_follow = rng.random(n_sess) < w.follow_rec
    for k in range(n_sess):
        p = int(prod[k]); vi = int(visitor[k]); reg = int(region[k])
        ts = start + timedelta(days=float(t_days[k]))
        sid = f"s{seed}-{k:06d}"
        vid = f"v{seed}-{vi:06d}"
        c_eff = float(s_eff[k])
        rec = None
        if has_body[k]:
            rec = int(s_rec[k])
            bodies_out[sid] = {
                "session_id": sid, "gender": str(body["gender"][vi]),
                "height_cm": round(float(body["height"][vi]), 1), "weight_kg": round(float(body["weight"][vi]), 1),
                "age_band": str(body["age"][vi]),
                "shape": {"chest": int(body["shape"][vi, 0]), "belly": int(body["shape"][vi, 1]), "hips": int(body["shape"][vi, 2])},
                "fit_preference": str(body["fit_pref"][vi]), "source": "quiz",
            }
        choice = rec if (rec is not None and s_follow[k]) else int(s_self[k])
        if w.runs_small and p == small_p and choice == SIZES.index(w.runs_small["size"]) and rng.random() < w.runs_small["size_up"]:
            choice = min(choice + 1, len(SIZES) - 1)
        if w.chart_offset and p == chart_p and rng.random() < w.chart_offset["size_up"]:
            choice = min(choice + 1, len(SIZES) - 1)
        sold_out = None
        abandon = False
        if w.sold_out and p == sold_p and frac[k] >= sold_from and choice == sold_size:
            sold_out = SIZES[sold_size]
            u = rng.random()
            if u < 0.6:
                abandon = True
            elif u < 0.85:
                choice = sold_size + 1
            else:
                choice = sold_size - 1
        added = (not abandon) and rng.random() < w.atc_base * atc_factor[p]
        fail_p = w.cart_fail_base
        if w.device_leak and DEVICES[device[k]] == w.device_leak["device"]:
            fail_p = w.device_leak["cart_fail"]
        cart_fail = added and rng.random() < fail_p
        purchased = added and not cart_fail and rng.random() < w.buy_after_cart
        sessions.append({
            "session_id": sid, "product_id": pids[p], "product_handle": f"product-{p}",
            "created_at": ts, "device_class": DEVICES[device[k]], "os": None, "browser": None,
            "source": SOURCES[source[k]], "country": REGIONS[reg], "visitor_id": vid, "user_id": None,
            "size_recommended": SIZES[rec] if rec is not None else None,
            "size_selected": SIZES[choice], "sold_out_size": sold_out,
            "added_to_cart": bool(added), "cart_ok": bool(added and not cart_fail) if added else None,
            "cart_fail": bool(cart_fail), "purchased": bool(purchased),
        })
        if purchased:
            br = w.bracket_base * (2.0 if rec is None else 1.0)
            if w.bracketing and has_body[k] and body["age"][vi] == w.bracketing["age_band"]:
                br = w.bracketing["rate"]
            sizes_bought = [choice]
            if rng.random() < br:
                other = choice + (1 if (rng.random() < 0.5 and choice < len(SIZES) - 1) or choice == 0 else -1)
                if not (w.sold_out and p == sold_p and frac[k] >= sold_from and other == sold_size):
                    sizes_bought = sorted([choice, other])
            order_no += 1
            lines += make_lines(p, sizes_bought, c_eff, ts + timedelta(minutes=5), reg, int(device[k]), sid, vid,
                                rec, vi if has_body[k] else None, f"o{seed}-{order_no:07d}")

    # ---------------------------------------------------------------- orders outside the widget
    n_out = rng.poisson(w.outside_lines_per_day * w.days)
    o_days = np.sort(rng.uniform(0, w.days, n_out))
    o_reg = rng.choice(len(REGIONS), n_out, p=w.region_p)
    o_body = _bodies(rng, n_out, o_reg, w)
    o_w = np.tile(popularity, (n_out, 1))
    if w.style_shift:
        mult = w.style_shift["start"] + (w.style_shift["end"] - w.style_shift["start"]) * (o_days / w.days)
        for i in range(P):
            if colours[i] == w.style_shift["colour"]:
                o_w[:, i] *= mult
    o_cum = np.cumsum(o_w / o_w.sum(1, keepdims=True), axis=1)
    o_prod = np.minimum((rng.random(n_out)[:, None] > o_cum).sum(1), P - 1)
    if w.simpson:
        fr = REGIONS.index(w.simpson["region"])
        on = o_prod == simpson_p
        others = [i for i in range(len(REGIONS)) if i != fr]
        rp = np.array([w.region_p[i] for i in others]); rp = rp / rp.sum()
        o_reg[on] = np.where(rng.random(on.sum()) < w.simpson["share"], fr, rng.choice(others, on.sum(), p=rp))
    o_eff = _eff(o_body["chest"], o_body["fit_pref"])
    o_choice = _nominal(o_eff + rng.normal(0, w.self_noise_cm, n_out))
    o_dev = rng.choice(len(DEVICES), n_out, p=w.device_p)
    for k in range(n_out):
        p = int(o_prod[k]); choice = int(o_choice[k])
        if w.runs_small and p == small_p and choice == SIZES.index(w.runs_small["size"]) and rng.random() < w.runs_small["size_up"]:
            choice += 1
        if w.chart_offset and p == chart_p and rng.random() < w.chart_offset["size_up"]:
            choice = min(choice + 1, len(SIZES) - 1)
        if w.sold_out and p == sold_p and o_days[k] / w.days >= sold_from and choice == sold_size:
            continue                     # outside shoppers who wanted it simply do not buy
        sizes_bought = [choice]
        if rng.random() < w.bracket_base * 2:
            other = choice + (1 if choice < len(SIZES) - 1 else -1)
            if not (w.sold_out and p == sold_p and o_days[k] / w.days >= sold_from and other == sold_size):
                sizes_bought = sorted([choice, other])
        order_no += 1
        ts = start + timedelta(days=float(o_days[k]))
        lines += make_lines(p, sizes_bought, float(o_eff[k]), ts, int(o_reg[k]), int(o_dev[k]), None, None, None,
                            None, f"o{seed}-{order_no:07d}")

    # ---------------------------------------------------------------- stock
    sold_units = np.zeros((P, len(SIZES)))
    for l in lines:
        sold_units[pids.index(l["product_id"]), SIZES.index(l["size_bought"])] += 1
    products = {}
    for i, pid in enumerate(pids):
        planned_units = np.round(stock_curves[i] * max(sold_units[i].sum(), 1) * 1.4)
        current = np.maximum(planned_units - sold_units[i], 0)
        if w.sold_out and i == sold_p:
            current[sold_size] = 0
        products[pid] = {
            "product_id": pid, "handle": f"product-{i}", "title": f"{colours[i].title()} {CATEGORY_NOUN[cats[i]]} {i}",
            "category": cats[i], "colour_family": colours[i], "pattern": str(patterns[i]),
            "price": float(prices[i]), "currency": "EUR", "sizes": list(SIZES),
            "stock_by_size": {s: int(current[j]) for j, s in enumerate(SIZES)},
            "planned_by_size": {s: int(planned_units[j]) for j, s in enumerate(SIZES)},
        }

    # truth that depends on realised volumes
    if w.region_curve:
        rc = w.region_curve["region"]
        truth["find"].append({"kind": "size_curve", "subject_id": rc})
        truth["allowed"].append({"kind": "size_curve", "prefix": "p"})   # brand-level product curves move too
        # Other regions are compared with a "rest" that now contains the planted region, so
        # they can drift toward the materiality bar: a knock-on, not a separate finding.
        truth["allowed"].append({"kind": "size_curve", "suffix": ""})
    if w.segment_returns:
        sr = w.segment_returns
        truth["segment_members"] = {
            s["session_id"] for s in sessions
            if s["session_id"] in bodies_out
            and _in_segment(int(s["visitor_id"].split("-")[1]))
        }
    if w.bracketing:
        truth["bracketing_members"] = {sid for sid, b in bodies_out.items() if b["age_band"] == w.bracketing["age_band"]}

    # Products whose TRUE non-size return propensity clears the engine's own materiality bar
    # against the median product are real hotspots, even though nobody planted them on purpose
    # (product spread is drawn with logit sd 0.3). Fixed from generator parameters only, before
    # any scoring: allowed, neither credit nor blame (iteration 3).
    base_total = float(np.median(nonfit_p)) + 0.13          # ~13% of lines come back for size
    bar = max(0.04, 0.25 * base_total)
    truth["natural_hotspots"] = [pids[i] for i in range(P) if nonfit_p[i] - np.median(nonfit_p) >= bar]
    for pid in truth["natural_hotspots"]:
        truth["allowed"].append({"kind": "return_hotspot", "prefix": pid})
    if w.segment_returns:
        truth["allowed"].append({"kind": "segment", "member_rule": "segment_enriched"})

    ds = Dataset(shop=shop, window_start=start, window_end=w.end, products=products, sessions=sessions,
                 body_inputs=bodies_out, order_lines=lines, source=f"synthetic:{scenario}:{seed}", truth=truth)
    return ds


# ------------------------------------------------------------------------------- outcome worlds

OUTCOME_DAYS = 330
OUTCOME_T0 = OUTCOME_DAYS - 67          # decision day: 30-day after-window + 37 days to mature
DETECTION_DAYS = 180


def _outcome_frame():
    end = datetime(2026, 12, 1, tzinfo=timezone.utc)
    start = end - timedelta(days=OUTCOME_DAYS)
    t0 = start + timedelta(days=OUTCOME_T0)
    return start, end, t0, t0 - timedelta(days=DETECTION_DAYS)


def _line_rows(rng, shop, pid, rate_at, n_per_day, day_from, day_to, start, size="M", tag="o"):
    rows = []
    n = rng.poisson(n_per_day * (day_to - day_from))
    for d in rng.uniform(day_from, day_to, n):
        ts = start + timedelta(days=float(d))
        ret = rng.random() < max(0.0, rate_at(float(d)))
        oid = f"{tag}{pid}-{len(rows)}-{int(d * 1000)}"
        rows.append({"shop_domain": shop, "order_id": oid, "line_id": f"{oid}:0", "ordered_at": ts,
                     "product_id": pid, "size_bought": size, "quantity": 1, "unit_price": 80.0,
                     "unit_price_eur": 80.0, "currency": "EUR", "source_name": "web",
                     "returned_qty": int(ret), "return_reason": "SIZE_TOO_SMALL" if ret else None,
                     "returned_at": ts + timedelta(days=7) if ret else None, "session_id": None,
                     "attribution": "none"})
    return rows


def _product(pid, cat="tops"):
    return {"product_id": pid, "title": f"Product {pid}", "price": 80.0, "currency": "EUR", "sizes": SIZES,
            "stock_by_size": {}, "category": cat, "colour_family": "black", "pattern": "solid"}


def generate_outcome_world(seed: int = 0, effect: float = -0.10, confound: str = "none",
                           shop: str = "synthetic.myshopify.com") -> tuple[Dataset, dict]:
    """A brand that accepted one action. The treated scope's return rate changes by `effect`
    from the decision day. The world reaches back before the detection window, where outcome
    measurement takes its before-window. Confounds that fool a plain before/after or a careless
    control:
        seasonal  every product's return rate rises 8 points after the decision (sale season)
        launch    eight new high-return products launch after the decision (shifts the mix)
        category  a size-chart fix: the chart covers all 8 tops, so all 8 change; the 8
                  bottoms are the only clean control"""
    rng = np.random.default_rng(10_000 + seed)
    start, end, t0, det = _outcome_frame()
    base = rng.uniform(0.12, 0.22, 16)
    lines, products = [], {}
    for p in range(16 + (8 if confound == "launch" else 0)):
        pid = f"p{p:02d}"
        launched = p >= 16
        cat = ("tops" if p < 8 else "bottoms") if confound == "category" else "tops"
        products[pid] = _product(pid, cat)
        treated = (cat == "tops") if confound == "category" else (p == 0)
        r0 = 0.35 if launched else base[p]

        def rate_at(d, r0=r0, treated=treated):
            r = r0
            if d >= OUTCOME_T0 and confound == "seasonal":
                r += 0.08
            if d >= OUTCOME_T0 and treated:
                r += effect
            return r
        lines += _line_rows(rng, shop, pid, rate_at, 5.0 if not launched else 10.0,
                            OUTCOME_T0 if launched else 0, OUTCOME_DAYS - 37, start)
    ds = Dataset(shop=shop, window_start=start, window_end=end, products=products, order_lines=lines,
                 source=f"synthetic:outcome:{confound}:{seed}")
    atype = "fix_size_chart" if confound == "category" else "add_fit_note"
    action = {"id": f"a{seed}", "action_type": atype, "status": "accepted", "decided_at": t0, "executed_at": None,
              "dedupe_key": f"{atype}:x:p00", "payload": {"product_id": "p00", "size": "M",
                                                         "detected_window_start": det.isoformat()}}
    return ds, action


def generate_rtm_world(seed: int = 0, shop: str = "synthetic.myshopify.com") -> tuple[Dataset, dict]:
    """Regression to the mean: 20 identical products (15% returns, forever). The engine 'acts' on
    the one that looked worst in the 30 days before the decision; the action does nothing. A
    before-window inside the detection window would show it improving."""
    rng = np.random.default_rng(20_000 + seed)
    start, end, t0, det = _outcome_frame()
    lines, products = [], {}
    for p in range(20):
        pid = f"p{p:02d}"
        products[pid] = _product(pid)
        lines += _line_rows(rng, shop, pid, lambda d: 0.15, 4.0, 0, OUTCOME_DAYS - 37, start)
    look = [l for l in lines if t0 - timedelta(days=30) <= l["ordered_at"] < t0]
    worst = max(products, key=lambda p: np.mean([l["returned_qty"] for l in look if l["product_id"] == p]))
    ds = Dataset(shop=shop, window_start=start, window_end=end, products=products, order_lines=lines,
                 source=f"synthetic:rtm:{seed}")
    action = {"id": f"r{seed}", "action_type": "review_product", "status": "accepted", "decided_at": t0,
              "executed_at": None, "dedupe_key": f"review_product:return_hotspot:{worst}",
              "payload": {"product_id": worst, "detected_window_start": det.isoformat()}}
    return ds, action


def generate_restock_world(seed: int = 0, shop: str = "synthetic.myshopify.com") -> tuple[Dataset, dict]:
    """Size M of p00 was sold out until the decision and converts 5%; restocked, 25%. S and L of
    p00, and every size of the other products, convert 20% throughout. The restock's effect is
    +20 points on the variant; the whole product would show a third of that."""
    rng = np.random.default_rng(30_000 + seed)
    start, end, t0, det = _outcome_frame()
    sessions, products = [], {}
    for p in range(10):
        pid = f"p{p:02d}"
        products[pid] = _product(pid)
        n = rng.poisson(12 * OUTCOME_DAYS)
        for k, d in enumerate(rng.uniform(0, OUTCOME_DAYS, n)):
            size = str(rng.choice(["S", "M", "L"]))
            ts = start + timedelta(days=float(d))
            conv = 0.20
            sold = None
            if p == 0 and size == "M":
                if d < OUTCOME_T0:
                    conv, sold = 0.05, "M"
                else:
                    conv = 0.25
            sessions.append({"session_id": f"{pid}-{k}", "product_id": pid, "created_at": ts,
                             "size_selected": size, "size_recommended": size, "sold_out_size": sold,
                             "purchased": bool(rng.random() < conv), "added_to_cart": False, "cart_fail": False})
    lines = [{"shop_domain": shop, "order_id": f"x{p}", "line_id": f"x{p}:0", "ordered_at": start,
              "product_id": f"p{p:02d}", "size_bought": "M", "quantity": 1, "unit_price": 80.0,
              "unit_price_eur": 80.0, "currency": "EUR", "source_name": "web", "returned_qty": 0}
             for p in range(10)]
    ds = Dataset(shop=shop, window_start=start, window_end=end, products=products, sessions=sessions,
                 order_lines=lines, source=f"synthetic:restock:{seed}")
    action = {"id": f"s{seed}", "action_type": "restock_size", "status": "accepted", "decided_at": t0,
              "executed_at": None, "dedupe_key": "restock_size:lost_demand:p00:M",
              "payload": {"product_id": "p00", "size": "M", "detected_window_start": det.isoformat()}}
    return ds, action
