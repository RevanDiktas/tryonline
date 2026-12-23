"""Second independent review (2026-12-05): one reproduction per finding, written before the fix."""
from __future__ import annotations

import copy
import json
import uuid
from datetime import datetime, timezone

import pytest

from tests.collection.conftest import PEPPER, SHOP, load_fixture, post_webhook, seed_linked_sessions
from app.services.collection import attribution as A
from app.services.collection.hashing import hash_email

OTHER = "other-shop.myshopify.com"
VID = "v_abcdefgh1234"
NOW = datetime(2026, 12, 5, tzinfo=timezone.utc)
S1 = "11111111-1111-4111-8111-111111111111"
S2 = "22222222-2222-4222-8222-222222222222"


def _order():
    """18701940949322: one line, striped longsleeve, ordered 2026-11-29T17:42:46+01:00."""
    return load_fixture("order_18701940949322.json")


def _pid(order):
    return str(order["line_items"][0]["product_id"])


def _sess(sid, shop=SHOP, pid=None, created="2026-11-29T15:00:00+00:00", **kw):
    return {"id": sid, "shop_domain": shop, "shopify_product_id": pid, "created_at": created,
            "consent_analytics": True, "is_minor": False} | kw


def _lines(db):
    return db.tables["order_lines"]


def _paid(client, order, shop=SHOP):
    r = post_webhook(client, "orders-paid", order, "orders/paid", shop=shop)
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- 1 line_property trust

def test_r1_line_property_from_another_shop_is_not_trusted(app_client, fake_db):
    order = _order()
    order["line_items"][0]["properties"].append({"name": "_tryon_session_id", "value": S1})
    fake_db.tables["tryon_sessions"].append(_sess(S1, shop=OTHER, pid=_pid(order),
                                                  events=None, size_recommended="xl"))
    _paid(app_client, order)
    [row] = _lines(fake_db)
    assert row["attribution"] == "none" and row["session_id"] is None and row["size_recommended"] is None


@pytest.mark.parametrize("session", [
    None,                                                                     # unknown session
    _sess(S1, pid="999"),                                                     # other product
    _sess(S1, pid="PID", created="2026-12-01T00:00:00+00:00"),                # after the order
    _sess(S1, pid="PID", created="2026-09-01T00:00:00+00:00"),                # outside the window
])
def test_r1_line_property_requires_shop_product_window(session):
    order = _order()
    order["line_items"][0]["properties"].append({"name": "_tryon_session_id", "value": S1})
    sessions = {}
    if session:
        session = dict(session)
        if session["shopify_product_id"] == "PID":
            session["shopify_product_id"] = _pid(order)
        sessions = {S1: session}
    [row] = A.build_order_lines(order, sessions, [], NOW, shop_domain=SHOP)
    assert row["attribution"] != "line_property" and row["session_id"] is None


def test_r1_session_fetch_is_shop_scoped(fake_db):
    from app.services.supabase import supabase_service
    fake_db.tables["tryon_sessions"] += [_sess(S1), _sess(S2, shop=OTHER)]
    got = supabase_service.get_tryon_sessions([S1, S2], "LA-FAM-AMS.myshopify.com")
    assert [s["id"] for s in got] == [S1]
    fake_db.tables["analytics_events"] += [
        {"id": "e1", "session_id": S1, "shop_domain": SHOP, "event_type": "size_recommended", "event_data": {"size": "m"}},
        {"id": "e2", "session_id": S1, "shop_domain": OTHER, "event_type": "size_recommended", "event_data": {"size": "xl"}},
    ]
    assert [e["id"] for e in supabase_service.get_recommendation_events([S1], SHOP)] == ["e1"]


# ---------------------------------------------------------------- 2 checkout pixel trust

def _pixel(client, **kw):
    body = {"shop": SHOP, "vid": VID, "sids": [S1], "checkout_token": "ctok_123456789"} | kw
    return client.post("/api/events/checkout-pixel", content=json.dumps(body))


def test_r2_pixel_cannot_claim_an_order_by_order_id(app_client, fake_db):
    order = _order()  # its checkout_token is not ctok_123456789
    fake_db.tables["tryon_sessions"].append(_sess(S1, pid=_pid(order), visitor_id=VID))
    _paid(app_client, order)
    _pixel(app_client, order_id=str(order["id"]))
    assert _lines(fake_db)[0]["attribution"] == "none"


