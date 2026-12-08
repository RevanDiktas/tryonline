"""
Emitted findings -> brand_actions: what to do, what it is worth, how sure we are.

Every number in an action is reproducible from `payload.calc` and the Costs in config.py
(tests/intelligence/test_actions.py recomputes each one). `payload.calc_text` is that formula
for "How we calculate this"; `impact_basis` is the same thing as one plain sentence.

Money (per 30 days, "estimated", interval from the finding's 80% posterior interval):
  avoided returns     excess_rate x lines_per_30d x efficacy x share_unclaimed  = returns_avoided_30d
                      x (return_handling_eur + price x gross_margin x lost_sale_on_return)
  recovered demand    lost_orders_per_30d x efficacy x price x gross_margin
  overproduction      misallocated units / 30 d x unit_cost x loss_share x efficacy
Never overstated (review 2026-12-05):
  - each order line's avoidable returns are claimed by at most ONE action, highest priority
    first (share_unclaimed); a size, its product, a body group, a region and a bracketing group
    can all sit on the same lines
  - a style shift moves at most the value's own monthly units
  - no EUR price (unit_price_eur, or a price whose currency IS EUR) = "not priced yet", €0
Settled payload keys per action_type: contract 3b.
"""
from __future__ import annotations

import math
from typing import Any, Optional

from app.services.intelligence.config import DEFAULT_COSTS, DEFAULT_SETTINGS, POWER, Costs, Settings
from app.services.intelligence.data import Dataset, SIZE_ORDER
from app.services.intelligence.signals.base import Finding, _jsonable

EXECUTABLE_TYPES = {"add_fit_note", "fix_size_chart"}   # the rest: accept = "mark as done"
TITLE_MAX = 70


def _first_upper(text: str) -> str:
    """Upper-case the first letter only. str.capitalize() lower-cases the rest, which turned
    size names into "m" / "xl" mid-sentence."""
    return text[:1].upper() + text[1:] if text else text


def _title(*candidates: str) -> str:
    """The most specific title that fits in TITLE_MAX characters. Titles are written to fit,
    never cut: the last candidate of every list is short enough on its own."""
    for c in candidates:
        if c and len(c) <= TITLE_MAX:
            return c
    return candidates[-1][:TITLE_MAX]


def _eur(v: float) -> float:
    return round(max(0.0, float(v)), 2)


def _money(v: float) -> str:
    v = max(0.0, v)
    if v >= 1000:
        return f"€{round(v, -2):,.0f}"
    if v >= 100:
        return f"€{round(v, -1):,.0f}"
    return f"€{v:,.0f}"


def _sig(x: float) -> str:
    """No false precision in brand-facing words: 142.6 -> "140", 8.3 -> "8"."""
    if x <= 0:
        return "0"
    if x < 1:
        return "less than 1"
    digits = 2 - 1 - int(math.floor(math.log10(x)))
    return f"{int(round(x, min(digits, 0))):,}"


def _pct(x: float) -> str:
    return {0.5: "half", 0.25: "a quarter", 1.0: "all"}.get(round(x, 2), f"{round(x * 100)}%")


def evidence_label(kind: str, n: int, low: float, high: float, mid: float) -> str:
    """From the power analysis (POWER[kind].need_evidence) and how wide the money interval is,
    not a fixed confidence cut-off. strong: >= 2x the evidence the power analysis asks for and
    the interval within +-50% of the estimate; good: >= the evidence and within a factor ~3;
    early otherwise (it passed the tests, but the size of the effect is still loose)."""
    spec = POWER.get(kind, {})
    need = spec.get("need_evidence", spec.get("need_n", 100))
    width = (high - low) / mid if mid > 0 else math.inf
    if n >= 2 * need and width <= 1.0:
        return "strong"
    if n >= need and width <= 2.0:
        return "good"
    return "early"


def _unit_words(unit: str, n: int) -> str:
    return {
        "orders_via_size_finder": f"{n:,} orders placed after the size finder",
        "orders_with_return_outcome": f"{n:,} orders old enough to know if they came back",
        "size_checks": f"{n:,} size checks",
        "shoppers": f"{n:,} shoppers",
        "visits": f"{n:,} visits",
    }.get(unit, f"{n:,} records")


def _per_month(x: float, what: str, plural: Optional[str] = None) -> str:
    if x < 1:
        return f"≈ less than 1 {what} a month"
    w = what if round(x) == 1 else (plural or what + "s")
    return f"≈ {_sig(x)} {w} a month"


