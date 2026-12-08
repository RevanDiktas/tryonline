"""Run every signal, then decide which candidates the data supports.

A candidate is emitted only when ALL hold:
  1. it was tested (enough evidence to run the test at all: the per-signal minimums),
  2. its Benjamini-Hochberg q-value over EVERY test in this run is <= Settings.fdr_q,
  3. its shrunk effect clears the materiality bar (and any signal-specific condition).
"""
from __future__ import annotations

import logging
from typing import Optional

import numpy as np

from app.services.intelligence.config import DEFAULT_SETTINGS, Settings
from app.services.intelligence.data import Dataset
from app.services.intelligence.signals import (
    bracketing, fit, funnel, lost_demand, return_hotspot, segments, size_curve, style_shift,
)
from app.services.intelligence.signals.base import Finding, Readiness
from app.services.intelligence.stats import hierarchical_fdr

logger = logging.getLogger(__name__)

KINDS = ["size_curve", "fit_drift", "chart_mismatch", "return_hotspot", "bracketing", "lost_demand",
         "segment", "funnel_leak", "style_shift"]


def run_signals(ds: Dataset, settings: Settings = DEFAULT_SETTINGS, seed: int = 0,
                only: Optional[set] = None) -> tuple[list[Finding], list[Readiness], dict]:
    rng = np.random.default_rng(seed)
    candidates: list[Finding] = []
    readiness: list[Readiness] = []
    errors: dict[str, str] = {}
    steps = [
        ("size_curve", lambda: size_curve.detect(ds, settings, rng)),
        ("fit", lambda: fit.detect(ds, settings)),
        ("return_hotspot", lambda: return_hotspot.detect(ds, settings)),
        ("bracketing", lambda: bracketing.detect(ds, settings)),
        ("lost_demand", lambda: lost_demand.detect(ds, settings)),
        ("segment", lambda: segments.detect(ds, settings)),
        ("funnel_leak", lambda: funnel.detect(ds, settings)),
        ("style_shift", lambda: style_shift.detect(ds, settings)),
    ]
    for name, fn in steps:
        if only and name not in only:
            continue
        try:
            found, ready = fn()
            candidates += found
            readiness += ready
        except Exception as exc:     # one broken signal must not sink the run; it is reported
            logger.exception("intelligence: signal %s failed", name)
            errors[name] = f"{type(exc).__name__}: {exc}"
    tested = [f for f in candidates if f.p_value is not None]
    # FDR over every test in the run, two-stage (stats.hierarchical_fdr): families first, then
    # tests inside the selected families. Iteration 1 used one flat BH: dozens of near-zero
    # size-curve p-values relaxed the cut-off for fit_drift to p ~ 1e-3; iteration 2 added a
    # per-kind BH on top, which drowned one-test families (a sold-out size, p = 0.006) under a
    # thousand unrelated tests.
    rej, adj = hierarchical_fdr([f.p_value for f in tested], [f.family for f in tested], settings.fdr_q)
    for f, r, a in zip(tested, rej, adj):
        f.q_value = float(a)
        f.metrics["fdr_family"] = f.family
        if not r:
            f.reject_reason = f.reject_reason or "not significant after FDR"
        elif not f.material:
            f.reject_reason = f.reject_reason or "too small to act on"
        else:
            f.emitted = True
    return candidates, readiness, errors
