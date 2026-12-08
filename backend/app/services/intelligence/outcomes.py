"""
What an accepted action actually did: difference-in-differences, never plain before/after.

    delta = (treated_after - treated_before) - (control_after - control_before)

Windows (review #21a): "after" is the outcome window from the decision; "before" is the same
length ending where the DETECTION window began. The engine picked the subject because it looked
bad inside the detection window, so a "before" inside that window is selected on noise and
regression to the mean would read as success.

Scope (review #21b, c): the treated group is everything the action changes, the control is
outside it:
  fix_size_chart          the chart covers the product's whole category -> treated = category,
                          control = other categories (a same-category control is contaminated)
  add_fit_note / review   treated = the product (and size), control = other products, same
                          category when there are any
  restock_size            treated = sessions that wanted THAT size of the product, control = the
                          same size on other products (a restocked M does not change S)
  fix_funnel              treated = the device / source, control = the others
Control products must be sold in both windows (a fixed panel: launches cannot move it).

Each row: metric, baseline, observed, delta, realised_eur (point), realised_eur_low (the 80%
bound on the conservative side), verdict positive | negative | inconclusive (positive only when
the 80% interval of delta excludes zero in the good direction AND realised_eur_low > 0).
Only verdict=positive counts as "saved", at realised_eur_low (review #16).
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Optional

from app.services.intelligence.config import DEFAULT_COSTS, DEFAULT_SETTINGS, Costs, Settings
from app.services.intelligence.data import Dataset, norm_size, parse_ts
from app.services.intelligence.signals.base import returned, size_returned

Z80 = 1.2816

RETURN_ACTIONS = {"add_fit_note": "size_return_rate", "fix_size_chart": "size_return_rate",
                  "review_product": "return_rate", "bracketing_nudge": "return_rate"}
CONVERSION_ACTIONS = {"restock_size": "conversion", "fix_funnel": "conversion"}


def _rate(rows: list, y) -> tuple[float, int]:
    n = len(rows)
    return (sum(y(r) for r in rows) / n if n else math.nan), n


def windows(action: dict, settings: Settings) -> Optional[tuple[datetime, datetime, datetime]]:
    """(t0, pre_start, pre_end): the before-window ends where detection began."""
    t0 = parse_ts(action.get("executed_at")) or parse_ts(action.get("decided_at"))
    if t0 is None:
        return None
    p = action.get("payload") or {}
    det = parse_ts(p.get("detected_window_start")) or (t0 - timedelta(days=settings.window_days))
    det = min(det, t0)
    W = timedelta(days=settings.outcome_window_days)
    return t0, det - W, det


def earliest_needed(history: list[dict], settings: Settings = DEFAULT_SETTINGS) -> Optional[datetime]:
    """How far back the outcome data must reach for every accepted action's before-window."""
    starts = [w[1] for w in (windows(h, settings) for h in history if h.get("status") in ("accepted", "executed")) if w]
    return min(starts) if starts else None


