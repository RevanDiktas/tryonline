"""
Second review (2026-12-05): places where the engine could overstate money or act outside its
scope. Each test was written FIRST, failing, then the cause was fixed (LOOP_LOG.md, "Review").
"""
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from app.services.intelligence import actions as A
from app.services.intelligence.config import DEFAULT_COSTS, DEFAULT_SETTINGS, Settings
from app.services.intelligence.data import Dataset
from app.services.intelligence.signals.base import Finding
from app.services.intelligence.store import MemoryStore, SupabaseStore, DecisionError, summarise

SHOP = "shop-a.myshopify.com"
END = datetime(2026, 12, 1, tzinfo=timezone.utc)
START = END - timedelta(days=180)


def _ds(**kw):
    return Dataset(shop=SHOP, window_start=START, window_end=END, **kw)


def _line(i, pid="p1", size="M", price=80.0, cur="EUR", eur=80.0, days_ago=60, ret=0, session=None, order=None):
    ts = END - timedelta(days=days_ago)
    return {"shop_domain": SHOP, "order_id": order or f"o{i}", "line_id": f"o{i}:0", "ordered_at": ts,
            "product_id": pid, "size_bought": size, "quantity": 1, "unit_price": price, "unit_price_eur": eur,
            "currency": cur, "source_name": "web", "returned_qty": ret, "return_reason": "STYLE" if ret else None,
            "session_id": session, "attribution": "none"}


def _hotspot(subject_type, subject_id, pid, line_ids, rate=0.40, p0=0.15, lines_30d=30.0, price=80.0):
    m = {"n": len(line_ids), "events": int(rate * len(line_ids)), "baseline_rate": p0, "rate": rate,
         "rate_shrunk": rate, "ci80": [rate - 0.05, rate + 0.05], "ci95": [rate - 0.08, rate + 0.08],
         "lines_per_30d": lines_30d, "avg_unit_price_eur": price, "reasons": {"STYLE": 10},
         "size_reason_share": 0.0, "level": subject_type, "lift_abs": rate - p0}
    # per-line outcome fixed by the line's index, so two findings on the same lines agree
    import re
    idx = lambda k: int(re.search(r"\d+", k).group())
    obs = {k: (1.0 if (idx(k) % 5) < round(rate * 5) else 0.0, p0) for k in line_ids}
    return Finding(kind="return_hotspot", subject_type=subject_type, subject_id=subject_id, product_id=pid,
                   metrics=m, evidence_n=len(line_ids), confidence=0.99, p_value=1e-6, material=True,
                   direction="high", emitted=True, internal={"line_ids": set(line_ids), "line_obs": obs})


# ----------------------------------------------------------------------------- 16
def _store_with_action():
    st = MemoryStore()
    st.actions["a1"] = {"id": "a1", "shop_domain": SHOP, "dedupe_key": "add_fit_note:fit_drift:p1:M",
                        "status": "accepted", "action_type": "add_fit_note", "decided_at": END.isoformat(),
                        "payload": {}, "impact_eur": 10.0, "priority": 1.0}
    return st


def _result(outcome):
    return {"run_id": "r", "window": {"start": "2026-06-01", "end": "2026-12-01"}, "signals": [], "actions": [],
            "outcomes": [outcome], "model_runs": []}


def test_16_outcomes_are_replaced_not_accumulated():
    st = _store_with_action()
    o = {"action_id": "a1", "metric": "size_return_rate", "baseline": 0.2, "observed": 0.15, "delta": -0.05,
         "realised_eur": 100.0, "realised_eur_low": 40.0, "verdict": "positive", "n": 300, "notes": "did:positive"}
    for _ in range(30):                                   # thirty nightly runs
        st.save_run(SHOP, _result(dict(o)), _ds(), [])
    assert len([x for x in st.outcomes if x["action_id"] == "a1"]) == 1
    s = summarise(st.list_actions(SHOP, "all"), now=datetime.now(timezone.utc))
    assert s["realised_eur_30d"] == 40.0                  # the LOW bound, counted once


def test_16_only_positive_verdicts_count_as_saved():
    st = _store_with_action()
    st.save_run(SHOP, _result({"action_id": "a1", "metric": "size_return_rate", "baseline": 0.2, "observed": 0.19,
                               "delta": -0.01, "realised_eur": 20.0, "realised_eur_low": -30.0,
                               "verdict": "inconclusive", "n": 300, "notes": "did:inconclusive"}), _ds(), [])
    assert summarise(st.list_actions(SHOP, "all"), now=datetime.now(timezone.utc))["realised_eur_30d"] == 0.0


