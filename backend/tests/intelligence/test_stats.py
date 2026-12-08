"""The statistical core against scipy and against its own null."""
import numpy as np
from scipy import stats as st

from app.services.intelligence.stats import (
    betabinom_pvalue, bh_qvalues, family_counts, hierarchical_fdr, rate_test, rho_mom, wilson,
)


def test_wilson_contains_truth_and_bounds():
    lo, hi = wilson(5, 50)
    assert 0 < lo < 0.1 < hi < 0.25
    assert wilson(0, 0) == (0.0, 1.0)


def test_betabinom_matches_scipy():
    for x, n, p, r in [(30, 100, 0.2, 0.01), (5, 200, 0.05, 0.0), (15, 200, 0.05, 0.002), (3, 50, 0.1, 0.05)]:
        if r:
            k = 1 / r - 1
            ref = st.betabinom.sf(x - 1, n, p * k, (1 - p) * k)
        else:
            ref = st.binom.sf(x - 1, n, p)
        assert abs(betabinom_pvalue(x, n, p, r) - ref) < 1e-9


def test_bh_matches_definition():
    p = [0.001, 0.008, 0.039, 0.041, 0.042, 0.06, 0.074, 0.205]
    q = bh_qvalues(p)
    assert np.all(np.diff(q[np.argsort(p)]) >= -1e-12)
    assert abs(q[0] - 0.008) < 1e-9 and (q <= 0.05).sum() == 2


def test_hierarchical_fdr_lone_family_not_drowned():
    rng = np.random.default_rng(0)
    p = list(rng.uniform(size=1000)) + [0.004]
    fam = ["noise"] * 1000 + ["lone"]
    rej, adj = hierarchical_fdr(p, fam, 0.05)
    assert rej[-1] and rej[:-1].sum() == 0
    flat = bh_qvalues(p)
    assert flat[-1] > 0.05          # a flat BH would have drowned it


def test_rho_mom_recovers_overdispersion():
    rng = np.random.default_rng(1)
    n = np.full(400, 200); p = np.full(400, 0.2); rho = 0.02; k = 1 / rho - 1
    x = rng.binomial(n, rng.beta(0.2 * k, 0.8 * k, 400))
    assert abs(rho_mom(x, n, p) - rho) < 0.008


def test_family_counts_is_stratified():
    # a subject sold only in a high-rate stratum is compared with that stratum
    subj = ["A"] * 100 + ["B"] * 100 + ["C"] * 100
    strata = ["hi"] * 100 + ["hi"] * 50 + ["lo"] * 50 + ["lo"] * 100
    y = np.array([1] * 40 + [0] * 60 + [1] * 20 + [0] * 30 + [1] * 5 + [0] * 45 + [1] * 10 + [0] * 90, float)
    c = family_counts(subj, strata, y)
    # A is judged against "hi" (B's 20/50), shrunk with 20 pseudo-rows toward the rest's overall
    # 35/200: (20 + 20 * 0.175) / 70 = 0.3357; the brand-wide rate would be 75/300 = 0.25
    assert abs(c["A"]["expected"] / 100 - (20 + 20 * 0.175) / 70) < 1e-9


def test_rate_test_null_is_calibrated():
    rng = np.random.default_rng(2)
    ps = [rate_test(int(rng.binomial(300, 0.15)), 300, 45.0, 0.0, "greater", 0.04, 0.25, 10, 100).p_value
          for _ in range(3000)]
    assert np.mean(np.array(ps) < 0.05) <= 0.06


def test_small_n_shrinks_to_baseline():
    r = rate_test(4, 8, 8 * 0.1, 0.0, "greater", 0.04, 0.25, 10, 100)
    assert r.rate == 0.5 and r.rate_shrunk < 0.35 and r.confidence < 0.9
