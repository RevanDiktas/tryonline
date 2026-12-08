"""
The statistics every signal shares.

A "family" is a set of subjects of one kind tested for the same thing (every product's return
rate, every device's conversion). For each subject we know n trials, x events, and e, the
events EXPECTED if the subject behaved like everyone else in the same strata:

    e_i = sum over strata s of  n_is * r_rest_s

where r_rest_s is the rate of the rows NOT in subject i in stratum s. Comparing x to e rather
than to one brand-wide rate is what stops Simpson's paradox: a product sold mostly in a
high-return region is compared with that region, not with the brand.

Null model: products, sizes and segments differ a little for reasons nobody can act on, so
the null is beta-binomial, not binomial. Its over-dispersion rho (intra-class correlation)
is estimated by method of moments from the OTHER subjects in the family (leave-one-out), so
an outlier cannot widen its own null. The same rho gives the empirical-Bayes prior: the
subject's rate is shrunk toward its expected rate with a prior worth 1/rho - 1 observations
(bounded, see Settings.prior_n_*).

Every test's p-value goes into one Benjamini-Hochberg pass per run (engine.py).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional, Sequence

import numpy as np
from scipy import stats as st
from scipy.special import bdtr, bdtrc, betainc, betaincinv, betaln, gammaln


def wilson(x: float, n: float, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval for a binomial proportion."""
    if n <= 0:
        return (0.0, 1.0)
    p = x / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def bh_qvalues(pvals: Sequence[float]) -> np.ndarray:
    """Benjamini-Hochberg adjusted p-values (q-values). Reject where q <= level."""
    p = np.asarray(pvals, dtype=float)
    m = len(p)
    if m == 0:
        return p
    order = np.argsort(p)
    ranked = p[order] * m / (np.arange(m) + 1)
    q = np.minimum.accumulate(ranked[::-1])[::-1]
    out = np.empty(m)
    out[order] = np.clip(q, 0, 1)
    return out


def rho_mom(x: np.ndarray, n: np.ndarray, p: np.ndarray) -> float:
    """Method-of-moments intra-class correlation for beta-binomial counts with known means p.
    Var(x) = n p (1-p) [1 + (n-1) rho]. Returns 0 when there is no excess variance."""
    x = np.asarray(x, float); n = np.asarray(n, float); p = np.clip(np.asarray(p, float), 1e-6, 1 - 1e-6)
    ok = n > 1
    if ok.sum() < 3:
        return 0.0
    x, n, p = x[ok], n[ok], p[ok]
    v = n * p * (1 - p)
    num = np.sum((x - n * p) ** 2 - v)
    den = np.sum(v * (n - 1))
    if den <= 0:
        return 0.0
    return float(np.clip(num / den, 0.0, 0.5))


def rho_loo(x: np.ndarray, n: np.ndarray, p: np.ndarray, min_others: int = 6) -> np.ndarray:
    """rho for each subject estimated from the others only. Families too small to estimate
    over-dispersion (< min_others other subjects) get rho = 0 (binomial null); for those the
    materiality bar and the stratified baseline carry the protection."""
    x = np.asarray(x, float); n = np.asarray(n, float); p = np.clip(np.asarray(p, float), 1e-6, 1 - 1e-6)
    k = len(x)
    out = np.zeros(k)
    if k - 1 < min_others:
        return out
    v = n * p * (1 - p)
    num_terms = np.where(n > 1, (x - n * p) ** 2 - v, 0.0)
    den_terms = np.where(n > 1, v * (n - 1), 0.0)
    # No trimming: dropping the largest contribution among the others (tried in iteration 1)
    # under-estimates real between-product spread and let natural high-return products through.
    tn, td = num_terms.sum(), den_terms.sum()
    for i in range(k):
        den = td - den_terms[i]
        out[i] = float(np.clip((tn - num_terms[i]) / den, 0.0, 0.5)) if den > 0 else 0.0
    return out


def _betabinom_tail(x: int, n: int, a: float, b: float, upper: bool) -> float:
    """P(X >= x) (upper) or P(X <= x) for a beta-binomial, summed in log space (fast, exact)."""
    k = np.arange(x, n + 1) if upper else np.arange(0, x + 1)
    if len(k) == 0:
        return 0.0 if upper else 1.0
    lp = (gammaln(n + 1) - gammaln(k + 1) - gammaln(n - k + 1)
          + betaln(k + a, n - k + b) - betaln(a, b))
    m = lp.max()
    return float(min(1.0, np.exp(m) * np.exp(lp - m).sum()))


