"""Collection API through FastAPI TestClient, Supabase replaced by the in-memory FakeClient."""
from __future__ import annotations

import json
import uuid

import pytest

from tests.collection.conftest import SHOP, FakeClient

IPHONE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 "
          "(KHTML, like Gecko) Version/18.5 Mobile/15E148 Safari/604.1")
VID = "v_abcdefgh1234"


def _session(client, **body):
    base = {"shop_domain": SHOP, "product_id": "miss-b-t-shirt-black", "product_name": "Miss B t-shirt black"}
    r = client.post("/api/events/tryon-session", json=base | body, headers={"User-Agent": IPHONE})
    assert r.status_code == 200, r.text
    return r.json()["session_id"]


def _row(db, table, **match):
    rows = [r for r in db.tables[table] if all(str(r.get(k)) == str(v) for k, v in match.items())]
    return rows


# ---------------------------------------------------------------- tryon-session

def test_session_with_consent_stores_context_and_parses_ua(app_client, fake_db):
    sid = _session(app_client, visitor_id=VID, shopify_product_id="16228905386314", source="size_finder",
                   context={"consent_analytics": True, "viewport": "390x844", "local_hour": 23, "local_weekday": 0,
                            "locale": "nl-NL", "timezone": "Europe/Amsterdam", "referrer_host": "WWW.Instagram.com",
                            "utm": {"source": "ig", "medium": "social"}, "connection_type": "4g", "is_returning": True})
    [row] = _row(fake_db, "tryon_sessions", id=sid)
    assert row["visitor_id"] == VID and row["consent_analytics"] is True
    assert (row["device_class"], row["os"], row["browser"]) == ("mobile", "ios", "safari")
    assert row["product_handle"] == "miss-b-t-shirt-black" and row["product_id"] == "miss-b-t-shirt-black"
    assert row["shopify_product_id"] == "16228905386314"
    assert row["referrer_host"] == "www.instagram.com" and row["utm"] == {"source": "ig", "medium": "social"}
    assert row["local_hour"] == 23 and row["source"] == "size_finder"


def test_session_missing_consent_stores_no_person_data(app_client, fake_db):
    sid = _session(app_client, visitor_id=VID, context={"viewport": "390x844", "locale": "nl-NL"})
    [row] = _row(fake_db, "tryon_sessions", id=sid)
    assert row.get("consent_analytics") is None  # round 3: unknown is null, not a refusal
    for k in ("visitor_id", "device_class", "os", "browser", "viewport", "locale"):
        assert row.get(k) is None, k
    assert row["product_handle"] == "miss-b-t-shirt-black"  # product keys are not personal


def test_session_client_hints_win(app_client, fake_db):
    r = app_client.post("/api/events/tryon-session",
                        json={"shop_domain": SHOP, "product_id": "1234", "context": {"consent_analytics": True}},
                        headers={"User-Agent": "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 Chrome/148.0.0.0 Safari/537.36",
                                 "Sec-CH-UA-Mobile": "?0", "Sec-CH-UA-Platform": '"Android"'})
    [row] = _row(fake_db, "tryon_sessions", id=r.json()["session_id"])
    assert row["device_class"] == "tablet" and row["os"] == "android"
    assert row["shopify_product_id"] == "1234" and row.get("product_handle") is None


@pytest.mark.parametrize("bad", [{"visitor_id": "short"}, {"visitor_id": "has space in it"},
                                 {"shopify_product_id": "12a"}, {"source": "email"}])
def test_session_rejects_bad_top_level_fields(app_client, bad):
    r = app_client.post("/api/events/tryon-session", json={"shop_domain": SHOP} | bad)
    assert r.status_code == 422


def test_session_bad_context_fields_dropped_not_rejected(app_client, fake_db):
    sid = _session(app_client, context={"consent_analytics": True, "viewport": "<script>", "local_hour": 99,
                                        "utm": "not-a-dict", "device_class": "fridge", "locale": "x" * 50})
    [row] = _row(fake_db, "tryon_sessions", id=sid)
    assert row.get("viewport") is None and row.get("local_hour") is None and row.get("utm") is None
    assert row["device_class"] == "mobile"  # from the UA instead


def test_session_before_migration_013_still_works(app_client, monkeypatch):
    from app.services.supabase import supabase_service
    legacy = FakeClient(legacy=True)
    legacy.tables["brands"].append({"id": "b", "shopify_domain": SHOP})
    monkeypatch.setattr(supabase_service, "client", legacy)
    sid = _session(app_client, visitor_id=VID, context={"consent_analytics": True})
    [row] = legacy.tables["tryon_sessions"]
    assert row["id"] == sid and "visitor_id" not in row and row["product_id"] == "miss-b-t-shirt-black"