def test_r2_pixel_first_writer_wins(app_client, fake_db):
    fake_db.tables["tryon_sessions"] += [_sess(S1, visitor_id=VID), _sess(S2, visitor_id="v_attacker_999")]
    _pixel(app_client)
    _pixel(app_client, vid="v_attacker_999", sids=[S2])
    [link] = fake_db.tables["checkout_links"]
    assert link["visitor_id"] == VID and link["session_ids"] == [S1]


def test_r2_pixel_drops_foreign_and_late_sessions(app_client, fake_db):
    order = _order()
    order["checkout_token"] = "ctok_123456789"
    fake_db.tables["tryon_sessions"] += [_sess(S1, shop=OTHER, pid=_pid(order), visitor_id=VID),
                                         _sess(S2, pid=_pid(order), visitor_id=VID, created="2026-11-30T00:00:00+00:00")]
    _pixel(app_client, sids=[S1, S2])
    assert fake_db.tables["checkout_links"][0].get("session_ids") in (None, [S2])  # S1 is another shop's
    _paid(app_client, order)
    [row] = _lines(fake_db)
    assert row["session_id"] is None  # S2 started after the order was placed


# ---------------------------------------------------------------- 3 visitor rung

def test_r3_page_viewer_without_widget_session_is_not_visitor():
    order = _order()
    order["note_attributes"].append({"name": "_tryon_visitor_id", "value": VID})
    [row] = A.build_order_lines(order, {}, [], NOW, shop_domain=SHOP)
    assert row["attribution"] == "none"


def test_r3_visitor_rung_keeps_session_null_for_other_product():
    order = _order()
    order["note_attributes"].append({"name": "_tryon_visitor_id", "value": VID})
    [row] = A.build_order_lines(order, {}, [_sess(S1, pid="999", visitor_id=VID)], NOW, shop_domain=SHOP)
    assert row["attribution"] == "visitor" and row["session_id"] is None and row["visitor_id"] == VID


# ---------------------------------------------------------------- 4 /track

def _make_session(fake_db, sid=S1, shop=SHOP, consent=True):
    fake_db.tables["tryon_sessions"].append(_sess(sid, shop=shop, consent_analytics=consent))
    return sid


def test_r4_track_unknown_shop_not_stored(app_client, fake_db):
    r = app_client.post("/api/events/track", json={"event_type": "widget_opened", "shop_domain": "nobody.myshopify.com"})
    assert r.status_code == 200 and fake_db.tables["analytics_events"] == []


def test_r4_track_session_of_another_shop_is_unlinked(app_client, fake_db):
    _make_session(fake_db, shop=OTHER)
    app_client.post("/api/events/track", json={"event_type": "size_recommended", "shop_domain": SHOP,
                                               "session_id": S1, "metadata": {"size": "xl"}})
    [ev] = fake_db.tables["analytics_events"]
    assert "session_id" not in ev
    assert fake_db.tables["tryon_sessions"][0].get("size_recommended") is None


@pytest.mark.parametrize("meta", [{f"k{i}": i for i in range(31)}, {"blob": "x" * 5000},
                                  {"deep": {"a": {"b": 1}}}, {"list": [{"a": 1}]}])
def test_r4_track_metadata_capped(app_client, meta):
    r = app_client.post("/api/events/track", json={"event_type": "widget_opened", "shop_domain": SHOP, "metadata": meta})
    assert r.status_code == 422


def test_r4_track_keeps_flat_scores(app_client, fake_db):
    r = app_client.post("/api/events/track", json={"event_type": "size_finder_estimate_shown", "shop_domain": SHOP,
                                                   "metadata": {"size": "l", "scores": {"L": 81, "M": 9}}})
    assert r.status_code == 200 and fake_db.tables["analytics_events"][0]["event_data"]["scores"] == {"L": 81, "M": 9}


def test_r4_track_unproven_user_id_dropped(app_client, fake_db):
    from app.services import widget_token as wt
    uid = str(uuid.uuid4())
    app_client.post("/api/events/track", json={"event_type": "widget_opened", "shop_domain": SHOP, "user_id": uid})
    assert "user_id" not in fake_db.tables["analytics_events"][-1]
    app_client.post("/api/events/track", json={"event_type": "widget_opened", "shop_domain": SHOP, "user_id": uid},
                    headers={"X-Widget-Token": wt.issue(uid)})
    assert fake_db.tables["analytics_events"][-1]["user_id"] == uid