def _neighbour(size: str, step: int) -> str:
    if size in SIZE_ORDER:
        i = SIZE_ORDER.index(size) + step
        if 0 <= i < len(SIZE_ORDER):
            return SIZE_ORDER[i]
    return "the next size up" if step > 0 else "the next size down"


def _who(f: Finding) -> str:
    sid = f.subject_id
    if f.subject_type == "product":
        return "shoppers of this item"
    if "=" in sid:
        k, v = sid.split("=", 1)
        return {"age_band": f"shoppers aged {v}", "gender": {"female": "women", "male": "men"}.get(v, "shoppers"),
                "device": f"{v} shoppers", "fit_preference": f"shoppers who like a {v} fit"}.get(k, f"{v} shoppers")
    return f"shoppers in {sid}"


def _variant_id(ds: Dataset, pid: str, size: str) -> Optional[str]:
    for l in ds.order_lines:
        if l.get("product_id") == pid and l.get("size_bought") == size and l.get("variant_id"):
            return l["variant_id"]
    return None


# ------------------------------------------------------------------------------- money

def _returns_money(f: Finding, rate_key: str, lines_30d: float, price: float, efficacy: float, costs: Costs,
                   share: float) -> dict:
    m = f.metrics
    p0 = m["baseline_rate"]
    lo80, hi80 = m["ci80"]
    excess = max(0.0, m[rate_key] - p0)
    per_return = costs.cost_per_return(price)
    k = lines_30d * efficacy * share * per_return
    ra = excess * lines_30d * efficacy * share
    calc = {"formula": "avoided_returns", "excess_rate": round(excess, 6), "lines_per_30d": lines_30d,
            "efficacy": efficacy, "share_unclaimed": round(share, 4), "unit_price_eur": price,
            "cost_per_return_eur": round(per_return, 4),
            "excess_rate_low": round(max(0.0, lo80 - p0), 6), "excess_rate_high": round(max(0.0, hi80 - p0), 6)}
    text = (f"{excess:.4f} excess return rate x {lines_30d:.2f} lines/30d x efficacy {efficacy} x unclaimed share "
            f"{share:.2f} x €{per_return:.2f} per return (handling €{costs.return_handling_eur:.0f} + "
            f"€{price:.2f} x margin {costs.gross_margin_rate} x refund share {costs.lost_sale_on_return})")
    return {"mid": ra * per_return, "low": max(0.0, lo80 - p0) * k, "high": max(0.0, hi80 - p0) * k,
            "returns_avoided": ra, "calc": calc, "calc_text": text, "price": price,
            "excess_orders": excess * lines_30d * share, "lines": lines_30d, "efficacy": efficacy,
            "per_return": per_return}


def _returns_basis(mon: dict, what: str) -> str:
    return (f"About {_sig(mon['excess_orders'])} of the {_sig(mon['lines'])} orders a month {what} come back "
            f"more than comparable ones; if {_pct(mon['efficacy'])} of those returns are avoided at "
            f"{_money(mon['per_return'])} each (handling plus margin on refunds), that's ≈ "
            f"{_money(mon['low'])}–{_money(mon['high'])} a month.")


def _demand_money(lost: float, lost_low: float, lost_high: float, price: float, e: float, costs: Costs) -> dict:
    margin = costs.gross_margin_rate
    calc = {"formula": "recovered_demand", "lost_orders_per_30d": round(lost, 4), "efficacy": e,
            "unit_price_eur": price, "gross_margin_rate": margin,
            "lost_orders_low": round(lost_low, 4), "lost_orders_high": round(lost_high, 4)}
    text = f"{lost:.2f} lost orders/30d x efficacy {e} x €{price:.2f} x margin {margin}"
    k = e * price * margin
    return {"mid": lost * k, "low": lost_low * k, "high": lost_high * k, "calc": calc, "calc_text": text,
            "price": price, "lost": lost, "efficacy": e}


def _demand_basis(mon: dict, where: str) -> str:
    return (f"About {_sig(mon['lost'])} orders a month are lost {where}; if {_pct(mon['efficacy'])} of them are "
            f"recovered at your average margin, that's ≈ {_money(mon['low'])}–{_money(mon['high'])} a month.")