# ---------------------------------------------------------------- track

def test_track_moves_handle_and_takes_numeric_id(app_client, fake_db):
    sid = _session(app_client, context={"consent_analytics": True})  # visitor id needs a consented session
    r = app_client.post("/api/events/track", json={
        "event_type": "size_recommended", "session_id": sid, "shop_domain": SHOP, "visitor_id": VID,
        "product_id": "Miss-B-T-Shirt-Black", "metadata": {"size": "m", "shopify_product_id": "16228905386314"}})
    assert r.status_code == 200, r.text
    [ev] = _row(fake_db, "analytics_events", event_type="size_recommended")
    assert ev["product_id"] == "16228905386314" and ev["product_handle"] == "miss-b-t-shirt-black"
    assert ev["visitor_id"] == VID


def test_track_handle_without_numeric_keeps_product_id(app_client, fake_db):
    app_client.post("/api/events/track", json={"event_type": "widget_opened", "shop_domain": SHOP,
                                               "product_id": "miss-b-t-shirt-black"})
    [ev] = _row(fake_db, "analytics_events", event_type="widget_opened")
    assert ev["product_id"] == "miss-b-t-shirt-black" and ev["product_handle"] == "miss-b-t-shirt-black"


@pytest.mark.parametrize("et,ok", [("size_chart_viewed", 200), ("mcp_recommend_size", 200), ("quiz_answer", 200),
                                   ("cart_add_confirmed", 422), ("cart_add_failed", 422)])
def test_track_enum(app_client, et, ok):
    assert app_client.post("/api/events/track", json={"event_type": et, "shop_domain": SHOP}).status_code == ok


def test_track_before_migration_013(app_client, monkeypatch):
    from app.services.supabase import supabase_service
    legacy = FakeClient(legacy=True)
    monkeypatch.setattr(supabase_service, "client", legacy)
    legacy.tables["brands"].append({"id": "b", "shopify_domain": SHOP})
    r = app_client.post("/api/events/track", json={"event_type": "widget_opened", "shop_domain": SHOP,
                                                   "visitor_id": VID, "product_id": "h-1"})
    assert r.status_code == 200
    assert "visitor_id" not in legacy.tables["analytics_events"][0]


# ---------------------------------------------------------------- body-inputs

def _body(sid, **kw):
    return {"session_id": sid, "shop_domain": SHOP, "source": "quiz", "consent_analytics": True,
            "gender": "female", "height_cm": 168, "weight_kg": 61, "age_band": "25-34",
            "shape": {"chest": 0, "belly": -1, "hips": 1}, "fit_preference": "slim",
            "estimate": {"chest_cm": 88, "waist_cm": 70, "hips_cm": 98}} | kw


def test_body_inputs_stored_and_upserted(app_client, fake_db):
    sid = _session(app_client, visitor_id=VID, context={"consent_analytics": True})
    assert app_client.post("/api/events/body-inputs", json=_body(sid)).status_code == 204
    assert app_client.post("/api/events/body-inputs", json=_body(sid, weight_kg=63)).status_code == 204
    [row] = fake_db.tables["session_body_inputs"]
    assert row["weight_kg"] == 63 and row["fit_preference"] == "tight" and row["visitor_id"] == VID
    assert row["shape"] == {"chest": 0, "belly": -1, "hips": 1} and row["user_id"] is None


def test_body_inputs_missing_consent(app_client, fake_db):
    sid = _session(app_client)
    for consent in (False, None):
        body = _body(sid)
        body["consent_analytics"] = consent
        assert app_client.post("/api/events/body-inputs", json=body).status_code == 204
    assert fake_db.tables["session_body_inputs"] == []


@pytest.mark.parametrize("minor", [{"age_band": "<18"}, {"age_band": "15-24"}, {"age": 16, "age_band": None}])
def test_body_inputs_under_18_store_nothing_and_unlink(app_client, fake_db, minor):
    sid = _session(app_client, visitor_id=VID, context={"consent_analytics": True})
    app_client.post("/api/events/body-inputs", json=_body(sid))  # an adult answer first
    assert len(fake_db.tables["session_body_inputs"]) == 1
    assert app_client.post("/api/events/body-inputs", json=_body(sid, **minor)).status_code == 204
    assert fake_db.tables["session_body_inputs"] == []
    assert _row(fake_db, "tryon_sessions", id=sid)[0]["visitor_id"] is None
    # nothing is linked to the session afterwards
    app_client.post("/api/events/body-inputs", json=_body(sid))
    app_client.post("/api/events/interactions", content=json.dumps(
        {"shop": SHOP, "sid": sid, "surface": "pdp", "points": [{"k": "click"}]}))
    assert fake_db.tables["session_body_inputs"] == []
    # review #7/#9: the points may stay, but nothing links them to the minor's session
    assert all(p["session_id"] is None and p["visitor_id"] is None for p in fake_db.tables["interaction_points"])