# ----------------------------------------------------------------------------- 17
def test_17_overlapping_actions_do_not_claim_the_same_returns():
    ids = [f"o{i}:0" for i in range(100)]
    ds = _ds(products={"p1": {"product_id": "p1", "title": "Tee", "price": 80.0}})
    prod = _hotspot("product", "p1", "p1", ids)                       # all 100 lines
    var = _hotspot("variant", "p1:M", "p1", ids[:60], lines_30d=18.0)  # 60 of the same lines
    alone = A.build(prod, ds)["impact_eur"]
    acts = A.build_all([prod, var], ds)
    assert sum(a["impact_eur"] for a in acts) <= alone + 0.01
    assert sum(a["payload"]["impact_low_eur"] for a in acts) <= A.build(prod, ds)["payload"]["impact_low_eur"] + 0.01


def test_17_summary_headline_is_the_sum_of_low_bounds():
    acts = [{"status": "proposed", "impact_eur": 100.0, "payload": {"impact_low_eur": 30.0}},
            {"status": "proposed", "impact_eur": 50.0, "payload": {"impact_low_eur": 10.0}}]
    assert summarise(acts)["impact_eur_open"] == 40.0


# ----------------------------------------------------------------------------- 18
def test_18_style_shift_money_is_bounded():
    ds = _ds(products={"p1": {"product_id": "p1", "title": "Green tee", "price": 80.0}},
             order_lines=[_line(i) for i in range(10)])
    m = {"attribute": "colour_family", "value": "green", "share_before": 0.01, "share_after": 0.20,
         "change": 0.19, "change_rel": 19.0, "products": 2, "products_moving_same_way": 2,
         "units_per_30d": 10.0, "brand_units_per_30d": 100.0, "product_ids": ["p1"], "basis": "sessions"}
    f = Finding(kind="style_shift", subject_type="brand", subject_id="colour_family=green", metrics=m,
                evidence_n=5000, confidence=0.99, p_value=1e-6, material=True, direction="rising", emitted=True)
    a = A.build(f, ds)
    cap = 10.0 * DEFAULT_COSTS.unit_cost(80.0) * DEFAULT_COSTS.efficacy["review_product"]
    assert a["impact_eur"] <= cap + 0.01
    assert a["payload"]["impact_high_eur"] <= cap + 0.01


# ----------------------------------------------------------------------------- 19
def test_19_non_eur_prices_are_never_read_as_eur():
    lines = [_line(i, price=500.0, cur="SEK", eur=None) for i in range(20)]
    ds = _ds(products={"p1": {"product_id": "p1", "title": "Tee", "price": 500.0, "currency": "SEK"}}, order_lines=lines)
    assert ds.price("p1") == 0.0
    f = _hotspot("product", "p1", "p1", [l["line_id"] for l in lines], price=ds.price("p1"))
    acts = A.build_all([f], ds)
    assert acts and acts[0]["impact_eur"] == 0.0
    assert acts[0]["payload"]["impact_label"] == "not priced yet"
    assert acts[0]["payload"]["impact_high_eur"] == 0.0


# ----------------------------------------------------------------------------- 20
def test_20_a_brief_sell_out_is_not_scaled_to_a_month():
    from app.services.intelligence.signals import lost_demand
    rng = np.random.default_rng(0)
    sessions = []
    for i in range(3000):
        ts = START + timedelta(days=float(rng.uniform(0, 177)))
        sessions.append({"session_id": f"c{i}", "product_id": "p1", "created_at": ts, "purchased": rng.random() < 0.2,
                         "size_selected": "M", "sold_out_size": None, "added_to_cart": False, "cart_fail": False})
    for i in range(300):                                            # sold out for the last 3 days only
        ts = END - timedelta(days=float(rng.uniform(0, 3)))
        sessions.append({"session_id": f"s{i}", "product_id": "p1", "created_at": ts, "purchased": rng.random() < 0.02,
                         "size_selected": "M", "sold_out_size": "M", "added_to_cart": False, "cart_fail": False})
    ds = _ds(products={"p1": {"product_id": "p1", "title": "Tee", "price": 80.0, "sizes": ["S", "M", "L"]}},
             sessions=sessions, order_lines=[_line(i) for i in range(50)])
    found, _ = lost_demand.detect(ds, DEFAULT_SETTINGS)
    sold = [f for f in found if f.metrics.get("mode") == "sold_out"]
    for f in sold:
        f.emitted = f.material
    assert not [a for a in A.build_all(sold, ds) if a["action_type"] == "restock_size"]


# ----------------------------------------------------------------------------- 21
def test_21a_regression_to_the_mean_is_not_success():
    from app.services.intelligence.outcomes import measure
    from app.services.intelligence.synthetic import generate_rtm_world
    rows = [measure(a, ds) for ds, a in (generate_rtm_world(seed=s) for s in range(12))]
    deltas = np.array([r["delta"] for r in rows])
    assert abs(deltas.mean()) < 0.02, deltas
    assert sum(r["verdict"] == "positive" for r in rows) <= 2