def _overproduction_money(units_moved: float, low_moved: float, high_moved: float, units: float, price: float,
                          e: float, costs: Costs, measure: str, measure_val: float) -> dict:
    ucost = costs.unit_cost(price) * costs.overproduction_loss_share
    calc = {"formula": "overproduction", "units_moved_per_30d": round(units_moved, 4), "units_per_30d": units,
            measure: round(measure_val, 6), "unit_cost_eur": round(ucost, 4), "efficacy": e,
            "units_moved_low": round(low_moved, 4), "units_moved_high": round(high_moved, 4)}
    text = (f"{units_moved:.2f} misallocated units/30d ({measure} {measure_val:.3f} of {units:.2f}) x unit cost "
            f"€{ucost:.2f} x efficacy {e}")
    return {"mid": units_moved * ucost * e, "low": low_moved * ucost * e, "high": high_moved * ucost * e,
            "calc": calc, "calc_text": text, "price": price, "moved": units_moved, "units": units}


def _overproduction_basis(mon: dict) -> str:
    return (f"About {_sig(mon['moved'])} of the {_sig(mon['units'])} units sold a month are in the wrong place; "
            f"buying the right ones saves their cost, ≈ {_money(mon['low'])}–{_money(mon['high'])} a month.")


# ------------------------------------------------------------------------------- build