@pytest.mark.parametrize("bad", [{"height_cm": 300}, {"weight_kg": 10}, {"gender": "x"}, {"fit_preference": "baggy"},
                                 {"shape": {"chest": 2}}, {"session_id": "nope"}, {"source": "guess"},
                                 {"height_cm": float("nan")}])
def test_body_inputs_validation(app_client, bad):
    body = _body(str(uuid.uuid4()), **bad)
    r = app_client.post("/api/events/body-inputs", content=json.dumps(body, allow_nan=True),
                        headers={"Content-Type": "application/json"})
    assert r.status_code == 422


def test_body_inputs_unknown_shop_or_foreign_session(app_client, fake_db):
    sid = _session(app_client)
    assert app_client.post("/api/events/body-inputs", json=_body(sid, shop_domain="evil.myshopify.com")).status_code == 204
    assert app_client.post("/api/events/body-inputs", json=_body(str(uuid.uuid4()))).status_code == 204
    assert fake_db.tables["session_body_inputs"] == []


def test_body_inputs_user_id_only_when_proven(app_client, fake_db):
    from app.services import widget_token as wt
    sid = _session(app_client)
    uid = str(uuid.uuid4())
    app_client.post("/api/events/body-inputs", json=_body(sid, user_id=uid))
    assert fake_db.tables["session_body_inputs"][0]["user_id"] is None
    app_client.post("/api/events/body-inputs", json=_body(sid, user_id=uid), headers={"X-Widget-Token": wt.issue(uid)})
    assert fake_db.tables["session_body_inputs"][0]["user_id"] == uid


# ---------------------------------------------------------------- interactions

def _points(n, **p):
    return [{"k": "click", "el": "size_button:m", "x": 0.5, "y": 0.25, "t": 1200} | p for _ in range(n)]


def test_interactions_stored(app_client, fake_db):
    sid = _session(app_client)
    body = {"shop": SHOP, "sid": sid, "vid": VID, "product_id": "16228905386314", "surface": "pdp",
            "points": _points(3) + [{"k": "scroll", "v": 0.8}, {"k": "teleport"}, {"k": "click", "x": 3}]}
    r = app_client.post("/api/events/interactions", content=json.dumps(body), headers={"Content-Type": "text/plain"})
    assert r.status_code == 204
    rows = fake_db.tables["interaction_points"]
    assert len(rows) == 4  # bad points dropped one by one
    assert rows[0]["element"] == "size_button:m" and rows[3]["value"] == 0.8


@pytest.mark.parametrize("body", [
    {"shop": SHOP, "surface": "pdp", "points": _points(201)},              # too many points
    {"shop": "unknown.myshopify.com", "surface": "pdp", "points": _points(1)},
    {"shop": SHOP, "surface": "email", "points": _points(1)},
    {"shop": SHOP, "surface": "pdp", "points": "click"},
])
def test_interactions_dropped(app_client, fake_db, body):
    assert app_client.post("/api/events/interactions", content=json.dumps(body)).status_code == 204
    assert fake_db.tables["interaction_points"] == []


def test_interactions_oversize_and_garbage(app_client, fake_db):
    big = json.dumps({"shop": SHOP, "surface": "pdp", "points": _points(1, el="a" * 64), "pad": "x" * 33000})
    for raw in (big, "not json", "", "[]", "\xff\xfe"):
        assert app_client.post("/api/events/interactions", content=raw).status_code == 204
    assert fake_db.tables["interaction_points"] == []


# ---------------------------------------------------------------- consent

def test_consent_logged_only_on_change(app_client, fake_db):
    def send(**kw):
        body = {"shop": SHOP, "vid": VID, "analytics": True, "marketing": False, "region": "NL"} | kw
        assert app_client.post("/api/events/consent", content=json.dumps(body)).status_code == 204
    send(); send(); send(analytics=False); send(analytics=False); send()
    assert [r["analytics"] for r in fake_db.tables["consent_log"]] == [True, False, True]


@pytest.mark.parametrize("body", [{"shop": SHOP, "vid": "bad", "analytics": True},
                                  {"shop": SHOP, "vid": VID, "analytics": "yes"},
                                  {"shop": "nope.myshopify.com", "vid": VID, "analytics": True}])
def test_consent_dropped(app_client, fake_db, body):
    assert app_client.post("/api/events/consent", content=json.dumps(body)).status_code == 204
    assert fake_db.tables["consent_log"] == []


