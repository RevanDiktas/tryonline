"""
size_curve: demand by size vs what is stocked, per product and per product x region, and the
share to buy per size in the next production run.

Demand comes from body inputs: the size the size engine recommended for each shopper who gave
height/weight/etc. It is not censored by stock (a shopper whose size is sold out still gets a
recommendation), which sales are. When a product has too few such sessions the curve falls back
to "corrected sales": kept units, with each size return moved to the size the shopper needed
(too small -> next size up). The fallback is shown, never tested.

Stocked = current stock + units sold in the window (what was made available).

Test: minimum-effect test of H0 "the curve is off by less than Settings.material_tv_curve (10% of
units in the wrong sizes)" (min_effect_pvalue). Materiality: the debiased total variation distance
between the posterior demand curve (Dirichlet, prior = stocked curve worth 30 sessions) and the
stocked curve clears the same bar.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Optional

import numpy as np

from app.services.intelligence.config import Settings
from app.services.intelligence.data import Dataset, RETURN_SIZE_LARGE, RETURN_SIZE_SMALL, SIZE_ORDER, norm_size
from app.services.intelligence.signals.base import Finding, Readiness, returned, size_returned
from app.services.intelligence.stats import g_test, total_variation

PRIOR_SESSIONS = 30.0
SIZE_INDEX = {s: i for i, s in enumerate(SIZE_ORDER)}


def _stocked(ds: Dataset, pid: str, sizes: list[str]) -> Optional[np.ndarray]:
    p = ds.products.get(pid) or {}
    stock = p.get("stock_by_size") or {}
    if not stock:
        return None
    sold = Counter(l["size_bought"] for l in ds.web_lines if l["product_id"] == pid and l.get("size_bought"))
    v = np.array([float(stock.get(s, 0) or 0) + sold.get(s, 0) for s in sizes])
    return v if v.sum() > 0 else None


def _demand(ds: Dataset, pid: str, sizes: list[str], region: Optional[str], sessions_by_pid) -> np.ndarray:
    c = Counter(norm_size(s["size_recommended"]) for s in sessions_by_pid.get(pid, [])
                if s.get("size_recommended") and (region is None or s.get("country") == region))
    return np.array([float(c.get(s, 0)) for s in sizes])


def _corrected_sales(lines: list[dict], sizes: list[str]) -> np.ndarray:
    idx = {s: i for i, s in enumerate(sizes)}
    v = np.zeros(len(sizes))
    for l in lines:
        i = idx.get(l.get("size_bought"))
        if i is None:
            continue
        if size_returned(l, RETURN_SIZE_SMALL):
            v[min(i + 1, len(sizes) - 1)] += 1
        elif size_returned(l, RETURN_SIZE_LARGE):
            v[max(i - 1, 0)] += 1
        elif not returned(l):
            v[i] += 1
    return v


def curve(ds: Dataset, pid: str, settings: Settings, region: Optional[str] = None,
          sessions_by_pid=None, lines_by_pid=None) -> dict:
    """Everything GET /size-curve shows for one product (and region), plus the test inputs."""
    sizes = ds.product_sizes(pid)
    if sessions_by_pid is None:
        sessions_by_pid = defaultdict(list)
        for s in ds.sessions:
            sessions_by_pid[s.get("product_id")].append(s)
    if lines_by_pid is None:
        lines_by_pid = defaultdict(list)
        for l in ds.mature_lines(settings.return_maturity_days):
            lines_by_pid[l["product_id"]].append(l)
    lines = [l for l in lines_by_pid.get(pid, []) if region is None or l.get("country") == region]
    demand = _demand(ds, pid, sizes, region, sessions_by_pid)
    stocked = _stocked(ds, pid, sizes)
    basis = "body_inputs"
    if demand.sum() < settings.min_sessions_curve:
        corr = _corrected_sales(lines, sizes)
        if corr.sum() >= demand.sum():
            demand, basis = corr, "corrected_sales"
    n = int(demand.sum())
    stock_shares = stocked / stocked.sum() if stocked is not None else None
    prior = stock_shares if stock_shares is not None else np.full(len(sizes), 1.0 / max(len(sizes), 1))
    alpha = prior * PRIOR_SESSIONS + demand
    rec = alpha / alpha.sum() if alpha.sum() > 0 else prior
    sold = Counter(l["size_bought"] for l in lines if l.get("size_bought"))
    sold_total = sum(sold.values())
    rows = []
    for i, s in enumerate(sizes):
        sl = [l for l in lines if l.get("size_bought") == s]
        rows.append({
            "size": s,
            "demand_share": round(float(demand[i] / n), 4) if n else None,
            "sold_share": round(sold.get(s, 0) / sold_total, 4) if sold_total else None,
            "stock": int((ds.products.get(pid) or {}).get("stock_by_size", {}).get(s, 0) or 0)
                     if stocked is not None else None,
            "recommended_buy_share": round(float(rec[i]), 4),
            "return_rate": round(sum(returned(l) for l in sl) / len(sl), 4) if sl else None,
            "size_return_rate": round(sum(size_returned(l) for l in sl) / len(sl), 4) if sl else None,
        })
    return {"product_id": pid, "title": ds.title(pid), "region": region or "ALL", "n": n, "basis": basis,
            "sizes": rows, "_demand": demand, "_stock_shares": stock_shares, "_alpha": alpha,
            "_rec": rec, "_sizes": sizes, "_units_window": sold_total}


def debiased_tv(post: np.ndarray, ref: np.ndarray, n: float, n_ref: float = float("inf")) -> float:
    """TV between an estimated curve and a reference, minus the TV that sampling noise alone
    produces at this n (combined in quadrature). The raw TV of a noisy curve is biased upward
    by ~0.5 * sum sqrt(2/pi) sqrt(p(1-p)/n): at n = 250 that is ~0.06, most of the materiality
    bar (iteration 2: null curves at n = 65..360 fired at TV ~ 0.105)."""
    tv = total_variation(post, ref)
    if n <= 0:
        return 0.0
    inv = 1.0 / n + (1.0 / n_ref if n_ref and np.isfinite(n_ref) else 0.0)   # the reference is a sample too
    noise = 0.5 * float(np.sum(np.sqrt(2 / np.pi) * np.sqrt(post * (1 - post) * inv)))
    return float(np.sqrt(max(tv * tv - noise * noise, 0.0)))


def min_effect_pvalue(obs: np.ndarray, ref: np.ndarray, n_ref: float, bar: float,
                      rng: np.random.Generator, sims: int = 300) -> float:
    """p-value for H0: TV(true curve, reference) <= bar, i.e. "the curve is off by less than
    the materiality bar". A G-test answers "is it off at all?", which a real but immaterial
    regional difference (TV ~ 0.07) always passes; with the point estimate's noise (sd ~ 0.03 at
    300 size checks) that let ~16% of such regions through per run (iteration 6, small brands).
    Parametric bootstrap at the boundary: a curve exactly `bar` away from the reference in the
    observed direction; both samples redrawn (the reference too when it is a sample), debiased
    TV recomputed; normal tail from the simulated spread."""
    n = float(obs.sum())
    if n <= 0:
        return 1.0
    o = obs / n
    raw = total_variation(o, ref)
    if raw <= 0:
        return 1.0
    q = np.clip(ref + (o - ref) * (bar / raw), 0, None)
    q = q / q.sum()
    finite = np.isfinite(n_ref) and n_ref > 0
    tv_obs = debiased_tv(o, ref, n, n_ref if finite else float("inf"))
    sim = np.empty(sims)
    for i in range(sims):
        os_ = rng.multinomial(int(n), q) / n
        rs_ = (rng.multinomial(int(n_ref), ref) / n_ref) if finite else ref
        sim[i] = debiased_tv(os_, rs_, n, n_ref if finite else float("inf"))
    sd = sim.std()
    if sd <= 1e-9:
        return 0.0 if tv_obs > sim.mean() else 1.0
    from scipy.stats import norm
    return float(norm.sf((tv_obs - sim.mean()) / sd))


def detect(ds: Dataset, settings: Settings, rng: np.random.Generator) -> tuple[list[Finding], list[Readiness]]:
    """Product curves (all regions) against stock; regional curves pooled over products.

    A region's bodies differ from the rest for every product, so a region is tested once,
    pooled across products: its demand by size against what the REST of the brand's shoppers
    want for the same products (expected shares = sum_p n_region,p x rest_share_p). Pooling gives
    the power a single product x region never has (iteration 1: n ~ 150 per product x region,
    TV of a noisy curve is biased upward by ~0.05 and fired on noise). The per-product curve
    for that region is the product's curve reweighted by the region's size ratios."""
    sessions_by_pid = defaultdict(list)
    for s in ds.sessions:
        if s.get("size_recommended"):
            sessions_by_pid[s.get("product_id")].append(s)
    lines_by_pid = defaultdict(list)
    for l in ds.web_lines:
        lines_by_pid[l["product_id"]].append(l)
    out: list[Finding] = []
    best = 0
    curves = {}
    for pid in ds.products:
        c = curve(ds, pid, settings, None, sessions_by_pid, lines_by_pid)
        curves[pid] = c
        if c["basis"] != "body_inputs":
            continue
        best = max(best, c["n"])
        if c["n"] < settings.min_sessions_curve or c["_stock_shares"] is None:
            continue
        k = c["_stock_shares"]
        p = min_effect_pvalue(c["_demand"], k, float("inf"), settings.material_tv_curve, rng)
        tv = debiased_tv(c["_rec"], k, c["n"])
        draws = rng.dirichlet(c["_alpha"], 800)
        tv_draws = 0.5 * np.abs(draws - k).sum(1)
        conf = float((tv_draws >= settings.material_tv_curve / 2).mean())
        out.append(Finding(
            kind="size_curve", subject_type="product", subject_id=pid, product_id=pid,
            p_value=p, material=tv >= settings.material_tv_curve, confidence=conf,
            evidence_n=c["n"], direction="reallocate",
            metrics={"region": "ALL", "sizes": c["_sizes"],
                     "stocked_shares": [round(float(x), 4) for x in k],
                     "demand_shares": [round(float(x), 4) for x in c["_demand"] / c["n"]],
                     "recommended_buy_share": [round(float(x), 4) for x in c["_rec"]],
                     "tv_distance": round(tv, 4),
                     "tv_q10": round(float(np.quantile(tv_draws, 0.1)), 4),
                     "tv_q90": round(float(np.quantile(tv_draws, 0.9)), 4),
                     "units_per_30d": round(ds.per_30d(len(lines_by_pid.get(pid, []))), 2),
                     "unit_price_eur": round(ds.price(pid), 2),
                     "basis": "body_inputs", "prior_sessions": PRIOR_SESSIONS},
        ))

    # ---- regions, pooled over products, on a common size scale
    sizes = sorted({s for c in curves.values() for s in c["_sizes"]}, key=lambda x: SIZE_INDEX.get(x, 99))
    if len(sizes) < 2:
        return out, readiness(ds, settings)
    si = {s: i for i, s in enumerate(sizes)}
    regions = sorted({s.get("country") for ss in sessions_by_pid.values() for s in ss if s.get("country")})
    cnt = defaultdict(lambda: np.zeros(len(sizes)))       # (pid, region) -> counts
    for pid, ss in sessions_by_pid.items():
        for s in ss:
            j = si.get(norm_size(s["size_recommended"]))
            if j is not None and s.get("country"):
                cnt[(pid, s["country"])][j] += 1
    pids = sorted({pid for pid, _ in cnt})
    for region in regions:
        obs = np.zeros(len(sizes)); exp = np.zeros(len(sizes)); rest_n = 0.0
        for pid in pids:
            mine = cnt.get((pid, region))
            if mine is None or mine.sum() == 0:
                continue
            rest = sum((cnt[(pid, r)] for r in regions if r != region and (pid, r) in cnt), np.zeros(len(sizes)))
            if rest.sum() < 20:
                continue
            obs += mine
            exp += mine.sum() * (rest + 0.5) / (rest + 0.5).sum()
            rest_n += rest.sum()
        n = int(obs.sum())
        if n < settings.min_sessions_curve * 3:
            continue
        e_share = exp / exp.sum()
        # The expected shares come from the rest of the brand, itself a sample: the G statistic
        # is deflated by the design effect 1 + n / n_rest (Var(o - e) = Var(o) (1 + n / n_rest)).
        # Iteration 4: NL fired in a null brand of 8 sessions a day (rest ~ 1,000 sessions).
        p = min_effect_pvalue(obs, e_share, rest_n, settings.material_tv_curve, rng)
        alpha = e_share * PRIOR_SESSIONS + obs
        post = alpha / alpha.sum()
        tv = debiased_tv(post, e_share, n, rest_n)
        draws = rng.dirichlet(alpha, 800)
        tv_draws = 0.5 * np.abs(draws - e_share).sum(1)
        conf = float((tv_draws >= settings.material_tv_curve / 2).mean())
        ratio = post / np.maximum(e_share, 1e-6)
        per_product = {}
        for pid, c in curves.items():
            if c["_stock_shares"] is None and c["basis"] != "body_inputs":
                continue
            base = np.array([c["_rec"][c["_sizes"].index(s)] if s in c["_sizes"] else 0.0 for s in sizes])
            adj = base * ratio
            if adj.sum() > 0:
                per_product[pid] = {s: round(float(v), 4) for s, v in zip(sizes, adj / adj.sum()) if v > 0}
        units = sum(1 for l in ds.web_lines if l.get("country") == region)
        out.append(Finding(
            kind="size_curve", subject_type="region", subject_id=region, p_value=p,
            material=tv >= settings.material_tv_curve, confidence=conf, evidence_n=n, direction="reallocate",
            metrics={"region": region, "sizes": sizes,
                     "expected_shares": [round(float(x), 4) for x in e_share],
                     "demand_shares": [round(float(x), 4) for x in obs / n],
                     "recommended_buy_share": [round(float(x), 4) for x in post],
                     "size_ratio": [round(float(x), 4) for x in ratio],
                     "tv_distance": round(tv, 4),
                     "tv_q10": round(float(np.quantile(tv_draws, 0.1)), 4),
                     "tv_q90": round(float(np.quantile(tv_draws, 0.9)), 4),
                     "units_per_30d": round(ds.per_30d(units), 2),
                     "unit_price_eur": round(float(np.mean([ds.price(p) for p in pids])) if pids else 0.0, 2),
                     "per_product_curves": per_product, "basis": "body_inputs, pooled over products",
                     "prior_sessions": PRIOR_SESSIONS},
        ))
    return out, readiness(ds, settings)


def readiness(ds: Dataset, settings: Settings) -> list[Readiness]:
    """Size checks in the busiest region, or on the busiest product (cheap counts only)."""
    by_pid: dict = {}; by_reg: dict = {}
    for s in ds.sessions:
        if s.get("size_recommended") and s.get("product_id"):
            by_pid[s["product_id"]] = by_pid.get(s["product_id"], 0) + 1
            if s.get("country"):
                by_reg[s["country"]] = by_reg.get(s["country"], 0) + 1
    have = max(list(by_pid.values()) + list(by_reg.values()) + [0])
    return [Readiness("size_curve", have, settings.min_sessions_curve, "size_checks",
                      "size checks in the busiest region (or on one product)")]