def build(f: Finding, ds: Dataset, costs: Costs = DEFAULT_COSTS, settings: Settings = DEFAULT_SETTINGS,
          chart_lookup=None, share: float = 1.0) -> Optional[dict]:
    """One action for one emitted finding (None when it has no action of its own). `share` is the
    part of the finding's order lines no higher-priority action has already claimed."""
    m = f.metrics
    eff = costs.efficacy
    tname = (lambda pid: ds.title(pid) if pid else "")
    power_kind = f.kind
    executable_hint = False
    human_what = ("extra order", "extra orders")

    if f.kind == "fit_drift":
        pid, size = f.subject_id.split(":", 1)
        small = f.direction == "small"
        word = "small" if small else "large"
        mon = _returns_money(f, "rate_shrunk", m["lines_per_30d"], m["unit_price_eur"], eff["add_fit_note"], costs, share)
        note = f"Size {size} runs {word}. If you are between sizes, take {_neighbour(size, 1 if small else -1)}."
        action_type = "add_fit_note"
        title = _title(f"Tell shoppers {tname(pid)} runs {word} in {size}",
                       f"Tell shoppers size {size} of this item runs {word}")
        rationale = (f"{round(m['rate'] * 100)}% of {size} orders come back too {word}, against "
                     f"{round(m['baseline_rate'] * 100)}% for {size} on your other products.")
        specific = {"product_id": pid, "size": size, "note": note, "direction": f.direction}
        what = "Adds a fit note next to the size picker on this product."
        steps = ["Open the product in Shopify admin", f"Add to the description: “{note}”",
                 "Save; we compare size returns over the next 30 days"]
        basis = _returns_basis(mon, f"in {size}")

    elif f.kind == "chart_mismatch":
        pid = f.subject_id
        small = f.direction == "small"
        word = "small" if small else "large"
        mon = _returns_money(f, "rate_shrunk", m["lines_per_30d"], m["unit_price_eur"], eff["fix_size_chart"], costs, share)
        chart = chart_lookup(pid, f.direction) if chart_lookup else None
        action_type = "fix_size_chart"
        title = _title(f"Fix the size chart for {tname(pid)}: it runs {word}", f"Fix the size chart for {tname(pid)}",
                       f"Fix this product's size chart: it runs {word}")
        rationale = (f"{round(m['rate'] * 100)}% of orders come back too {word} across {m['sizes_same_direction']} "
                     f"of {m['sizes_tested']} sizes, against {round(m['baseline_rate'] * 100)}% on comparable products.")
        specific = {"product_id": pid, "chart_id": (chart or {}).get("chart_id"), "size": (chart or {}).get("size"),
                    "field": (chart or {}).get("field", "chest"), "from_cm": (chart or {}).get("from_cm"),
                    "to_cm": (chart or {}).get("to_cm"), "changes": (chart or {}).get("changes"),
                    "shift_sizes": 1 if small else -1, "direction": f.direction}
        executable_hint = bool(chart)
        if chart:
            what = "Moves every size of this chart half a size, so the size finder recommends what fits."
            steps = ["We update the size chart in TryOn (half a size on every size)",
                     "The size finder uses it straight away",
                     "We compare size returns over the next 30 days"]
        else:
            what = "Move every size of this product's chart half a size."
            steps = ["Open the size chart in your theme (or TryOn › Size charts)",
                     f"Move every size half a size {'down' if small else 'up'}",
                     "Mark done; we compare size returns over the next 30 days"]
        basis = _returns_basis(mon, "of this product")

    elif f.kind == "return_hotspot":
        region = f.subject_type == "region"
        e = eff["target_segment" if region else "review_product"]
        mon = _returns_money(f, "rate_shrunk", m["lines_per_30d"], m["avg_unit_price_eur"], e, costs, share)
        top = max(m["reasons"], key=m["reasons"].get) if m["reasons"] else "UNKNOWN"
        top_words = top.lower().replace("_", " ")
        if region:
            action_type = "target_segment"
            title = _title(f"Show size advice first to shoppers in {f.subject_id}", "Show size advice first in this region")
            specific = {"segment_id": f"region={f.subject_id}", "region": f.subject_id}
            what = "Open the size finder by default for visitors from this country."
            steps = [f"Turn on the size finder by default for {f.subject_id}",
                     "Mark done; we compare their returns over the next 30 days"]
            basis = _returns_basis(mon, f"from {f.subject_id}")
        else:
            action_type = "review_product"
            pid = f.product_id
            size = f.subject_id.split(":", 1)[1] if f.subject_type == "variant" else None
            title = _title(f"Check why {tname(pid)}{' in ' + size if size else ''} comes back so often",
                           f"Check why {tname(pid)} comes back so often", "Check why this item comes back so often")
            specific = {"product_id": pid, "size": size}
            what = f"Check this product against its top return reason ({top_words})."
            steps = [f"Read the returns marked “{top_words}”", "Check photos, description and quality against them",
                     "Mark done; we compare returns over the next 30 days"]
            basis = _returns_basis(mon, "of this item" + (f" in {size}" if size else ""))
        rationale = (f"{round(m['rate'] * 100)}% come back, against {round(m['baseline_rate'] * 100)}% for comparable "
                     f"orders; top reason: {top_words}.")
        specific["top_reason"] = top

    elif f.kind == "segment":
        mon = _returns_money(f, "rate_shrunk", m["lines_per_30d"], m["avg_unit_price_eur"], eff["target_segment"], costs, share)
        label, short = m["label"], m.get("short_label") or m["label"]
        action_type = "target_segment"
        title = _title(f"Show fit photos and size advice to {short}", f"Show size advice to {short}",
                       "Show fit photos and size advice to this group")
        rationale = (f"{_first_upper(label)} send back {round(m['rate'] * 100)}% for reasons other than size, against "
                     f"{round(m['baseline_rate'] * 100)}% for others who bought the same item and size.")
        specific = {"segment_id": f.subject_id, "label": label, "short_label": short, "rule": m["rule"]}
        what = "Show this group fit photos and the size finder first."
        steps = ["Show fit photos (model height and size) first to this group",
                 "Mark done; we compare their returns over the next 30 days"]
        basis = _returns_basis(mon, f"from {short}")

    elif f.kind == "bracketing":
        price = m["avg_line_price_eur"]
        e = eff["bracketing_nudge"]
        orders = m["orders_per_30d"]
        p0 = m["baseline_rate"]; lo80, hi80 = m["ci80"]
        excess = max(0.0, m["rate_shrunk"] - p0)
        per_return = costs.cost_per_return(price)
        ra = excess * orders * e * share
        calc = {"formula": "avoided_returns", "excess_rate": round(excess, 6), "lines_per_30d": orders,
                "efficacy": e, "share_unclaimed": round(share, 4), "unit_price_eur": price,
                "cost_per_return_eur": round(per_return, 4), "excess_rate_low": round(max(0.0, lo80 - p0), 6),
                "excess_rate_high": round(max(0.0, hi80 - p0), 6),
                "note": "lines_per_30d = orders per 30 days; each avoided two-size order avoids one returned line"}
        k = orders * e * share * per_return
        mon = {"mid": ra * per_return, "low": max(0.0, lo80 - p0) * k, "high": max(0.0, hi80 - p0) * k,
               "returns_avoided": ra, "calc": calc, "price": price, "excess_orders": excess * orders * share,
               "lines": orders, "efficacy": e, "per_return": per_return,
               "calc_text": (f"{excess:.4f} excess two-size rate x {orders:.2f} orders/30d x efficacy {e} x unclaimed "
                             f"share {share:.2f} x €{per_return:.2f} per returned line")}
        who = _who(f)
        action_type = "bracketing_nudge"
        title = _title(f"Ask {who} to order one size, not two", "Nudge two-size orders toward one size")
        rationale = (f"{round(m['rate'] * 100)}% of their orders hold the same item in two sizes, against "
                     f"{round(p0 * 100)}% for everyone else.")
        specific = {"product_ids": [f.product_id] if f.product_id else None, "segment": f.subject_id}
        what = "Show our size advice when this group adds a second size of the same item."
        steps = ["Show “our size advice for you” when a second size is added",
                 "Mark done; we compare two-size orders over the next 30 days"]
        basis = _returns_basis(mon, f"from {who}")

    elif f.kind == "lost_demand":
        pid = f.product_id
        size = m["size"]
        price = m["unit_price_eur"]
        if m.get("mode") == "sold_out":
            e = eff["restock_size"]
            p0 = m["purchase_rate_in_stock"]
            lo80, hi80 = m["ci80"]
            scale = m["sessions_hit"] * 30 / max(m["sold_out_days"], settings.min_sold_out_days)
            mon = _demand_money(m["lost_orders_per_30d"], max(0.0, p0 - hi80) * scale, max(0.0, p0 - lo80) * scale,
                                price, e, costs)
            units = max(1, math.ceil(m["lost_orders_per_30d"] * 2))
            action_type = "restock_size"
            title = _title(f"Restock {tname(pid)} in {size}", f"Restock this item in {size}")
            rationale = (f"{m['sessions_hit']:,} shoppers whose size was {size} found it sold out; they bought "
                         f"{round(m['rate'] * 100)}% of the time, against {round(p0 * 100)}% when in stock.")
            specific = {"product_id": pid, "variant_id": _variant_id(ds, pid, size), "size": size, "units": units}
            what = f"Reorder size {size} (about two months of the demand we saw)."
            steps = [f"Reorder about {units} units of size {size}", "Mark done when it is back in stock"]
            basis = _demand_basis(mon, f"while {size} is sold out")
        else:
            e = eff["review_product"]
            lost = m["excess_failed_per_30d"] * m["purchase_after_cart"]
            mon = _demand_money(lost, lost * 0.5, lost * 1.5, price, e, costs)
            action_type = "review_product"
            title = _title(f"Check add-to-cart for {tname(pid)} in {size}", f"Check add-to-cart for size {size}")
            rationale = (f"{round(m['rate'] * 100)}% of add-to-carts fail on this size, against "
                         f"{round(m['baseline_rate'] * 100)}%.")
            specific = {"product_id": pid, "size": size}
            what = "Check this size's inventory and variant settings."
            steps = ["Open the variant in Shopify admin", "Check inventory tracking and the 'continue selling' setting",
                     "Mark done; we compare add-to-cart failures over the next 30 days"]
            basis = _demand_basis(mon, f"to failed add-to-carts on {size}")

    elif f.kind == "funnel_leak":
        dim, val = f.subject_id.split("=", 1)
        e = eff["fix_funnel"]
        lo80, hi80 = m["ci80"]; p0 = m["baseline_rate"]
        per = m["n"] * 30 / ds.days
        mon = _demand_money(m["lost_orders_per_30d"], max(0.0, p0 - hi80) * per, max(0.0, p0 - lo80) * per,
                            m["avg_unit_price_eur"], e, costs)
        step = {"add_to_cart": "add to cart", "cart_accepted": "the cart", "checkout": "checkout"}[m["worst_step"]]
        action_type = "fix_funnel"
        title = _title(f"Fix {step} on {val}", "Fix the funnel step that loses shoppers")
        rationale = (f"{_first_upper(val)} shoppers buy {round(m['rate'] * 100, 1)}% of the time, against "
                     f"{round(p0 * 100, 1)}% for others looking at the same products; the drop is at {step}.")
        specific = {("device_class" if dim == "device" else dim): val, "step": m["worst_step"]}
        what = f"Find what stops {val} shoppers at {step}."
        steps = [f"Try {step} yourself on {val} (several products and sizes)", "Fix what blocks it",
                 "Mark done; we compare conversion over the next 30 days"]
        basis = _demand_basis(mon, f"on {val}")

    elif f.kind == "size_curve":
        e = eff["adjust_size_curve"]
        units, tv, q10, q90 = m["units_per_30d"], m["tv_distance"], m["tv_q10"], m["tv_q90"]
        mon = _overproduction_money(units * tv, units * max(0.0, min(q10, tv)), units * max(q90, tv), units,
                                    m["unit_price_eur"], e, costs, "tv_distance", tv)
        sizes, rec = m["sizes"], m["recommended_buy_share"]
        ref = m.get("stocked_shares") or m.get("expected_shares")
        ups = [s for s, r, k in zip(sizes, rec, ref) if r - k >= 0.03]
        more = ", ".join(ups)
        action_type = "adjust_size_curve"
        if f.subject_type == "region":
            title = _title(f"Shift the size mix for {f.subject_id}: more {more}" if more else "",
                           f"Shift the size mix for {f.subject_id}", "Shift the size mix for this region")
            specific = {"region": f.subject_id, "curve": dict(zip(sizes, rec)), "per_product_curves": m.get("per_product_curves")}
        else:
            title = _title(f"Make more {more} in the next {tname(f.subject_id)} run" if more else "",
                           f"Make more {more} in the next run" if more else "",
                           "Rebalance sizes in the next production run")
            specific = {"product_id": f.subject_id, "curve": dict(zip(sizes, rec))}
        specific["current"] = dict(zip(sizes, ref))
        rationale = f"{round(tv * 100)}% of units are in the wrong sizes for who is shopping."
        what = "Use these size shares for the next production order."
        steps = ["Use these size shares for the next production order", "Mark done when the order is placed"]
        basis = _overproduction_basis(mon)

    elif f.kind == "style_shift":
        attr, val = f.subject_id.split("=", 1)
        units = m["units_per_30d"]
        brand_units = m.get("brand_units_per_30d") or units
        price = float(sum(ds.price(p) for p in m["product_ids"]) / max(1, len(m["product_ids"])))
        d = abs(m["change"]); se = m.get("change_se") or 0.0
        # A share change of d moves d x the brand's units, but never more than this value's own
        # monthly units (review #18: the unbounded relative change made €1,824 out of 10 units).
        moved = min(brand_units * d, units)
        moved_low = min(brand_units * max(0.0, d - 1.2816 * se), units)
        moved_high = min(brand_units * (d + 1.2816 * se), units)
        e = eff["review_product"]
        mon = _overproduction_money(moved, moved_low, moved_high, units, price, e, costs, "share_change", d)
        rising = f.direction == "rising"
        action_type = "review_product"
        noun = val if attr == "category" else f"{val} items"
        title = _title(f"{'Buy more' if rising else 'Buy less'} {noun} next season",
                       f"{'Buy more' if rising else 'Buy less'} {val} next season")
        rationale = (f"{_first_upper(val)} went from {round(m['share_before'] * 100)}% to "
                     f"{round(m['share_after'] * 100)}% of what shoppers look at.")
        specific = {"product_id": None, "attribute": attr, "value": val, "direction": f.direction,
                    "product_ids": m["product_ids"]}
        what = f"Shift the next buy {'toward' if rising else 'away from'} {val}."
        steps = [f"Shift the next buy {'toward' if rising else 'away from'} {val}", "Mark done when the buy is placed"]
        basis = _overproduction_basis(mon)
    else:
        return None

    priced = mon["price"] > 0
    if f.kind in ("fit_drift", "chart_mismatch", "return_hotspot", "segment", "bracketing"):
        human = _per_month(mon["returns_avoided"], "fewer return")
    elif f.kind in ("size_curve", "style_shift"):
        human = _per_month(mon["moved"], "unit") + " bought right"
    else:
        human = _per_month(mon["lost"] * mon["efficacy"], *human_what)
    mid, low, high = mon["mid"], mon["low"], mon["high"]
    if not priced:
        # Review #19: no EUR price -> not priced yet, never a shop-currency number read as EUR.
        mid = low = high = 0.0
        human = "not priced yet"
        basis = "Not priced yet: we have no euro price for this product, so we show the evidence only."
    low, high = min(low, mid), max(high, mid)
    unit = POWER.get(power_kind, {}).get("unit", "orders_with_return_outcome")
    payload = {**specific,
               "impact_low_eur": _eur(low), "impact_high_eur": _eur(high),
               "impact_label": "estimated" if priced else "not priced yet", "priced": priced,
               "impact_human": human, "what_happens": what, "steps": steps,
               "evidence_label": evidence_label(power_kind, f.evidence_n, low, high, mid),
               "evidence_text": f"based on {_unit_words(unit, f.evidence_n)}", "evidence_n": f.evidence_n,
               "evidence_unit": unit, "calc": mon["calc"], "calc_text": mon["calc_text"],
               "detected_window_start": ds.window_start.isoformat(), "detected_window_end": ds.window_end.isoformat()}
    if "returns_avoided" in mon:
        payload["returns_avoided_30d"] = round(mon["returns_avoided"] if priced else 0.0, 2)
    a = {"action_type": action_type, "title": title, "rationale": rationale, "payload": _jsonable(payload),
         "impact_eur": _eur(mid), "impact_basis": basis,
         "confidence": round(float(f.confidence), 4)}
    a["priority"] = round(a["impact_eur"] * a["confidence"], 4)
    a["dedupe_key"] = f"{action_type}:{f.kind}:{f.subject_id}"
    a["autonomy_level"] = "suggest"
    a["executable"] = executable_hint and action_type in EXECUTABLE_TYPES
    a["signal"] = f.as_row()
    return a