def test_r4_forged_recommendation_after_order_ignored():
    order = _order()
    order["line_items"][0]["properties"].append({"name": "_tryon_session_id", "value": S1})
    events = [
        {"event_type": "size_recommended", "shop_domain": SHOP, "event_data": {"size": "m"}, "created_at": "2026-11-29T15:01:00+00:00"},
        {"event_type": "size_recommended", "shop_domain": SHOP, "event_data": {"size": "xxl"}, "created_at": "2026-11-30T09:00:00+00:00"},
        {"event_type": "size_recommended", "shop_domain": OTHER, "event_data": {"size": "xs"}, "created_at": "2026-11-29T15:02:00+00:00"},
        {"event_type": "size_selected", "shop_domain": SHOP, "event_data": {"size": "s"}, "created_at": "2026-11-29T15:03:00+00:00"},
    ]
    [row] = A.build_order_lines(order, {S1: _sess(S1, pid=_pid(order), events=events)}, [], NOW, shop_domain=SHOP)
    assert row["attribution"] == "line_property" and row["size_recommended"] == "M"


# ---------------------------------------------------------------- 5 /tryon-session

def test_r5_tryon_session_unknown_shop_refused(app_client, fake_db):
    r = app_client.post("/api/events/tryon-session", json={"shop_domain": "nobody.myshopify.com"})
    assert r.status_code == 403 and fake_db.tables["tryon_sessions"] == []


def test_r5_tryon_session_rate_limited(app_client):
    codes = [app_client.post("/api/events/tryon-session", json={"shop_domain": SHOP}).status_code for _ in range(31)]
    assert codes[-1] == 429 and codes[0] == 200


def test_r5_tryon_session_unproven_user_dropped(app_client, fake_db):
    app_client.post("/api/events/tryon-session", json={"shop_domain": SHOP, "user_id": str(uuid.uuid4())})
    assert fake_db.tables["tryon_sessions"][0].get("user_id") is None


# ---------------------------------------------------------------- 6 rate-limit key

def test_r6_spoofed_first_hop_does_not_change_key():
    from starlette.requests import Request
    from app.api.rate_limit import client_key

    def req(xff, **headers):
        h = [(b"x-forwarded-for", xff.encode())] + [(k.encode(), v.encode()) for k, v in headers.items()]
        return Request({"type": "http", "headers": h, "client": ("10.0.0.1", 1)})
    assert client_key(req("1.1.1.1, 203.0.113.9")) == client_key(req("2.2.2.2, 203.0.113.9")) == "203.0.113.9"
    assert client_key(req("9.9.9.9", **{"x-real-ip": "203.0.113.7"})) == "203.0.113.7"


def test_r6_proxy_address_needs_the_secret_and_sources_are_counted(monkeypatch, caplog):
    import logging
    from starlette.requests import Request
    from app.api import rate_limit as RL

    def req(path, **headers):
        h = [(k.replace("_", "-").encode(), v.encode()) for k, v in headers.items()]
        return Request({"type": "http", "path": path, "headers": h, "client": ("10.0.0.1", 1)})
    monkeypatch.setattr(RL, "_proxy_secret", lambda: "s3cret")
    shopper = {"x_tryon_client_ip": "198.51.100.20", "x_real_ip": "76.76.21.1"}
    assert RL.client_key(req("/api/events/track", x_tryon_proxy_secret="s3cret", **shopper)) == "198.51.100.20"
    assert RL.client_key(req("/api/events/track", x_tryon_proxy_secret="wrong", **shopper)) == "76.76.21.1"
    RL._sources.clear()
    monkeypatch.setattr(RL, "_sources_since", RL.time.monotonic() - RL.SOURCE_LOG_SECONDS - 1)
    with caplog.at_level(logging.WARNING, logger=RL.__name__):
        RL.client_key(req("/api/events/track", x_tryon_proxy_secret="s3cret", **shopper))
    assert "events:proxy=1" in caplog.text and "198.51.100.20" not in caplog.text   # counts only, no addresses


# ---------------------------------------------------------------- 7 consent enforced server-side