def betabinom_pvalue(x: int, n: int, p0: float, rho: float, alternative: str = "greater") -> float:
    """One-sided p-value of x events in n trials under a beta-binomial with mean p0 and
    intra-class correlation rho (binomial when rho == 0)."""
    p0 = float(np.clip(p0, 1e-6, 1 - 1e-6))
    if n <= 0:
        return 1.0
    if rho <= 1e-9:
        if alternative == "greater":
            return float(bdtrc(x - 1, n, p0)) if x > 0 else 1.0
        return float(bdtr(x, n, p0))
    kappa = 1.0 / rho - 1.0
    a, b = p0 * kappa, (1 - p0) * kappa
    if alternative == "greater":
        return _betabinom_tail(int(x), int(n), a, b, True) if x > 0 else 1.0
    return _betabinom_tail(int(x), int(n), a, b, False)


@dataclass
class RateResult:
    """One subject's test against its stratified expectation."""
    n: int
    x: int
    expected: float
    p0: float            # expected rate (e / n)
    rate: float          # raw x / n
    rate_shrunk: float   # posterior mean
    ci: tuple[float, float]   # 95% posterior interval
    ci80: tuple[float, float]  # 80% posterior interval (impact ranges)
    rho: float
    prior_n: float
    p_value: float
    confidence: float    # posterior P(effect >= half the material effect, in the tested direction)
    material: bool       # posterior mean clears the full material effect
    effect_abs: float    # rate_shrunk - p0
    effect_rel: float    # rate_shrunk / p0 - 1

    def as_metrics(self) -> dict:
        return {
            "n": self.n, "events": self.x, "expected_events": round(self.expected, 3),
            "baseline_rate": round(self.p0, 4), "rate": round(self.rate, 4),
            "rate_shrunk": round(self.rate_shrunk, 4),
            "ci95": [round(self.ci[0], 4), round(self.ci[1], 4)],
            "ci80": [round(self.ci80[0], 4), round(self.ci80[1], 4)],
            "lift_abs": round(self.effect_abs, 4), "lift_rel": round(self.effect_rel, 4),
            "rho": round(self.rho, 5), "prior_n": round(self.prior_n, 1),
            "p_value": self.p_value,
        }


def rate_test(
    x: int, n: int, expected: float, rho: float,
    alternative: str, abs_min: float, rel_min: float,
    prior_n_min: float, prior_n_max: float, prior_n: Optional[float] = None,
) -> RateResult:
    """prior_n: strength of the shrinkage prior. Default from rho (a family that shows no spread
    shrinks hard). Single comparisons with no family to learn spread from pass prior_n_min:
    rho = 0 there means "unknown", not "homogeneous" (iteration 2: a sold-out size losing 60%
    of its buyers was shrunk below the materiality bar by a 100-session prior)."""
    p0 = float(np.clip(expected / n if n else 0.0, 1e-4, 1 - 1e-4))
    pval = betabinom_pvalue(int(x), int(n), p0, rho, alternative)
    if prior_n is None:
        prior_n = float(np.clip((1.0 / rho - 1.0) if rho > 1e-9 else prior_n_max, prior_n_min, prior_n_max))
    a = p0 * prior_n + x
    b = (1 - p0) * prior_n + (n - x)
    mean = a / (a + b)
    ci = (float(betaincinv(a, b, 0.025)), float(betaincinv(a, b, 0.975)))
    ci80 = (float(betaincinv(a, b, 0.10)), float(betaincinv(a, b, 0.90)))
    delta = max(abs_min, rel_min * p0)
    if alternative == "greater":
        material = mean - p0 >= delta
        conf = float(1.0 - betainc(a, b, min(p0 + delta / 2, 0.9999)))
    else:
        delta = max(min(abs_min, p0 * 0.5), rel_min * p0)   # a drop cannot exceed the rate itself
        material = p0 - mean >= delta
        conf = float(betainc(a, b, max(p0 - delta / 2, 1e-4)))
    return RateResult(
        n=int(n), x=int(x), expected=float(expected), p0=p0, rate=x / n if n else 0.0,
        rate_shrunk=float(mean), ci=ci, ci80=ci80, rho=float(rho), prior_n=prior_n, p_value=pval,
        confidence=conf, material=bool(material),
        effect_abs=float(mean - p0), effect_rel=float(mean / p0 - 1.0),
    )