# ---------------------------------------------------------------- store-beacon

def test_store_beacon_types_dedupe_and_session_join(app_client, fake_db):
    sid = _session(app_client, context={"consent_analytics": True})  # attach needs a consented session
    def send(**kw):
        body = {"shop": SHOP, "vid": VID, "product_id": "16228905386314"} | kw
        assert app_client.post("/api/events/store-beacon", content=json.dumps(body)).status_code == 204
    send(t="visit"); send(t="visit")
    send(t="cart_ok", sid=sid, variant_id="64440860475722", size="M")
    send(t="cart_ok", sid=sid, variant_id="64440860475722", size="M")
    send(t="cart_fail", sid=str(uuid.uuid4()))  # unknown session: the beacon counts, the id is dropped
    types = [e["event_type"] for e in fake_db.tables["analytics_events"]]
    assert types.count("store_visit") == 1 and types.count("store_cart_ok") == 2 and types.count("store_cart_fail") == 1
    ok = _row(fake_db, "analytics_events", event_type="store_cart_ok")[0]
    assert ok["session_id"] == sid and ok["variant_id"] == "64440860475722" and ok["event_data"]["size"] == "M"
    assert _row(fake_db, "tryon_sessions", id=sid)[0]["visitor_id"] == VID
    fail = _row(fake_db, "analytics_events", event_type="store_cart_fail")[0]
    # review #7: an unknown (or another shop's) session id is not stored anywhere
    assert "session_id" not in fail and "session_id" not in fail["event_data"]


@pytest.mark.parametrize("raw", ['{"t":"visit","shop":"%s","vid":"x"}' % SHOP,
                                 '{"t":"buy","shop":"%s","vid":"%s"}' % (SHOP, VID),
                                 '{"t":"visit","shop":"other.myshopify.com","vid":"%s"}' % VID,
                                 "x" * 3000, "{"])
def test_store_beacon_dropped(app_client, fake_db, raw):
    assert app_client.post("/api/events/store-beacon", content=raw).status_code == 204
    assert fake_db.tables["analytics_events"] == []


def test_beacons_never_raise_when_db_is_down(app_client, monkeypatch):
    from app.services.supabase import supabase_service

    class Down:
        def table(self, *_):
            raise RuntimeError("connection refused")
    monkeypatch.setattr(supabase_service, "client", Down())
    for path, body in (("store-beacon", {"t": "visit", "shop": SHOP, "vid": VID}),
                       ("interactions", {"shop": SHOP, "surface": "pdp", "points": [{"k": "tap"}]}),
                       ("consent", {"shop": SHOP, "vid": VID, "analytics": True}),
                       ("checkout-pixel", {"shop": SHOP, "vid": VID, "checkout_token": "abcdefgh12"})):
        assert app_client.post(f"/api/events/{path}", content=json.dumps(body)).status_code == 204


def test_store_beacon_rate_limited(app_client):
    codes = [app_client.post("/api/events/store-beacon", content="{}").status_code for _ in range(31)]
    assert codes[:30] == [204] * 30 and codes[30] == 429


# ---------------------------------------------------------------- ID-free counts (2026-12-05)

def test_count_beacon_stores_no_identifier(app_client, fake_db):
    body = {"t": "n", "shop": SHOP, "k": "widget_opened", "product_id": "7712345678901"}
    r = app_client.post("/api/events/store-beacon", content=json.dumps(body),
                        headers={"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Mobile/15E148",
                                 "X-Forwarded-For": "203.0.113.9"})
    assert r.status_code == 204
    [e] = [e for e in fake_db.tables["analytics_events"] if e["event_type"] == "store_count_widget_opened"]
    assert e.get("visitor_id") is None and e.get("session_id") is None
    assert e.get("ip_address") is None and e.get("user_agent") is None
    assert e["event_data"] == {"device_class": "mobile"}
    assert e["product_id"] == "7712345678901"


def test_count_beacon_refuses_identifiers_unknown_kinds_and_shops(app_client, fake_db):
    bad = [
        {"t": "n", "shop": SHOP, "k": "widget_opened", "vid": "v_abcdef123456"},
        {"t": "n", "shop": SHOP, "k": "widget_opened", "sid": "d76f89db-7f78-49c2-bb8d-62d92622f67d"},
        {"t": "n", "shop": SHOP, "k": "quiz_answer"},
        {"t": "n", "shop": "unknown-store.myshopify.com", "k": "pdp_view"},
    ]
    for body in bad:
        assert app_client.post("/api/events/store-beacon", content=json.dumps(body)).status_code == 204
    assert not [e for e in fake_db.tables["analytics_events"] if e["event_type"].startswith("store_count_")]