def test_21b_category_treatment_is_not_its_own_control():
    from app.services.intelligence.outcomes import measure
    from app.services.intelligence.synthetic import generate_outcome_world
    rows = []
    for s in range(8):
        ds, a = generate_outcome_world(seed=s, effect=-0.08, confound="category")
        rows.append(measure(a, ds))
    deltas = np.array([r["delta"] for r in rows])
    assert abs(deltas.mean() + 0.08) < 0.03, deltas
    assert all("scope=category" in r["notes"] for r in rows)


def test_21c_restock_is_measured_on_the_variant():
    from app.services.intelligence.outcomes import measure
    from app.services.intelligence.synthetic import generate_restock_world
    rows = [measure(a, ds) for ds, a in (generate_restock_world(seed=s) for s in range(8))]
    deltas = np.array([r["delta"] for r in rows])
    assert abs(deltas.mean() - 0.20) < 0.05, deltas          # the size that came back: +20 pts


# ----------------------------------------------------------------------------- 22
def test_22_maturity_covers_the_return_window():
    s = Settings()
    assert s.return_maturity_days == s.return_window_days + 7 >= 37
    ds = _ds(order_lines=[_line(0, days_ago=25), _line(1, days_ago=40)])
    assert [l["line_id"] for l in ds.mature_lines(s.return_maturity_days)] == ["o1:0"]


def test_22_promotion_is_honest_about_selection_and_clustering():
    from app.services.intelligence.models import return_risk
    from app.services.intelligence.synthetic import generate
    ds = generate("all", seed=1)
    runs = return_risk.fit_and_evaluate(ds, seed=1)
    m = runs[0]["metrics"]
    assert m["baseline_selected_on"] == "train_tail"
    assert m["bootstrap_unit"] == "order"
    assert m["multiple_testing"] == "holm"
    for r in runs:
        if r["promoted"]:
            assert r["metrics"]["holm_pass"]


def test_22_no_promotion_when_labels_carry_no_signal():
    from app.services.intelligence.models import return_risk
    from app.services.intelligence.synthetic import generate
    promoted = 0
    for seed in range(6):
        ds = generate("null", seed=seed)
        rng = np.random.default_rng(seed)
        q = [l["returned_qty"] for l in ds.order_lines]
        rng.shuffle(q)
        for l, v in zip(ds.order_lines, q):
            l["returned_qty"] = v
        promoted += any(r["promoted"] for r in return_risk.fit_and_evaluate(ds, seed=seed))
    assert promoted <= 1


# ----------------------------------------------------------------------------- 23
class _Res:
    def __init__(self, data):
        self.data = data


class _Q:
    def __init__(self, db, name):
        self.db, self.name, self.filters, self.op, self.payload, self.n = db, name, [], "select", None, None

    def select(self, *a, **k):
        return self

    def eq(self, c, v):
        self.filters.append((c, v)); return self

    def limit(self, n):
        self.n = n; return self

    def update(self, d):
        self.op, self.payload = "update", d; return self

    def execute(self):
        rows = [r for r in self.db[self.name] if all(r.get(c) == v for c, v in self.filters)]
        if self.op == "update":
            for r in rows:
                r.update(self.payload)
            self.db.setdefault("_updates", []).append((self.name, list(self.filters)))
        return _Res([dict(r) for r in rows][: self.n or None])


class FakeClient:
    def __init__(self, db):
        self.db = db

    def table(self, name):
        return _Q(self.db, name)


def test_23_execute_never_touches_another_brands_chart():
    db = {"brands": [{"id": "b1", "shopify_domain": SHOP}, {"id": "b2", "shopify_domain": "shop-b.myshopify.com"}],
          "brand_size_charts": [{"id": "c2", "brand_id": "b2", "size_chart": {"m": {"chest": 100}}}]}
    st = SupabaseStore(client=FakeClient(db))
    row = {"shop_domain": SHOP, "action_type": "fix_size_chart",
           "payload": {"chart_id": "c2", "changes": [{"size": "M", "field": "chest", "from_cm": 100, "to_cm": 97}]}}
    with pytest.raises(DecisionError):
        st.execute(row)
    assert db["brand_size_charts"][0]["size_chart"] == {"m": {"chest": 100}}
    assert not db.get("_updates")


# ----------------------------------------------------------------------------- 24
def _app(store, ds):
    from fastapi import FastAPI
    from app.api import deps
    from app.api.routes import intelligence as R

    class Src:
        def load(self, shop, start=None, end=None):
            return ds
    app = FastAPI()
    app.include_router(R.router, prefix="/api/intelligence")
    app.dependency_overrides[deps.get_brand_shop] = lambda: ds.shop
    app.dependency_overrides[deps.get_brand_owner_shop] = lambda: ds.shop
    app.dependency_overrides[deps.get_current_user_id] = lambda: "00000000-0000-0000-0000-000000000001"
    app.dependency_overrides[R.get_store] = lambda: store
    app.dependency_overrides[R.get_source] = lambda: Src()
    return app


