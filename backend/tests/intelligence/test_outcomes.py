"""Outcome measurement is difference-in-differences; a season or a launch must not fool it."""
import numpy as np
import pytest

from app.services.intelligence.outcomes import measure
from app.services.intelligence.synthetic import generate_outcome_world


def _did(confound, effect, seeds=10):
    out = []
    for s in range(seeds):
        ds, action = generate_outcome_world(seed=s, effect=effect, confound=confound)
        out.append(measure(action, ds))
    return out


@pytest.mark.parametrize("confound", ["none", "seasonal", "launch"])
def test_did_recovers_a_real_effect(confound):
    rows = _did(confound, -0.10)
    deltas = np.array([r["delta"] for r in rows])
    assert abs(deltas.mean() - (-0.10)) < 0.03, deltas
    assert sum(r["realised_eur"] > 0 for r in rows) >= 9


def test_seasonal_swing_fools_pre_post_but_not_did():
    """Returns rise 8 points for every product after the decision; the action cut 4 points.
    Before/after says the action made things WORSE; DiD says -4 points."""
    rows = _did("seasonal", -0.04)
    naive = np.array([float(r["notes"].split("naive_pre_post=")[1].split()[0]) for r in rows])
    did = np.array([r["delta"] for r in rows])
    assert naive.mean() > 0.02              # pre/post: returns went up
    assert abs(did.mean() + 0.04) < 0.025   # DiD: the action's own effect


def test_launch_does_not_move_the_control():
    """Eight high-return products launch after the decision; a brand-average control would
    rise and flatter the action. The fixed panel ignores them."""
    rows = _did("launch", 0.0)
    did = np.array([r["delta"] for r in rows])
    assert abs(did.mean()) < 0.02
    assert sum("did:positive" in r["notes"] for r in rows) <= 2


def test_no_effect_is_not_called_positive():
    rows = _did("seasonal", 0.0)
    assert sum("did:positive" in r["notes"] for r in rows) <= 2


def test_unmeasurable_and_too_early():
    ds, action = generate_outcome_world(seed=0)
    a = dict(action, action_type="adjust_size_curve")
    assert measure(a, ds)["metric"] == "not_measurable"
    late = dict(action, decided_at=ds.window_end)
    assert measure(late, ds) is None
