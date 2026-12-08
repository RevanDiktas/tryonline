"""Models on time splits across seeds: a promoted model beats the best baseline on the
held-out later window and is calibrated; nothing is promoted on noise it cannot use."""
import os

import numpy as np
import pytest

from backtest import backtest, table

SEEDS = int(os.environ.get("INTEL_BACKTEST_SEEDS", "6"))


@pytest.fixture(scope="module")
def rows():
    return table(backtest(SEEDS))


def test_promoted_models_beat_baseline_and_are_calibrated(rows):
    for r in rows:
        for name in r["promoted"]:
            sfx = "gbm" if name.endswith("gbm") else "mlp"
            assert r[f"ll_{sfx}"] < r["ll_ps"] and r[f"brier_{sfx}"] < r["brier_ps"]
            assert r[f"ece_{sfx}"] <= 0.03


def test_gbm_learns_planted_fit_structure(rows):
    planted = [r for r in rows if r["scenario"] == "all"]
    assert np.mean([r["auc_gbm"] for r in planted]) > np.mean([r["auc_ps"] for r in planted]) + 0.05
    assert sum("return_risk_gbm" in r["promoted"] for r in planted) >= len(planted) - 1


def test_size_demand_beats_naive(rows):
    assert np.mean([r["sd_promoted"] for r in rows]) >= 0.8


def test_segments_are_stable(rows):
    assert np.mean([r["ari"] for r in rows]) >= 0.75