# ------------------------------------------------------------------------------- all, with allocation

# More specific subjects claim order lines before broader ones on the same lines.
SPECIFICITY = {("fit_drift", "variant"): 0, ("return_hotspot", "variant"): 0,
               ("chart_mismatch", "product"): 1, ("return_hotspot", "product"): 1, ("bracketing", "product"): 1}
Z_LEFTOVER = 1.645          # one-sided 5%: a broader action's own leftover must stand on its own


NOT_PRIORITY_DAYS = 30


def dismissal_lapsed(h: dict, now) -> bool:
    """A 'not_priority' dismissal older than NOT_PRIORITY_DAYS: the action may be proposed again.
    Every other dismissal (already_done, wrong_data, other, none given) stands."""
    from datetime import timedelta
    reason = (h.get("dismiss_reason") or "").split(":", 1)[0].strip()
    decided = _ts(h.get("decided_at"))
    return reason == "not_priority" and decided is not None and now - decided >= timedelta(days=NOT_PRIORITY_DAYS)


def suppressed_keys(history: list[dict], now=None) -> set:
    """dedupe_keys the brand answered and that stay hidden: every dismissal except a lapsed
    not_priority (review 2026-12-08, #5: wrong_data / other stayed hidden by merge_status yet
    still claimed order lines), and snoozes until snoozed_until."""
    from datetime import datetime, timezone
    now = now or datetime.now(timezone.utc)
    out = set()
    for h in history or []:
        status = h.get("status")
        if status == "dismissed" and not dismissal_lapsed(h, now):
            out.add(h["dedupe_key"])
        if status == "snoozed":
            until = _ts(h.get("snoozed_until") or (h.get("payload") or {}).get("snoozed_until"))
            if until and until > now:
                out.add(h["dedupe_key"])
    return out


