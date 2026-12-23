"""Routes answer in the contract's shapes (sections 3 and 3b), scoped to the caller's shop."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import deps
from app.api.routes import intelligence as R
from app.services.intelligence.data import SyntheticSource
from app.services.intelligence.engine import run
from app.services.intelligence.store import MemoryStore

SHOP = "synthetic.myshopify.com"


class FixedSource:
    def __init__(self, ds):
        self.ds = ds

    def load(self, shop, start=None, end=None):
        return self.ds


@pytest.fixture(scope="module")
def client():
    ds = SyntheticSource("all", 2).load(SHOP)
    store = MemoryStore(charts={})
    run(SHOP, None, store=store, dry_run=False, dataset=ds, now=ds.window_end, seed=2)
    app = FastAPI()
    app.include_router(R.router, prefix="/api/intelligence")
    app.dependency_overrides[deps.get_brand_shop] = lambda: SHOP
    app.dependency_overrides[deps.get_brand_owner_shop] = lambda: SHOP
    app.dependency_overrides[deps.get_current_user_id] = lambda: "00000000-0000-0000-0000-000000000001"
    app.dependency_overrides[R.get_store] = lambda: store
    app.dependency_overrides[R.get_source] = lambda: FixedSource(ds)
    R._dataset_cache.clear()
    return TestClient(app)


def test_actions_shape(client):
    r = client.get("/api/intelligence/actions").json()
    assert set(r) == {"actions", "summary"}
    assert set(r["summary"]) >= {"open", "impact_eur_open", "accepted_30d", "dismissed_30d", "accept_rate",
                                 "realised_eur_30d", "acted_on_30d", "total_30d", "snoozed"}
    a = r["actions"][0]
    assert set(a) >= {"id", "action_type", "title", "rationale", "payload", "impact_eur", "impact_basis", "confidence",
                      "priority", "autonomy_level", "status", "created_at", "decided_at", "signal", "executable",
                      "outcomes", "dismiss_reason", "reason_code", "snoozed_at", "snoozed_until"}
    assert set(a["signal"]) == {"kind", "subject_type", "subject_id", "metrics", "evidence_n", "confidence"}
    pr = [x["priority"] for x in r["actions"]]
    assert pr == sorted(pr, reverse=True)


def test_decisions(client):
    acts = client.get("/api/intelligence/actions").json()["actions"]
    a, b, c = acts[0]["id"], acts[1]["id"], acts[2]["id"]
    r = client.post(f"/api/intelligence/actions/{a}/decision", json={"decision": "accept"}).json()
    assert r["status"] == "accepted" and r["decided_at"]
    r = client.post(f"/api/intelligence/actions/{b}/decision",
                    json={"decision": "dismiss", "reason_code": "wrong_data", "reason": "sizes are new"}).json()
    assert r["status"] == "dismissed"
    r = client.post(f"/api/intelligence/actions/{c}/decision", json={"decision": "snooze", "snooze_days": 7}).json()
    assert r["status"] == "snoozed" and r["snoozed_until"] and r["snoozed_at"] and r["decided_at"] is None
    assert client.post(f"/api/intelligence/actions/{c}/decision", json={"decision": "nope"}).status_code == 422
    assert client.post("/api/intelligence/actions/missing/decision", json={"decision": "accept"}).status_code == 404
    nonexec = next(x for x in client.get("/api/intelligence/actions").json()["actions"] if not x["executable"])
    assert client.post(f"/api/intelligence/actions/{nonexec['id']}/decision",
                       json={"decision": "execute"}).status_code == 409
    s = client.get("/api/intelligence/actions?status=all").json()["summary"]
    assert s["accepted_30d"] == 1 and s["dismissed_30d"] == 1 and s["accept_rate"] == 0.5


def test_signals_models_segments(client):
    sig = client.get("/api/intelligence/signals").json()["signals"]
    assert sig and {"kind", "subject_type", "subject_id", "metrics", "evidence_n", "confidence"} <= set(sig[0])
    runs = client.get("/api/intelligence/models").json()["runs"]
    assert {r["model"] for r in runs} >= {"return_risk_gbm", "return_risk_mlp", "size_demand", "segments"}
    assert all(r["shop_domain"] == SHOP for r in runs)                  # never pooled
    seg = client.get("/api/intelligence/segments").json()["segments"]
    assert seg and set(seg[0]) >= {"id", "label", "share", "n", "body", "size_mix", "return_rate", "top_styles"}
    assert set(seg[0]["body"]) == {"height_cm", "weight_kg", "age_band", "gender"}


def test_products_and_size_curve(client):
    prods = client.get("/api/intelligence/products").json()["products"]
    assert prods and set(prods[0]) == {"product_id", "title", "n_size_checks", "n_orders"}
    assert client.get("/api/intelligence/size-curve").status_code == 422          # product_id required
    c = client.get(f"/api/intelligence/size-curve?product_id={prods[0]['product_id']}").json()
    assert set(c) == {"product_id", "title", "n", "basis", "sizes"}
    assert set(c["sizes"][0]) == {"size", "demand_share", "sold_share", "stock", "recommended_buy_share",
                                  "return_rate", "size_return_rate"}
    assert abs(sum(s["recommended_buy_share"] for s in c["sizes"]) - 1) < 0.01


def test_readiness(client):
    r = client.get("/api/intelligence/readiness").json()["signals"]
    assert {x["kind"] for x in r} >= {"fit_drift", "size_curve", "funnel_leak"}
    for x in r:
        assert set(x) >= {"kind", "have_n", "need_n", "unit", "unlock_text"}
        assert x["unit"] in {"orders_via_size_finder", "orders_with_return_outcome", "size_checks", "shoppers", "visits"}


def test_run_starts_in_background_and_is_rate_limited(client):
    first = client.post("/api/intelligence/run").json()
    assert first["status"] == "started" and first["run_id"]
    st = client.get(f"/api/intelligence/run/{first['run_id']}").json()      # TestClient ran the task
    assert st["status"] == "done" and st["n_actions"] is not None
    codes = [client.post("/api/intelligence/run").status_code for _ in range(2)]
    assert codes == [200, 429]
    assert client.get("/api/intelligence/run/nope").status_code == 404


def test_main_mounts_router():
    from app.main import app
    paths = app.openapi()["paths"]
    for p in ("/api/intelligence/actions", "/api/intelligence/actions/{action_id}/decision",
              "/api/intelligence/signals", "/api/intelligence/size-curve", "/api/intelligence/segments",
              "/api/intelligence/models", "/api/intelligence/run", "/api/intelligence/readiness",
              "/api/intelligence/products"):
        assert p in paths, p