def test_r7_track_stores_no_raw_ua_or_ip(app_client, fake_db):
    app_client.post("/api/events/track", json={"event_type": "widget_opened", "shop_domain": SHOP},
                    headers={"User-Agent": "Mozilla/5.0 (iPhone)", "X-Forwarded-For": "198.51.100.4"})
    [ev] = fake_db.tables["analytics_events"]
    assert "user_agent" not in ev and "ip_address" not in ev


def test_r7_track_visitor_id_needs_consented_session(app_client, fake_db):
    _make_session(fake_db, S1, consent=False)
    _make_session(fake_db, S2, consent=True)
    for sid in (S1, S2, None):
        app_client.post("/api/events/track", json={"event_type": "widget_opened", "shop_domain": SHOP,
                                                   "session_id": sid, "visitor_id": VID})
    assert [e.get("visitor_id") for e in fake_db.tables["analytics_events"]] == [None, VID, None]


def test_r7_beacon_attach_visitor_needs_same_shop_and_consent(app_client, fake_db):
    _make_session(fake_db, S1, shop=OTHER)
    _make_session(fake_db, S2, consent=False)
    for sid in (S1, S2):
        app_client.post("/api/events/store-beacon", content=json.dumps({"t": "cart_ok", "shop": SHOP, "vid": VID, "sid": sid}))
    assert all(s.get("visitor_id") is None for s in fake_db.tables["tryon_sessions"])


def test_r7_interactions_unconsented_sid_loses_ids(app_client, fake_db):
    _make_session(fake_db, S1, consent=False)
    app_client.post("/api/events/interactions", content=json.dumps(
        {"shop": SHOP, "sid": S1, "vid": VID, "surface": "pdp", "points": [{"k": "tap"}]}))
    [p] = fake_db.tables["interaction_points"]
    assert p["session_id"] is None and p["visitor_id"] is None


# ---------------------------------------------------------------- 8 withdrawal

def test_r8_withdrawn_consent_before_order_ignored(app_client, fake_db):
    order = _order()
    order["note_attributes"] += [{"name": "_tryon_visitor_id", "value": VID}, {"name": "_tryon_session_ids", "value": S1}]
    fake_db.tables["tryon_sessions"].append(_sess(S1, pid=_pid(order), visitor_id=VID))
    fake_db.tables["consent_log"] += [
        {"id": 1, "shop_domain": SHOP, "visitor_id": VID, "analytics": True, "created_at": "2026-11-29T14:00:00+00:00"},
        {"id": 2, "shop_domain": SHOP, "visitor_id": VID, "analytics": False, "created_at": "2026-11-29T16:00:00+00:00"},
    ]
    _paid(app_client, order)
    [row] = _lines(fake_db)
    assert row["attribution"] == "none" and row["visitor_id"] is None and row["session_id"] is None


def test_r8_consent_regranted_before_order_counts(app_client, fake_db):
    order = _order()
    order["note_attributes"] += [{"name": "_tryon_session_ids", "value": S1}]
    fake_db.tables["tryon_sessions"].append(_sess(S1, pid=_pid(order), visitor_id=VID))
    fake_db.tables["consent_log"] += [
        {"id": 1, "shop_domain": SHOP, "visitor_id": VID, "analytics": False, "created_at": "2026-11-28T14:00:00+00:00"},
        {"id": 2, "shop_domain": SHOP, "visitor_id": VID, "analytics": True, "created_at": "2026-11-29T15:30:00+00:00"},
    ]
    _paid(app_client, order)
    assert _lines(fake_db)[0]["attribution"] == "cart_session"


# ---------------------------------------------------------------- 9 minors persisted

def test_r9_minor_flag_persists_across_restart(app_client, fake_db):
    from app.api.routes import events
    order = _order()
    order["line_items"][0]["properties"].append({"name": "_tryon_session_id", "value": S1})
    fake_db.tables["tryon_sessions"].append(_sess(S1, pid=_pid(order), visitor_id=VID))
    app_client.post("/api/events/body-inputs", json={"session_id": S1, "shop_domain": SHOP, "source": "quiz",
                                                     "consent_analytics": True, "age_band": "<18"})
    assert fake_db.tables["tryon_sessions"][0]["is_minor"] is True
    events._MINOR_SESSIONS.clear()  # a restart, or another replica
    app_client.post("/api/events/interactions", content=json.dumps({"shop": SHOP, "sid": S1, "surface": "pdp", "points": [{"k": "tap"}]}))
    app_client.post("/api/events/track", json={"event_type": "widget_opened", "shop_domain": SHOP, "session_id": S1})
    app_client.post("/api/events/body-inputs", json={"session_id": S1, "shop_domain": SHOP, "source": "quiz",
                                                     "consent_analytics": True, "age_band": "25-34"})
    assert fake_db.tables["interaction_points"] == [] or fake_db.tables["interaction_points"][0]["session_id"] is None
    assert fake_db.tables["session_body_inputs"] == []
    assert all(e.get("session_id") != S1 for e in fake_db.tables["analytics_events"])
    _paid(app_client, order)
    assert _lines(fake_db)[0]["attribution"] == "none"