def _codes(values: Sequence) -> tuple[np.ndarray, list]:
    uniq: dict = {}
    codes = np.empty(len(values), dtype=np.int64)
    for i, v in enumerate(values):
        c = uniq.get(v)
        if c is None:
            c = uniq[v] = len(uniq)
        codes[i] = c
    return codes, list(uniq.keys())


def family_counts(
    subjects: Sequence, strata: Sequence, y: np.ndarray, shrink_m: float = 20.0,
) -> dict:
    """Per subject: n, x and the expected events from the REST of the family in the same
    strata. Rows whose subject is None are part of the rest but never tested. A stratum rate
    with little rest data is shrunk toward the subject's overall rest rate (shrink_m rows)."""
    y = np.asarray(y, float)
    s_codes, s_keys = _codes(list(subjects))
    t_codes, t_keys = _codes(list(strata))
    S, T = len(s_keys), len(t_keys)
    if len(y) == 0:
        return {}
    cell = s_codes * T + t_codes
    n_cell = np.bincount(cell, minlength=S * T).reshape(S, T).astype(float)
    x_cell = np.bincount(cell, weights=y, minlength=S * T).reshape(S, T)
    n_t = n_cell.sum(0); x_t = x_cell.sum(0)
    out = {}
    for si, key in enumerate(s_keys):
        if key is None:
            continue
        n_rest_t = n_t - n_cell[si]; x_rest_t = x_t - x_cell[si]
        n_rest = n_rest_t.sum()
        if n_rest <= 0:
            continue
        r_rest = x_rest_t.sum() / n_rest
        r_t = (x_rest_t + shrink_m * r_rest) / (n_rest_t + shrink_m)
        n_i = n_cell[si].sum()
        # Sampling variance of the expectation itself: the rest is a sample too. Ignoring it
        # made small families (2-4 devices / sources / regions, where the rest is about as
        # big as the subject) reject 10-30x too often under the null (iteration 3 calibration).
        var_e = float((n_cell[si] ** 2 * r_t * (1 - r_t) / (n_rest_t + shrink_m)).sum())
        out[key] = {
            "n": int(n_i), "x": int(round(x_cell[si].sum())),
            "expected": float((n_cell[si] * r_t).sum()),
            "rest_rate": float(r_rest), "var_expected": var_e,
        }
    return out


def row_expected(subjects: Sequence, strata: Sequence, y: np.ndarray, shrink_m: float = 20.0) -> np.ndarray:
    """Per row: the expected rate family_counts uses for that row's subject (the rest of the
    family in the row's stratum, shrunk toward the rest's overall rate). Rows with no subject get
    their stratum's overall rate. Sums of these over a subject's rows equal its `expected`."""
    y = np.asarray(y, float)
    s_codes, s_keys = _codes(list(subjects))
    t_codes, _ = _codes(list(strata))
    S, T = len(s_keys), int(t_codes.max()) + 1 if len(t_codes) else 0
    if len(y) == 0:
        return y
    cell = s_codes * T + t_codes
    n_cell = np.bincount(cell, minlength=S * T).reshape(S, T).astype(float)
    x_cell = np.bincount(cell, weights=y, minlength=S * T).reshape(S, T)
    n_t, x_t = n_cell.sum(0), x_cell.sum(0)
    n_rest_t = n_t[None, :] - n_cell
    x_rest_t = x_t[None, :] - x_cell
    n_rest = n_rest_t.sum(1, keepdims=True)
    r_rest = np.where(n_rest > 0, x_rest_t.sum(1, keepdims=True) / np.maximum(n_rest, 1), y.mean())
    r = (x_rest_t + shrink_m * r_rest) / (n_rest_t + shrink_m)
    return r[s_codes, t_codes]


def rho_with_baseline(rho: float, n: float, p0: float, var_e: float) -> float:
    """Fold the baseline's sampling variance into the beta-binomial's over-dispersion, so the
    exact test sees Var(x - e) = Var(x) + Var(e)."""
    if n <= 1 or var_e <= 0:
        return rho
    base = n * p0 * (1 - p0)
    if base <= 0:
        return rho
    return float(min(0.9, rho + var_e / (base * (n - 1))))


