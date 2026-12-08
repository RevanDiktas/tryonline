"""Actions: honest, reproducible money; contract payload; feedback and autonomy rules."""
from datetime import datetime, timedelta, timezone

import pytest

from app.services.intelligence import actions as A
from app.services.intelligence.config import DEFAULT_COSTS as C
from app.services.intelligence.data import SyntheticSource
from app.services.intelligence.engine import run

VERBS = {"Tell", "Fix", "Check", "Show", "Ask", "Restock", "Make", "Shift", "Buy"}
TYPE_KEYS = {
    "adjust_size_curve": {"curve"}, "add_fit_note": {"product_id", "note"},
    "fix_size_chart": {"chart_id", "size", "field", "from_cm", "to_cm"},
    "restock_size": {"product_id", "variant_id", "size", "units"}, "target_segment": {"segment_id"},
    "bracketing_nudge": {"product_ids"}, "review_product": {"product_id"},
}
COMMON = {"impact_low_eur", "impact_high_eur", "impact_label", "impact_human", "what_happens",
          "evidence_label", "evidence_text", "evidence_n", "evidence_unit", "calc"}
UNITS = {"orders_via_size_finder", "orders_with_return_outcome", "size_checks", "shoppers", "visits"}


@pytest.fixture(scope="module")
def actions():
    out = []
    for seed in range(3):
        ds = SyntheticSource("all", seed).load()
        r = run(ds.shop, None, dataset=ds, now=ds.window_end, seed=seed, with_models=False)
        out += r["actions"]
    assert len(out) >= 20
    return out


def recompute(a):
    c = a["payload"]["calc"]
    if c["formula"] == "avoided_returns":
        return (c["excess_rate"] * c["lines_per_30d"] * c["efficacy"] * c.get("share_unclaimed", 1.0)
                * c["cost_per_return_eur"])
    if c["formula"] == "recovered_demand":
        return c["lost_orders_per_30d"] * c["efficacy"] * c["unit_price_eur"] * c["gross_margin_rate"]
    return c["units_moved_per_30d"] * c["unit_cost_eur"] * c["efficacy"]


def test_impact_is_reproducible_from_its_inputs(actions):
    for a in actions:
        assert abs(recompute(a) - a["impact_eur"]) <= max(0.02, 0.002 * a["impact_eur"]), a["title"]


def test_cost_per_return_follows_the_stated_assumption(actions):
    for a in actions:
        c = a["payload"]["calc"]
        if c["formula"] == "avoided_returns":
            assert abs(c["cost_per_return_eur"] - (C.return_handling_eur + c["unit_price_eur"] * C.gross_margin_rate
                                                   * C.lost_sale_on_return)) < 1e-3


def test_interval_brackets_the_estimate(actions):
    for a in actions:
        p = a["payload"]
        assert p["impact_low_eur"] - 0.01 <= a["impact_eur"] <= p["impact_high_eur"] + 0.01, a["title"]
        assert p["impact_label"] == "estimated"


def test_priority_and_confidence(actions):
    for a in actions:
        assert 0 <= a["confidence"] <= 1
        assert abs(a["priority"] - a["impact_eur"] * a["confidence"]) < 0.01


def test_contract_payload(actions):
    seen = set()
    for a in actions:
        p = a["payload"]
        assert COMMON <= set(p), (a["action_type"], COMMON - set(p))
        assert TYPE_KEYS.get(a["action_type"], set()) <= set(p), a["action_type"]
        if a["action_type"] == "fix_funnel":
            assert "device_class" in p or "source" in p
        assert p["evidence_label"] in ("strong", "good", "early")
        assert p["evidence_unit"] in UNITS
        assert len(a["title"]) <= 70 and a["title"].split()[0] in VERBS, a["title"]
        assert a["autonomy_level"] == "suggest"
        assert a["dedupe_key"].startswith(a["action_type"] + ":")
        seen.add(a["action_type"])
    assert {"add_fit_note", "fix_size_chart", "restock_size", "adjust_size_curve", "fix_funnel",
            "bracketing_nudge", "target_segment"} <= seen


def test_no_health_words(actions):
    for a in actions:
        text = (a["title"] + " " + a["rationale"] + " " + str(a["payload"].get("label", ""))).lower()
        for w in ("bmi", "obese", "overweight", "fat", "build", "slim", "heavy", "skinny"):
            assert w not in text.split(), (w, a["title"])


def _hist(action_type, kind, n, status="accepted", reason=None, notes="did:positive", realised=50.0, when=None):
    when = when or datetime(2026, 11, 1, tzinfo=timezone.utc)
    return [{"id": f"h{i}", "action_type": action_type, "status": status, "dedupe_key": f"{action_type}:{kind}:x{i}",
             "dismiss_reason": reason, "decided_at": when.isoformat(),
             "outcomes": [{"realised_eur": realised, "notes": notes}]} for i in range(n)]


def test_autonomy_needs_five_positive_did_outcomes(actions):
    a = next(x for x in actions if x["action_type"] == "add_fit_note")
    assert A.apply_feedback([dict(a)], _hist("add_fit_note", "fit_drift", 4))[0]["autonomy_level"] == "suggest"
    assert A.apply_feedback([dict(a)], _hist("add_fit_note", "fit_drift", 5))[0]["autonomy_level"] == "one_click"
    inconclusive = _hist("add_fit_note", "fit_drift", 6, notes="did:inconclusive")
    assert A.apply_feedback([dict(a)], inconclusive)[0]["autonomy_level"] == "suggest"
    pre_post_only = _hist("add_fit_note", "fit_drift", 6, notes="pre/post")
    assert A.apply_feedback([dict(a)], pre_post_only)[0]["autonomy_level"] == "suggest"


def test_dismiss_reasons_feed_back(actions):
    a = dict(next(x for x in actions if x["action_type"] == "add_fit_note"))
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    done = [{"id": "d", "action_type": a["action_type"], "status": "dismissed", "dedupe_key": a["dedupe_key"],
             "dismiss_reason": "already_done: yes", "decided_at": (now - timedelta(days=200)).isoformat()}]
    assert A.apply_feedback([dict(a)], done, now=now) == []
    later = [dict(done[0], dismiss_reason="not_priority")]
    assert A.apply_feedback([dict(a)], later, now=now)            # 200 days ago: back
    recent = [dict(done[0], dismiss_reason="not_priority", decided_at=(now - timedelta(days=5)).isoformat())]
    assert A.apply_feedback([dict(a)], recent, now=now) == []
    snoozed = [dict(done[0], status="snoozed", dismiss_reason=None,
                    payload={"snoozed_until": (now + timedelta(days=3)).isoformat()})]
    assert A.apply_feedback([dict(a)], snoozed, now=now) == []
    wrong = _hist("add_fit_note", "fit_drift", 2, status="dismissed", reason="wrong_data")
    b = A.apply_feedback([dict(a, payload=dict(a["payload"]))], wrong, now=now)[0]
    assert abs(b["confidence"] - round(a["confidence"] / 5, 4)) < 1e-3     # (1+0)/(1+0+2*2)