def test_r9_minor_session_never_links_in_pure_attribution():
    order = _order()
    order["line_items"][0]["properties"].append({"name": "_tryon_session_id", "value": S1})
    [row] = A.build_order_lines(order, {S1: _sess(S1, pid=_pid(order), is_minor=True)}, [], NOW, shop_domain=SHOP)
    assert row["attribution"] == "none" and row["session_id"] is None


# ---------------------------------------------------------------- 13 redact via accounts

def test_r13_redact_finds_account_data_without_order_lines(app_client, fake_db):
    uid = str(uuid.uuid4())
    email = "Shopper.Account@Example.test"
    fake_db.tables["users"].append({"id": uid, "email": email.lower()})
    fake_db.tables["tryon_sessions"].append(_sess(S1, user_id=uid, visitor_id=VID))
    fake_db.tables["tryon_sessions"].append(_sess(S2, shop=OTHER, user_id=uid))
    fake_db.tables["analytics_events"] += [
        {"id": "a", "session_id": S1, "shop_domain": SHOP, "user_id": uid, "event_type": "widget_opened", "ip_address": "1.2.3.4"},
        {"id": "b", "session_id": S2, "shop_domain": OTHER, "user_id": uid, "event_type": "widget_opened"},
    ]
    fake_db.tables["session_body_inputs"].append({"session_id": S1, "shop_domain": SHOP, "user_id": uid, "source": "quiz"})
    fake_db.tables["shopper_brand_stats"].append({"shop_domain": SHOP, "shopper_key": f"u:{uid}"})
    fake_db.tables["quiz_profiles"].append({"user_id": uid, "shop_domain": SHOP})
    payload = {"shop_domain": SHOP, "customer": {"id": 123, "email": email}, "orders_to_redact": []}
    assert post_webhook(app_client, "compliance", payload, "customers/redact").status_code == 200
    # deleted or anonymised: nothing in this shop still points at the account
    assert not [s for s in fake_db.tables["tryon_sessions"] if s["shop_domain"] == SHOP and s.get("user_id") == uid]
    assert not [e for e in fake_db.tables["analytics_events"] if e["shop_domain"] == SHOP and
                (e.get("user_id") == uid or e.get("ip_address"))]
    ev = {e["id"]: e for e in fake_db.tables["analytics_events"]}
    assert ev["b"]["user_id"] == uid  # another merchant's data is not this merchant's to erase
    assert [s["id"] for s in fake_db.tables["tryon_sessions"] if s["shop_domain"] == OTHER] == [S2]
    assert fake_db.tables["session_body_inputs"] == [] and fake_db.tables["shopper_brand_stats"] == []
    assert fake_db.tables["quiz_profiles"]  # the account's own profile: TryOn is controller, not the merchant


# ---------------------------------------------------------------- 14 compliance is durable

def test_r14_request_recorded_then_processed(app_client, fake_db):
    payload = {"shop_domain": SHOP, "customer": {"id": 1, "email": "a@example.test"}, "orders_to_redact": []}
    assert post_webhook(app_client, "compliance", payload, "customers/redact").status_code == 200
    [rec] = fake_db.tables["compliance_requests"]
    assert rec["status"] == "done" and rec["attempts"] == 1 and rec["processed_at"]
    assert "a@example.test" not in json.dumps(rec["payload"])
    assert "email_hash" not in json.dumps(rec["payload"])  # round 3 N4: cleared once processed
    # while pending, the record holds the hash (never the email) so a retry can match by it
    from app.services.collection import compliance
    rid = compliance.record("customers/redact", SHOP, {"customer": {"id": 7, "email": "b@example.test"}})
    pending = compliance.supabase_service.get_compliance_request(rid)
    assert pending["payload"]["customer"]["email_hash"] == hash_email("b@example.test", PEPPER)
    assert "b@example.test" not in json.dumps(pending)