@pytest.fixture(scope="module")
def small_ds():
    from app.services.intelligence.synthetic import generate
    return generate("null_small", seed=1)


def test_24_run_limit_survives_a_second_worker(small_ds, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api.routes import intelligence as R
    from limits.storage import MemoryStorage
    from limits.strategies import MovingWindowRateLimiter
    monkeypatch.setattr(R.engine, "run", lambda *a, **k: {"run_id": k.get("run_id"), "signals": [], "actions": []})
    store = MemoryStore()
    c1 = TestClient(_app(store, small_ds))
    r = c1.post("/api/intelligence/run")
    assert r.status_code == 200 and r.json()["run_id"]
    assert c1.post("/api/intelligence/run").status_code == 200
    # a second worker: fresh process memory, same database
    if hasattr(R, "_run_limiter"):
        monkeypatch.setattr(R, "_run_limiter", MovingWindowRateLimiter(MemoryStorage()))
    c2 = TestClient(_app(store, small_ds))
    assert c2.post("/api/intelligence/run").status_code == 429


def test_24_readiness_is_cheap(small_ds, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api.routes import intelligence as R
    from app.services.intelligence import engine
    from app.services.intelligence.signals import run_signals
    _, ready, _ = run_signals(small_ds)
    full = {r["kind"]: r["have_n"] for r in engine.readiness_rows(ready)}

    def boom(*a, **k):
        raise AssertionError("readiness must not run the signals")
    monkeypatch.setattr(R, "run_signals", boom, raising=False)
    monkeypatch.setattr(engine, "run_signals", boom)
    R._dataset_cache.clear()
    if hasattr(R, "_readiness_cache"):
        R._readiness_cache.clear()
    r = TestClient(_app(MemoryStore(), small_ds)).get("/api/intelligence/readiness")
    assert r.status_code == 200
    quick = {x["kind"]: x["have_n"] for x in r.json()["signals"]}
    assert quick == full


# ============================================================================= dashboard A-H
def _engine_result(ds, **kw):
    from app.services.intelligence.engine import run
    return run(ds.shop, None, dataset=ds, now=ds.window_end, seed=0, **kw)


def test_A_minors_influence_nothing_and_appear_nowhere():
    import copy
    import json
    from app.services.intelligence.synthetic import generate
    clean = generate("runs_small", seed=2)
    dirty = copy.deepcopy(clean)
    t = dirty.window_end - timedelta(days=90)
    for i in range(400):                         # minors who all return p00 in M: loud if they leaked
        sid = f"minor-{i}"
        band = "<18" if i % 2 else "15-24"
        dirty.body_inputs[sid] = {"session_id": sid, "gender": "female", "height_cm": 160.0, "weight_kg": 50.0,
                                  "age_band": band, "shape": {}, "fit_preference": "regular", "source": "quiz"}
        dirty.sessions.append({"session_id": sid, "product_id": "p00", "created_at": t, "device_class": "mobile",
                               "source": "size_finder", "country": "NL", "visitor_id": f"vm{i}",
                               "size_recommended": "M", "size_selected": "M", "sold_out_size": None,
                               "added_to_cart": True, "cart_ok": True, "cart_fail": False, "purchased": True})
        dirty.order_lines.append(dict(_line(10_000 + i, pid="p00", size="M", days_ago=90, ret=1, session=sid),
                                      shop_domain=dirty.shop))
    a, b = _engine_result(clean), _engine_result(dirty)
    key = lambda r: sorted((s["kind"], s["subject_id"], s["evidence_n"]) for s in r["signals"])
    assert key(a) == key(b)
    assert [(x["dedupe_key"], x["impact_eur"]) for x in a["actions"]] == [(x["dedupe_key"], x["impact_eur"]) for x in b["actions"]]
    blob = json.dumps({k: v for k, v in b.items() if not k.startswith("_") and k != "notes"}, default=str)
    assert "<18" not in blob and "15-24" not in blob and "minor-" not in blob


def test_A_segment_label_and_age_band_agree():
    from app.services.intelligence.signals.segments import describe
    from app.services.intelligence.synthetic import generate
    d = describe(generate("null", seed=3), DEFAULT_SETTINGS)
    for seg in d["segments"]:
        assert seg["body"]["age_band"] != "<18"
        assert seg["label"].endswith(f"mostly {seg['body']['age_band']}")


@pytest.fixture(scope="module")
def all_actions():
    from app.services.intelligence.synthetic import generate
    out = []
    for seed in range(2):
        ds = generate("all", seed=seed)
        for p in ds.products.values():           # long product names: titles must still fit, uncut
            p["title"] = p["title"] + " oversized heavyweight organic cotton limited edition"
        out += _engine_result(ds, with_models=False)["actions"]
    return out


def test_D_evidence_text_has_thousands_separators(all_actions):
    big = [a for a in all_actions if a["payload"]["evidence_n"] >= 1000]
    assert big and all(f"{a['payload']['evidence_n']:,}" in a["payload"]["evidence_text"] for a in big)


def test_E_titles_fit_without_truncation(all_actions):
    for a in all_actions:
        assert len(a["title"]) <= 70 and "…" not in a["title"], a["title"]


def test_F_plain_basis_and_calc_text(all_actions):
    for a in all_actions:
        assert a["payload"]["calc_text"] and " x " in a["payload"]["calc_text"]
        assert " x " not in a["impact_basis"] and "/30d" not in a["impact_basis"], a["impact_basis"]
        assert a["impact_basis"].count(".") >= 1 and len(a["impact_basis"]) < 320


def test_H_steps(all_actions):
    for a in all_actions:
        assert isinstance(a["payload"]["steps"], list) and 1 <= len(a["payload"]["steps"]) <= 4
        assert "\n" not in a["payload"]["what_happens"]


def test_G_target_segment_ids_are_on_segments():
    from app.services.intelligence.synthetic import generate
    ds = generate("all", seed=0)
    r = _engine_result(ds)
    seg_ids = {s["id"] for s in r["segments"]["metrics"]["segments"]}
    targets = [a["payload"]["segment_id"] for a in r["actions"] if a["action_type"] == "target_segment"]
    assert targets and set(targets) <= seg_ids


def test_BC_reason_code_snooze_fields_and_count(small_ds):
    from fastapi.testclient import TestClient
    from app.services.intelligence.synthetic import generate
    ds = generate("all", seed=4)
    store = MemoryStore()
    _engine_result(ds, store=store, dry_run=False, with_models=False)
    c = TestClient(_app(store, ds))
    acts = c.get("/api/intelligence/actions").json()["actions"]
    r = c.post(f"/api/intelligence/actions/{acts[0]['id']}/decision",
               json={"decision": "dismiss", "reason_code": "not_priority", "reason": "later"}).json()
    assert r["reason_code"] == "not_priority" and r["dismiss_reason"] == "not_priority: later"
    r = c.post(f"/api/intelligence/actions/{acts[1]['id']}/decision", json={"decision": "snooze"}).json()
    assert r["status"] == "snoozed" and r["snoozed_at"] and r["snoozed_until"]
    s = c.get("/api/intelligence/actions?status=all").json()["summary"]
    assert s["snoozed"] == 1 and s["dismissed_30d"] == 1


# ============================================================================= round 3
from fakedb import FakeDB  # noqa: E402

ACTION_COLS_FULL = {"id", "shop_domain", "signal_id", "dedupe_key", "action_type", "title", "rationale", "payload",
                    "impact_eur", "impact_basis", "confidence", "priority", "autonomy_level", "status", "decided_by",
                    "decided_at", "dismiss_reason", "executed_at", "expires_at", "created_at", "updated_at",
                    "snoozed_until"}


def _hist_db(with_snooze_col=True):
    now = datetime.now(timezone.utc)
    rows = [
        {"id": "h1", "shop_domain": SHOP, "dedupe_key": "add_fit_note:fit_drift:p1:M", "action_type": "add_fit_note",
         "status": "dismissed", "dismiss_reason": "already_done: yes", "decided_at": now.isoformat(),
         "executed_at": None, "payload": {}, "created_at": now.isoformat()},
        {"id": "h2", "shop_domain": SHOP, "dedupe_key": "review_product:return_hotspot:p2", "action_type": "review_product",
         "status": "snoozed", "dismiss_reason": None, "decided_at": None, "executed_at": None,
         "payload": {"snoozed_at": now.isoformat()}, "created_at": now.isoformat(),
         **({"snoozed_until": (now + timedelta(days=5)).isoformat()} if with_snooze_col else {})},
        {"id": "h3", "shop_domain": SHOP, "dedupe_key": "fix_funnel:funnel_leak:device=mobile", "action_type": "fix_funnel",
         "status": "dismissed", "dismiss_reason": "wrong_data: no", "decided_at": now.isoformat(), "executed_at": None,
         "payload": {}, "created_at": now.isoformat()},
    ]
    if not with_snooze_col:
        rows[1]["payload"]["snoozed_until"] = (now + timedelta(days=5)).isoformat()
    cols = set(ACTION_COLS_FULL if with_snooze_col else ACTION_COLS_FULL - {"snoozed_until"})
    return FakeDB({"brand_actions": rows, "action_outcomes": []},
                  columns={"brand_actions": set(cols)})


def _proposed(key, kind, atype):
    return {"dedupe_key": key, "action_type": atype, "confidence": 0.9, "impact_eur": 100.0, "priority": 90.0,
            "payload": {}, "signal": {"kind": kind}}


@pytest.mark.parametrize("with_col", [True, False])
def test_I1_production_history_carries_dismissals_and_snoozes(with_col):
    from app.services.intelligence.data import SupabaseSource
    db = _hist_db(with_col)
    hist = SupabaseSource(client=db)._load_history(SHOP)
    sel = [c for t, c in db.selects if t == "brand_actions"][-1]
    assert "dismiss_reason" in sel
    acts = [_proposed("add_fit_note:fit_drift:p1:M", "fit_drift", "add_fit_note"),
            _proposed("review_product:return_hotspot:p2", "return_hotspot", "review_product"),
            _proposed("fix_funnel:funnel_leak:device=tablet", "funnel_leak", "fix_funnel")]
    out = A.apply_feedback(acts, hist)
    keys = {a["dedupe_key"] for a in out}
    assert "add_fit_note:fit_drift:p1:M" not in keys            # already_done
    assert "review_product:return_hotspot:p2" not in keys       # snoozed for 5 more days
    assert next(a for a in out if a["action_type"] == "fix_funnel")["confidence"] < 0.9   # wrong_data trust


def _lines_obs(ys_ps):
    return {f"o{i}|o{i}:0": (y, p) for i, (y, p) in enumerate(ys_ps)}


def _fit_finding(obs, n_month):
    xs = sum(y for y, _ in obs.values()); es = sum(p for _, p in obs.values()); n = len(obs)
    rate, p0 = xs / n, es / n
    m = {"n": n, "events": xs, "baseline_rate": p0, "rate": rate, "rate_shrunk": rate,
         "ci80": [rate - 0.02, rate + 0.02], "lines_per_30d": n_month, "unit_price_eur": 80.0, "size": "M",
         "direction": "small", "lift_abs": rate - p0}
    return Finding(kind="fit_drift", subject_type="variant", subject_id="p1:M", product_id="p1", metrics=m,
                   evidence_n=n, confidence=0.99, p_value=1e-9, material=True, direction="small", emitted=True,
                   internal={"line_ids": set(obs), "line_obs": obs})


def _prod_finding(obs, n_month):
    xs = sum(y for y, _ in obs.values()); es = sum(p for _, p in obs.values()); n = len(obs)
    f = _hotspot("product", "p1", "p1", list(obs), rate=xs / n, p0=es / n, lines_30d=n_month)
    f.metrics["ci80"] = [xs / n - 0.02, xs / n + 0.02]
    f.internal["line_obs"] = obs
    return f


def _claimed(acts):
    return sum(a["payload"]["calc"]["excess_rate"] * a["payload"]["calc"]["lines_per_30d"]
               * a["payload"]["calc"].get("share_unclaimed", 1.0) for a in acts)


def _example(other_rate):
    """100 lines a month of p1; M = 20 lines at 60% returns (expected 10%); the other 80 lines at
    `other_rate` (expected 10%). True excess returns = 20 x 0.5 + 80 x (other_rate - 0.1)."""
    m_obs = _lines_obs([(1 if i < 12 else 0, 0.1) for i in range(20)])
    k = int(round(other_rate * 80))
    rest = {f"r{i}|r{i}:0": (1 if i < k else 0, 0.1) for i in range(80)}
    ds = _ds(products={"p1": {"product_id": "p1", "title": "Tee", "price": 80.0, "currency": "EUR"}},
             order_lines=[_line(i) for i in range(5)])
    return ds, _fit_finding(m_obs, 20.0), _prod_finding({**m_obs, **rest}, 100.0), 10 + 80 * (other_rate - 0.1)


@pytest.mark.parametrize("prod_priority_boost", [False, True])
def test_I2_only_one_size_is_bad(prod_priority_boost):
    ds, fit, prod, truth = _example(0.1)
    if prod_priority_boost:
        prod.confidence = 1.0; fit.confidence = 0.2              # the broad one sorts first by priority
    acts = A.build_all([fit, prod], ds)
    assert any(a["action_type"] == "add_fit_note" for a in acts)         # the specific action survives
    assert _claimed(acts) <= truth + 0.5                                  # no phantom returns (was 18 vs 10)


def test_I2_broad_problem_on_top_of_a_bad_size():
    ds, fit, prod, truth = _example(0.2)                                   # other sizes really are worse
    acts = A.build_all([fit, prod], ds)
    types = {a["action_type"] for a in acts}
    assert {"add_fit_note", "review_product"} <= types
    assert _claimed(acts) <= truth + 0.5


def test_I2_suppressed_actions_claim_nothing():
    ds, fit, prod, truth = _example(0.1)
    now = datetime.now(timezone.utc)
    hist = [{"dedupe_key": "add_fit_note:fit_drift:p1:M", "action_type": "add_fit_note", "status": "dismissed",
             "dismiss_reason": "already_done", "decided_at": now.isoformat()}]
    acts = A.build_all([fit, prod], ds, history=hist, now=now)
    assert [a["action_type"] for a in acts] == ["review_product"]
    assert abs(_claimed(acts) - truth) < 0.5                               # the product keeps the whole excess


def test_I3_outcome_metric_follows_the_signal():
    from app.services.intelligence.outcomes import measure
    from app.services.intelligence.synthetic import generate_outcome_world, generate_restock_world
    ds, a = generate_outcome_world(seed=1)
    style = dict(a, action_type="review_product", dedupe_key="review_product:style_shift:colour_family=green",
                 payload={"product_id": None, "product_ids": ["p00"], "attribute": "colour_family", "value": "green",
                          "detected_window_start": a["payload"]["detected_window_start"]})
    assert measure(style, ds)["metric"] == "not_measurable"
    seg = dict(a, action_type="target_segment", dedupe_key="target_segment:segment:seg:x",
               payload={"segment_id": "seg:x", "detected_window_start": a["payload"]["detected_window_start"]})
    assert measure(seg, ds)["metric"] == "not_measurable"
    ds2, r = generate_restock_world(seed=1)
    cart = dict(r, action_type="review_product", dedupe_key="review_product:lost_demand:p00:M#cart")
    assert measure(cart, ds2)["metric"] == "conversion"


def _store_db(missing_round2=True, unique=True, fail_on=None):
    cols = {
        "brand_actions": ACTION_COLS_FULL - ({"snoozed_until"} if missing_round2 else set()),
        "action_outcomes": {"id", "action_id", "measured_at", "metric", "baseline", "observed", "delta",
                            "realised_eur", "n", "notes"} | (set() if missing_round2 else {"verdict", "realised_eur_low"}),
    }
    return FakeDB({"brand_actions": [], "brand_signals": [], "action_outcomes": [], "model_runs": [],
                   "shopper_brand_stats": [], "brands": []},
                  columns=cols,
                  unique=({("brand_actions", "shop_domain,dedupe_key"), ("shopper_brand_stats", "shop_domain,shopper_key")}
                          | ({("action_outcomes", "action_id,metric")} if unique else set())),
                  fail_on=fail_on)


def _run_result(ds):
    from app.services.intelligence.engine import run
    return run(ds.shop, None, dataset=ds, now=ds.window_end, seed=0, with_models=False)


def test_I4_round2_columns_missing_degrades_cleanly():
    from app.services.intelligence.synthetic import generate
    ds = generate("runs_small", seed=1, shop=SHOP)
    db = _store_db(missing_round2=True, unique=False)
    st = SupabaseStore(client=db)
    r = _run_result(ds)
    r["outcomes"] = []
    st.save_run(SHOP, r, ds, [])
    acts = st.list_actions(SHOP, "all")                   # not TablesMissing
    assert len(acts) == len(r["actions"]) > 0
    a = acts[0]
    st.decide(SHOP, a["id"], "snooze", snooze_days=3)      # no snoozed_until column: lands in the payload
    h = {x["dedupe_key"]: x for x in st.action_history(SHOP)}[a["dedupe_key"]]
    assert (h.get("snoozed_until") or h["payload"].get("snoozed_until"))
    # an outcome without the unique index / new columns still lands, once
    for _ in range(2):
        st.save_run(SHOP, dict(r, run_id=str(_), outcomes=[{"action_id": a["id"], "metric": "return_rate", "baseline": .2,
                                                            "observed": .1, "delta": -.1, "realised_eur": 10.0,
                                                            "realised_eur_low": 5.0, "verdict": "positive", "n": 100,
                                                            "notes": "did:positive"}]), ds, [])
    assert len(db.tables["action_outcomes"]) == 1


def test_I4_failed_save_leaves_no_half_run():
    from app.services.intelligence.synthetic import generate
    ds = generate("runs_small", seed=1, shop=SHOP)
    db = _store_db(missing_round2=False, fail_on={("brand_actions", "upsert")})
    st = SupabaseStore(client=db)
    r = _run_result(ds)
    with pytest.raises(Exception):
        st.save_run(SHOP, r, ds, [])
    assert db.tables["brand_signals"] == [] and db.tables["brand_actions"] == []


def test_I4_required_columns_exported():
    from app.services.intelligence.schema import REQUIRED_COLUMNS
    assert {"order_lines", "brand_actions", "action_outcomes", "brand_signals", "model_runs"} <= set(REQUIRED_COLUMNS)
    assert {"snoozed_until"} <= set(REQUIRED_COLUMNS["brand_actions"])
    assert {"verdict", "realised_eur_low"} <= set(REQUIRED_COLUMNS["action_outcomes"])


def test_I5_summary_counts_measurement_states():
    now = datetime.now(timezone.utc)
    acts = [
        {"status": "accepted", "decided_at": now.isoformat(), "payload": {}, "outcomes": []},
        {"status": "executed", "decided_at": now.isoformat(), "payload": {},
         "outcomes": [{"metric": "return_rate", "verdict": "inconclusive", "realised_eur_low": -3.0, "measured_at": now.isoformat()}]},
        {"status": "accepted", "decided_at": now.isoformat(), "payload": {},
         "outcomes": [{"metric": "not_measurable", "verdict": "inconclusive", "measured_at": now.isoformat()}]},
        {"status": "accepted", "decided_at": now.isoformat(), "payload": {},
         "outcomes": [{"metric": "return_rate", "verdict": "positive", "realised_eur_low": 7.0, "measured_at": now.isoformat()}]},
    ]
    s = summarise(acts, now=now)
    assert (s["measuring"], s["inconclusive"], s["not_measurable"], s["positive"]) == (1, 1, 1, 1)
    assert s["realised_eur_30d"] == 7.0


def test_I6_region_price_ignores_unpriced_lines():
    from app.services.intelligence.signals import return_hotspot
    rng = np.random.default_rng(0)
    lines = []
    for i in range(1600):
        region = "FR" if i % 2 else "NL"
        pid = "p1" if i % 4 < 2 else "p2"
        ret = int(rng.random() < (0.45 if region == "FR" else 0.10))
        l = _line(i, pid=pid, days_ago=60 + i % 90, ret=ret, price=100.0 if pid == "p1" else 900.0,
                  cur="EUR" if pid == "p1" else "SEK", eur=100.0 if pid == "p1" else None)
        l["country"] = region
        lines.append(l)
    ds = _ds(products={"p1": {"product_id": "p1", "title": "A", "price": 100.0, "currency": "EUR"},
                       "p2": {"product_id": "p2", "title": "B", "price": 900.0, "currency": "SEK"}}, order_lines=lines)
    found, _ = return_hotspot.detect(ds, DEFAULT_SETTINGS)
    fr = next(f for f in found if f.subject_type == "region" and f.subject_id == "FR")
    assert fr.metrics["avg_unit_price_eur"] == 100.0


# ---------------------------------------------------------------- review 4 (2026-12-08), #5

@pytest.mark.parametrize("reason", ["wrong_data: sizes are new", "other: doesn't apply", "already_done"])
def test_r4_5_every_dismissal_claims_nothing(reason):
    """A dismissed action stays hidden (merge_status), so it must not keep its order lines:
    the broader action prices them instead."""
    ds, fit, prod, truth = _example(0.1)
    now = datetime.now(timezone.utc)
    hist = [{"dedupe_key": "add_fit_note:fit_drift:p1:M", "action_type": "add_fit_note", "status": "dismissed",
             "dismiss_reason": reason, "decided_at": now.isoformat()}]
    acts = A.build_all([fit, prod], ds, history=hist, now=now)
    assert [a["action_type"] for a in acts] == ["review_product"]
    assert abs(_claimed(acts) - truth) < 0.5
    assert not acts[0]["payload"].get("also_explains")


def test_r4_5_not_priority_comes_back_after_30_days():
    from app.services.intelligence.store import merge_status
    ds, fit, prod, _ = _example(0.1)
    now = datetime.now(timezone.utc)
    for days, back in ((5, False), (31, True)):
        h = {"dedupe_key": "add_fit_note:fit_drift:p1:M", "action_type": "add_fit_note", "status": "dismissed",
             "dismiss_reason": "not_priority: later", "decided_at": (now - timedelta(days=days)).isoformat()}
        acts = A.build_all([fit, prod], ds, history=[h], now=now)
        assert any(a["action_type"] == "add_fit_note" for a in acts) is back
        assert merge_status(h, now) == ((True, "proposed") if back else (False, "dismissed"))


@pytest.mark.parametrize("reason", ["already_done", "wrong_data: x", "other", None])
def test_r4_5_other_dismissals_stay_dismissed(reason):
    from app.services.intelligence.store import merge_status
    now = datetime.now(timezone.utc)
    h = {"status": "dismissed", "dismiss_reason": reason, "decided_at": (now - timedelta(days=400)).isoformat()}
    assert merge_status(h, now) == (False, "dismissed")