def measure(action: dict, ds: Dataset, settings: Settings = DEFAULT_SETTINGS, costs: Costs = DEFAULT_COSTS,
            now: Optional[datetime] = None) -> Optional[dict]:
    """One action_outcomes row (dict) or None when it cannot be measured yet / at all."""
    if action.get("status") not in ("accepted", "executed"):
        return None
    w = windows(action, settings)
    if w is None:
        return None
    t0, pre_start, pre_end = w
    now = now or ds.window_end
    W = timedelta(days=settings.outcome_window_days)
    payload = action.get("payload") or {}
    atype = action.get("action_type")
    kind = signal_kind(action)
    pre = lambda t: pre_start <= t < pre_end

    # The metric follows what the action is about (round 3, I3), not just its type: a
    # review_product from a style shift ("buy more green") is not a return problem, and one
    # from failed add-to-carts is a conversion problem. Return noise must not mark them positive.
    if atype == "review_product" and kind == "lost_demand":
        atype = "restock_size"                       # same scope: the variant's sessions, on conversion
    unmeasurable = {
        "adjust_size_curve": "effect lands with the next production run",
        "target_segment": "group-level exposure is not logged yet, so there is no clean treated group",
    }
    if atype == "review_product" and kind == "style_shift":
        unmeasurable["review_product"] = "a buying change; it shows in sell-through next season, not in returns"
    if atype == "bracketing_nudge" and not _treated_products(payload):
        unmeasurable["bracketing_nudge"] = "a shopper-group nudge; group-level exposure is not logged yet"
    if atype in unmeasurable:
        return {"metric": "not_measurable", "baseline": None, "observed": None, "delta": None,
                "realised_eur": None, "realised_eur_low": None, "verdict": "inconclusive", "n": 0,
                "notes": f"not_measurable: {unmeasurable[atype]}"}

    if atype in RETURN_ACTIONS:
        metric = RETURN_ACTIONS[atype]
        mature_end = min(now, ds.window_end) - timedelta(days=settings.return_maturity_days)
        if mature_end - t0 < timedelta(days=settings.outcome_min_days):
            return None
        post = lambda t: t0 <= t < min(t0 + W, mature_end)
        lines = [l for l in ds.web_lines if l.get("ordered_at")]
        pids = _treated_products(payload)
        if not pids:
            return None
        cat_of = lambda p: (ds.products.get(p) or {}).get("category")
        if atype == "fix_size_chart" and cat_of(next(iter(pids))):
            cats = {cat_of(p) for p in pids}
            scope = "category"
            in_t = lambda l: cat_of(l["product_id"]) in cats
            comparable = lambda l: cat_of(l["product_id"]) not in cats
        else:
            scope = "product"
            size = payload.get("size") if atype == "add_fit_note" else None
            cats = {cat_of(p) for p in pids} - {None}
            others_same_cat = any(cat_of(l["product_id"]) in cats and l["product_id"] not in pids for l in lines)
            in_t = lambda l: l["product_id"] in pids and (size is None or l.get("size_bought") == size)
            comparable = (lambda l: l["product_id"] not in pids
                          and (not cats or not others_same_cat or cat_of(l["product_id"]) in cats))
        y = (lambda l: size_returned(l)) if metric == "size_return_rate" else returned
        panel = ({l["product_id"] for l in lines if comparable(l) and pre(l["ordered_at"])}
                 & {l["product_id"] for l in lines if comparable(l) and post(l["ordered_at"])})
        groups = {
            "t_pre": [l for l in lines if in_t(l) and pre(l["ordered_at"])],
            "t_post": [l for l in lines if in_t(l) and post(l["ordered_at"])],
            "c_pre": [l for l in lines if l["product_id"] in panel and pre(l["ordered_at"])],
            "c_post": [l for l in lines if l["product_id"] in panel and post(l["ordered_at"])],
        }
        treated_pids = {l["product_id"] for l in groups["t_post"]} or pids
        price = sum(ds.price(p) for p in treated_pids) / len(treated_pids)
        value_per_unit = costs.cost_per_return(price) if price > 0 else 0.0
        sign = -1.0          # fewer returns is good
        control_desc = f"panel of {len(panel)} products"
    elif atype in CONVERSION_ACTIONS:
        metric = "conversion"
        end = min(now, ds.window_end)
        if end - t0 < timedelta(days=settings.outcome_min_days):
            return None
        post = lambda t: t0 <= t < min(t0 + W, end)
        ss = [s for s in ds.sessions if s.get("created_at")]
        if atype == "fix_funnel":
            key = "device_class" if "device_class" in payload else "source"
            val = payload.get(key)
            scope = key
            in_t = lambda s: s.get(key) == val
            comparable = lambda s: s.get(key) != val
            price = sum(ds.price(p) for p in ds.products) / max(1, len(ds.products))
        else:
            pid, size = payload.get("product_id"), norm_size(payload.get("size"))
            scope = "variant"
            wants = lambda s: size in {norm_size(s.get("size_selected")), norm_size(s.get("size_recommended")),
                                       norm_size(s.get("sold_out_size"))}
            in_t = lambda s: s.get("product_id") == pid and wants(s)
            comparable = lambda s: s.get("product_id") != pid and wants(s)
            price = ds.price(pid)
        y = lambda s: int(bool(s.get("purchased")))
        groups = {"t_pre": [s for s in ss if in_t(s) and pre(s["created_at"])],
                  "t_post": [s for s in ss if in_t(s) and post(s["created_at"])],
                  "c_pre": [s for s in ss if comparable(s) and pre(s["created_at"])],
                  "c_post": [s for s in ss if comparable(s) and post(s["created_at"])]}
        value_per_unit = price * costs.gross_margin_rate
        sign = 1.0           # more conversion is good
        control_desc = "sessions outside the treated scope"
    else:
        return {"metric": "not_measurable", "baseline": None, "observed": None, "delta": None,
                "realised_eur": None, "realised_eur_low": None, "verdict": "inconclusive", "n": 0,
                "notes": f"not_measurable: {atype} has no outcome metric"}

    rates = {k: _rate(v, y) for k, v in groups.items()}
    if min(n for _, n in rates.values()) < 30:
        return None
    (tp, _), (tq, ntq) = rates["t_pre"], rates["t_post"]
    (cp, _), (cq, _) = rates["c_pre"], rates["c_post"]
    delta = (tq - tp) - (cq - cp)
    se = math.sqrt(sum(r * (1 - r) / max(n, 1) for r, n in rates.values()))
    lo, hi = delta - Z80 * se, delta + Z80 * se
    realised = sign * delta * ntq * value_per_unit
    realised_low = sign * (hi if sign < 0 else lo) * ntq * value_per_unit
    good = (hi < 0) if sign < 0 else (lo > 0)
    bad = (lo > 0) if sign < 0 else (hi < 0)
    verdict = "positive" if (good and realised_low > 0) else ("negative" if bad else "inconclusive")
    return {
        "metric": metric, "baseline": round(tp + (cq - cp), 6), "observed": round(tq, 6), "delta": round(delta, 6),
        "realised_eur": round(realised, 2), "realised_eur_low": round(realised_low, 2), "verdict": verdict,
        "n": int(ntq),
        "notes": (f"did:{verdict}; realised_low={realised_low:.2f}; scope={scope}; delta80=[{lo:.4f},{hi:.4f}]; "
                  f"pre={pre_start.date()}..{pre_end.date()} (before detection); control {control_desc} "
                  f"{cp:.4f} -> {cq:.4f}; naive_pre_post={tq - tp:.4f} (not used)"),
    }


def signal_kind(action: dict) -> str:
    """The signal an action came from: the middle part of its dedupe_key (action:kind:subject)."""
    parts = (action.get("dedupe_key") or "").split(":")
    return parts[1] if len(parts) > 2 else ""


def _treated_products(payload: dict) -> set:
    pids = set()
    if payload.get("product_id"):
        pids.add(payload["product_id"])
    for p in payload.get("product_ids") or []:
        if p:
            pids.add(p)
    return pids