def build_all(findings: list[Finding], ds: Dataset, costs: Costs = DEFAULT_COSTS,
              settings: Settings = DEFAULT_SETTINGS, chart_lookup=None, history: Optional[list] = None,
              now=None) -> list[dict]:
    """Actions for every emitted finding, priced so that no avoidable return is claimed twice
    (review #17, round 3 I2):
      1. actions the brand already answered (done / not now / snoozed) are removed FIRST, so they
         claim nothing;
      2. return-reducing actions claim their order lines, most specific subject first (a size before
         its product before a body group / region), then by priority;
      3. an action whose lines are partly claimed is priced on the EXCESS of its free lines,
         sum(returned - expected) over the unclaimed lines, as a share of its whole excess -- never on
         the share of lines (that let a product re-claim its hot size's returns: 18 claimed vs 10 real);
      4. that leftover must be significant on its own (z >= 1.645); otherwise the broader action is
         dropped and named on the specific action that explains it. A specific action is never zeroed
         by a broader one.
    An action whose money is computable but zero is not proposed; one with no EUR price is
    proposed as "not priced yet"."""
    gone = suppressed_keys(history, now)
    first = []
    for f in (f for f in findings if f.emitted):
        a = build(f, ds, costs, settings, chart_lookup)
        if a is not None and a["dedupe_key"] not in gone:
            first.append((a, f))
    ret = [(a, f) for a, f in first if a["payload"]["calc"].get("formula") == "avoided_returns"
           and f.internal.get("line_obs")]
    other = [(a, f) for a, f in first if (a, f) not in ret]
    ret.sort(key=lambda af: (SPECIFICITY.get((af[1].kind, af[1].subject_type), 2), -af[0]["priority"],
                             af[0]["dedupe_key"]))
    claimed: dict = {}
    kept = []
    for a, f in ret:
        obs = f.internal["line_obs"]
        free = [k for k in obs if k not in claimed]
        if len(free) < len(obs):
            e_all = sum(y - p for y, p in obs.values())
            e_free = sum(obs[k][0] - obs[k][1] for k in free)
            var = sum(obs[k][1] * (1 - obs[k][1]) for k in free)
            z = e_free / math.sqrt(var) if var > 0 else 0.0
            if e_free <= 0 or e_all <= 0 or z < Z_LEFTOVER:
                owners = {}
                for k in obs:
                    if k in claimed:
                        owners[claimed[k]] = owners.get(claimed[k], 0) + 1
                owner = max(owners, key=owners.get) if owners else None
                for ka in kept:
                    if ka["dedupe_key"] == owner:
                        ka["payload"].setdefault("also_explains", []).append(a["dedupe_key"])
                continue
            a = build(f, ds, costs, settings, chart_lookup, share=min(1.0, e_free / e_all))
        for k in free:
            claimed[k] = a["dedupe_key"]
        kept.append(a)
    out = []
    for a in kept + [a for a, _ in other]:
        if a["payload"].get("priced") and a["impact_eur"] <= 0:
            continue
        out.append(a)
    return out