def test_r14_failure_retried_and_visible(app_client, fake_db, monkeypatch):
    from app.services.supabase import supabase_service
    from app.services.collection import compliance

    monkeypatch.setattr(compliance, "RETRY_DELAYS", (0, 0, 0))
    calls = {"n": 0}

    def boom(*a, **k):
        calls["n"] += 1
        raise RuntimeError("db down")
    real = supabase_service.redact_customer
    monkeypatch.setattr(supabase_service, "redact_customer", boom)
    payload = {"shop_domain": SHOP, "customer": {"id": 1}, "orders_to_redact": [5]}
    assert post_webhook(app_client, "compliance", payload, "customers/redact").status_code == 200
    [rec] = fake_db.tables["compliance_requests"]
    assert rec["status"] == "failed" and "db down" in rec["last_error"] and rec["attempts"] == calls["n"] == 3
    # NOT monkeypatch.undo(): that would also restore the real Supabase client
    monkeypatch.setattr(supabase_service, "redact_customer", real)
    import sys
    from pathlib import Path
    # Not `from conftest import BACKEND`: with the whole suite collected, "conftest" may be
    # the intelligence suite's module, where BACKEND is a str.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
    import process_compliance
    # Backed off after the in-process attempts (R4-7): not due yet, then due.
    assert process_compliance.run(limit=10) == {"done": 0, "failed": 0}
    assert rec["processing_until"]
    rec["processing_until"] = "2000-01-01T00:00:00"
    assert process_compliance.run(limit=10) == {"done": 1, "failed": 0}
    assert fake_db.tables["compliance_requests"][0]["status"] == "done"
    assert fake_db.tables["compliance_requests"][0]["attempts"] == 4


# ---------------------------------------------------------------- 15 exports

def test_r15_export_stripped_and_fetchable_once(app_client, fake_db):
    from app.api.deps import get_brand_owner_shop
    import app.main as main
    seed_linked_sessions(fake_db)
    order = load_fixture("order_18714998866250.json")
    _paid(app_client, order)
    fake_db.tables["consent_log"].append({"id": 9, "shop_domain": SHOP, "visitor_id": VID, "analytics": True,
                                          "user_agent": "UA", "ip_address": "1.2.3.4"})
    payload = {"shop_domain": SHOP, "customer": {"id": order["customer"]["id"], "email": order["email"]},
               "orders_requested": [order["id"]], "data_request": {"id": 77}}
    post_webhook(app_client, "compliance", payload, "customers/data_request")
    [rec] = fake_db.tables["compliance_requests"]
    text = json.dumps(rec["export"])
    assert rec["export"]["order_lines"] and "ip_address" not in text and "user_agent" not in text
    assert order["email"] not in text and order["email"] not in json.dumps(rec["payload"])
    main.app.dependency_overrides[get_brand_owner_shop] = lambda: SHOP
    try:
        r = app_client.get("/api/brand/compliance-exports")
        assert r.status_code == 200 and r.json()["exports"][0]["request_id"] == "77"
        assert fake_db.tables["compliance_requests"][0]["fetched_at"]
        assert app_client.get("/api/brand/compliance-exports").json()["exports"] == []
        main.app.dependency_overrides[get_brand_owner_shop] = lambda: OTHER
        assert app_client.get("/api/brand/compliance-exports").json()["exports"] == []
    finally:
        main.app.dependency_overrides.pop(get_brand_owner_shop, None)


def test_r14_redelivered_redact_is_idempotent(app_client, fake_db):
    seed_linked_sessions(fake_db)
    order = load_fixture("order_18714998866250.json")
    _paid(app_client, order)
    payload = {"shop_domain": SHOP, "customer": {"id": order["customer"]["id"], "email": order["email"]},
               "orders_to_redact": [order["id"]]}
    for _ in range(2):
        assert post_webhook(app_client, "compliance", payload, "customers/redact").status_code == 200
    recs = fake_db.tables["compliance_requests"]
    assert [r["status"] for r in recs] == ["done"]  # round 3 N3: the redelivery is deduped
    assert recs[0]["export"]["order_lines"] == 2
    assert _lines(fake_db) == []
