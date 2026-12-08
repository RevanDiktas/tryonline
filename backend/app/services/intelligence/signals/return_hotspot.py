"""
return_hotspot: products, product sizes and regions that come back more than comparable ones.

  product   vs other products in the same region       (strata: country)
  variant   vs the same size of other products, region  (strata: size x country)
  region    vs other regions selling the same products  (strata: product)

Stratifying is what stops Simpson's paradox: a product sold mostly where everything comes back
more is compared with that place, not with the brand average.
"""
from __future__ import annotations

from collections import defaultdict

import numpy as np

from app.services.intelligence.config import Settings
from app.services.intelligence.data import Dataset, SIZE_REASONS
from app.services.intelligence.signals.base import Finding, Readiness, line_key, returned
from app.services.intelligence.stats import family_counts, row_expected, run_family


def _avg_price(ds: Dataset, lines: list[dict]) -> float:
    prices = [p for p in (ds.price(l["product_id"]) for l in lines) if p > 0]
    return round(float(np.mean(prices)), 2) if prices else 0.0


def detect(ds: Dataset, settings: Settings) -> tuple[list[Finding], list[Readiness]]:
    lines = ds.mature_lines(settings.return_maturity_days)
    out: list[Finding] = []
    if not lines:
        return out, readiness(ds, settings)
    y = np.array([returned(l) for l in lines], float)
    country = [l.get("country") or "?" for l in lines]
    products = [l["product_id"] for l in lines]
    variants = [f"{l['product_id']}:{l['size_bought']}" if l.get("size_bought") else None for l in lines]
    size_country = [f"{l.get('size_bought')}|{c}" for l, c in zip(lines, country)]
    by_pid = defaultdict(list)
    for l in lines:
        by_pid[l["product_id"]].append(l)

    def reasons(sel: list[dict]) -> dict:
        r = defaultdict(int)
        for l in sel:
            if returned(l):
                r[l.get("return_reason") or "UNKNOWN"] += 1
        return dict(r)

    families = [
        ("product", products, country),
        ("variant", variants, size_country),
        ("region", [c if c != "?" else None for c in country], products),
    ]
    for subject_type, subjects, strata in families:
        tests = run_family(family_counts(subjects, strata, y), "greater", settings,
                           settings.min_lines_return, settings.min_expected_returns)
        exp = row_expected(subjects, strata, y)
        obs: dict = {}
        for i, (subj, l) in enumerate(zip(subjects, lines)):
            if subj is not None:
                obs.setdefault(subj, {})[line_key(l)] = (float(y[i]), float(exp[i]))
        for key, r in tests.items():
            if subject_type == "region":
                sel = [l for l in lines if l.get("country") == key]
                pid = None
            elif subject_type == "variant":
                pid, size = key.split(":", 1)
                sel = [l for l in by_pid[pid] if l.get("size_bought") == size]
            else:
                pid, sel = key, by_pid[key]
            rs = reasons(sel)
            n_ret = sum(rs.values()) or 1
            m = r.as_metrics()
            m.update({"level": subject_type, "reasons": rs,
                      "size_reason_share": round(sum(v for k, v in rs.items() if k in SIZE_REASONS) / n_ret, 4),
                      "lines_per_30d": round(ds.per_30d(len(sel)), 2),
                      # mean over PRICED lines only: an unpriced line is unknown, not €0 (review I6)
                      "avg_unit_price_eur": _avg_price(ds, sel)})
            out.append(Finding(kind="return_hotspot", subject_type=subject_type, subject_id=key, product_id=pid,
                               metrics=m, evidence_n=r.n, confidence=r.confidence, p_value=r.p_value,
                               material=r.material, direction="high",
                               internal={"line_ids": set(obs.get(key, {})), "line_obs": obs.get(key, {})}))
    return out, readiness(ds, settings)


def readiness(ds: Dataset, settings: Settings) -> list[Readiness]:
    c: dict = {}
    for l in ds.mature_lines(settings.return_maturity_days):
        c[l["product_id"]] = c.get(l["product_id"], 0) + 1
    return [Readiness("return_hotspot", max(c.values(), default=0), settings.min_lines_return, "orders",
                      "web order lines older than the return window, on one product")]