def apply_feedback(actions: list[dict], history: list[dict], settings: Settings = DEFAULT_SETTINGS,
                   now=None) -> list[dict]:
    """What the brand told us before:
      already_done  -> never propose that dedupe_key again
      wrong_data / other -> that dedupe_key stays dismissed (and claims no order lines)
      not_priority  -> not again for 30 days after the decision, then proposed again
      snoozed       -> not before snoozed_until (it teaches nothing)
      wrong_data    -> that signal kind's confidence x (1 + accepted) / (1 + accepted + 2 x wrong_data)
    Autonomy: one_click only when >= one_click_min_accepted actions of the type were accepted or
    executed AND their difference-in-differences verdict is positive with money realised."""
    from datetime import datetime, timedelta, timezone
    now = now or datetime.now(timezone.utc)
    suppressed = suppressed_keys(history, now)
    wrong = {}; accepted_kind = {}
    good_by_type: dict[str, int] = {}
    for h in history:
        reason = (h.get("dismiss_reason") or "").split(":", 1)[0].strip()
        kind = (h.get("dedupe_key") or "::").split(":")[1]
        status = h.get("status")
        if status == "dismissed" and reason == "wrong_data":
            wrong[kind] = wrong.get(kind, 0) + 1
        if status in ("accepted", "executed"):
            accepted_kind[kind] = accepted_kind.get(kind, 0) + 1
            if any(_positive(o) for o in h.get("outcomes") or []):
                good_by_type[h.get("action_type")] = good_by_type.get(h.get("action_type"), 0) + 1
    out = []
    for a in actions:
        if a["dedupe_key"] in suppressed:
            continue
        kind = a["signal"]["kind"]
        if wrong.get(kind):
            trust = (1 + accepted_kind.get(kind, 0)) / (1 + accepted_kind.get(kind, 0) + 2 * wrong[kind])
            a["confidence"] = round(a["confidence"] * trust, 4)
            a["priority"] = round(a["impact_eur"] * a["confidence"], 4)
            a["payload"]["trust_factor"] = round(trust, 4)
        if good_by_type.get(a["action_type"], 0) >= settings.one_click_min_accepted:
            a["autonomy_level"] = "one_click"
        out.append(a)
    out.sort(key=lambda a: -a["priority"])
    return out


def _positive(o: dict) -> bool:
    if o.get("verdict") is not None:
        return o["verdict"] == "positive" and (o.get("realised_eur_low") or 0) > 0
    return (o.get("realised_eur") or 0) > 0 and "did:positive" in (o.get("notes") or "")


def _ts(v):
    from app.services.intelligence.data import parse_ts
    return parse_ts(v) if v else None