def run_family(
    counts: dict, alternative: str, settings, min_n: int, min_expected: float = 0.0,
    abs_min: Optional[float] = None, rel_min: Optional[float] = None,
) -> dict:
    """Run rate_test on every subject in `counts` with enough evidence; rho is leave-one-out
    over all subjects with n >= min_n."""
    keys = [k for k, c in counts.items() if c["n"] >= min_n and c["expected"] >= min_expected]
    if not keys:
        return {}
    x = np.array([counts[k]["x"] for k in keys], float)
    n = np.array([counts[k]["n"] for k in keys], float)
    p = np.array([counts[k]["expected"] / counts[k]["n"] for k in keys], float)
    rhos = rho_loo(x, n, p)
    small_family = len(keys) - 1 < 6       # too few peers to learn the spread from
    out = {}
    for i, k in enumerate(keys):
        rho_i = rho_with_baseline(float(rhos[i]), n[i], float(np.clip(p[i], 1e-4, 1 - 1e-4)),
                                  counts[k].get("var_expected", 0.0))
        out[k] = rate_test(
            int(x[i]), int(n[i]), counts[k]["expected"], rho_i, alternative,
            settings.material_abs_rate if abs_min is None else abs_min,
            settings.material_rel_rate if rel_min is None else rel_min,
            settings.prior_n_min, settings.prior_n_max,
            prior_n=settings.prior_n_min if small_family else None,
        )
    return out


def hierarchical_fdr(pvals: Sequence[float], families: Sequence[str], q: float) -> tuple[np.ndarray, np.ndarray]:
    """Two-stage FDR over every test in a run (Benjamini & Bogomolov 2014).
    Stage 1: each family's Simes p-value; BH across families at q selects R of m families.
    Stage 2: BH inside each selected family at q * R / m.
    Controls the expected average FDR over the selected families, so a signal with many weak
    tests (144 product sizes) cannot borrow from one with a few strong ones, and a family with
    a single test (one sold-out size) is not drowned by a thousand unrelated tests.
    Returns (reject mask, adjusted q per test = within-family BH q scaled by m / R; 1.0 when
    the family is not selected)."""
    p = np.asarray(pvals, float)
    fams = list(dict.fromkeys(families))
    m = len(fams)
    rej = np.zeros(len(p), bool)
    adj = np.ones(len(p))
    if m == 0:
        return rej, adj
    idx = {f: [i for i, ff in enumerate(families) if ff == f] for f in fams}
    simes = []
    for f in fams:
        ps = np.sort(p[idx[f]])
        simes.append(float(np.min(ps * len(ps) / (np.arange(len(ps)) + 1))))
    fq = bh_qvalues(simes)
    selected = [f for f, qq in zip(fams, fq) if qq <= q]
    R = len(selected)
    for f, qq in zip(fams, fq):
        within = bh_qvalues(p[idx[f]])
        scale = m / max(R, 1)
        for j, i in enumerate(idx[f]):
            adj[i] = float(min(1.0, max(within[j] * scale, qq)))
            rej[i] = f in selected and within[j] <= q * R / m
    return rej, adj


def total_variation(a: Sequence[float], b: Sequence[float]) -> float:
    a = np.asarray(a, float); b = np.asarray(b, float)
    return float(0.5 * np.abs(a - b).sum())


def g_test(counts: Sequence[float], probs: Sequence[float], scale: float = 1.0) -> float:
    """Multinomial goodness of fit (G-test) p-value of counts against probs; `scale` > 1
    deflates G when the probs are themselves estimated (design effect)."""
    c = np.asarray(counts, float)
    p = np.asarray(probs, float)
    p = (p + 1e-3) / (p + 1e-3).sum()
    n = c.sum()
    if n <= 0 or len(c) < 2:
        return 1.0
    e = n * p
    with np.errstate(divide="ignore", invalid="ignore"):
        g = 2 * np.nansum(np.where(c > 0, c * np.log(c / e), 0.0))
    return float(st.chi2.sf(g / max(scale, 1.0), len(c) - 1))


def two_prop_pvalue(x1: float, n1: float, x2: float, n2: float) -> float:
    """Two-sided two-proportion z-test p-value."""
    if n1 <= 0 or n2 <= 0:
        return 1.0
    p = (x1 + x2) / (n1 + n2)
    se = math.sqrt(max(p * (1 - p) * (1 / n1 + 1 / n2), 1e-12))
    z = (x1 / n1 - x2 / n2) / se
    return float(2 * st.norm.sf(abs(z)))
