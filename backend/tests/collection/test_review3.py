"""Third review (2026-12-06): reproductions written before the fixes."""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from tests.collection.conftest import PEPPER, SHOP, load_fixture, post_webhook, sign
from app.services.collection import attribution as A

OTHER = "other-shop.myshopify.com"
VID = "v_abcdefgh1234"
S1 = "11111111-1111-4111-8111-111111111111"
NOW = datetime(2026, 12, 5, tzinfo=timezone.utc)


def _order():
    return load_fixture("order_18701940949322.json")  # one line, ordered 2026-11-29T17:42:46+01:00


def _pid(order):
    return str(order["line_items"][0]["product_id"])


def _sess(sid=S1, shop=SHOP, pid=None, created="2026-11-29T15:00:00+00:00", **kw):
    return {"id": sid, "shop_domain": shop, "shopify_product_id": pid, "created_at": created, "is_minor": False} | kw


def _paid(client, order):
    assert post_webhook(client, "orders-paid", order, "orders/paid").status_code == 200


def _new_session(client, consent="omit", **body):
    ctx = {} if consent == "omit" else {"consent_analytics": consent}
    r = client.post("/api/events/tryon-session", json={"shop_domain": SHOP, "product_id": "1234", "context": ctx} | body)
    assert r.status_code == 200, r.text
    return r.json()["session_id"]


# ---------------------------------------------------------------- N1 tri-state consent

@pytest.mark.parametrize("consent,stored", [("omit", None), (None, None), (False, False), (True, True)])
def test_n1_session_stores_tristate(app_client, fake_db, consent, stored):
    sid = _new_session(app_client, consent, visitor_id=VID)
    [row] = fake_db.tables["tryon_sessions"]
    assert row.get("consent_analytics") is stored and row["id"] == sid
    assert (row.get("visitor_id") == VID) is (stored is True)


def _consent(client, sid, analytics, **kw):
    body = {"session_id": sid, "shop_domain": SHOP, "analytics": analytics} | kw
    return client.post("/api/events/session-consent", json=body)


def test_n1_session_consent_upgrades_null_once(app_client, fake_db):
    sid = _new_session(app_client)
    assert _consent(app_client, sid, True, visitor_id=VID).status_code == 204
    row = fake_db.tables["tryon_sessions"][0]
    assert row["consent_analytics"] is True and row["visitor_id"] == VID
    _consent(app_client, sid, False)  # explicit refusal still wins
    assert row["consent_analytics"] is False and row["visitor_id"] is None
    _consent(app_client, sid, True, visitor_id=VID)  # never back from a refusal
    assert row["consent_analytics"] is False and row["visitor_id"] is None


def test_n1_session_consent_guards(app_client, fake_db):
    fake_db.tables["tryon_sessions"] += [_sess(S1, shop=OTHER, consent_analytics=None),
                                         _sess("22222222-2222-4222-8222-222222222222", consent_analytics=None, is_minor=True)]
    assert _consent(app_client, S1, True, visitor_id=VID).status_code == 204  # other shop's session
    assert _consent(app_client, "22222222-2222-4222-8222-222222222222", True).status_code == 204  # minor
    assert all(s.get("consent_analytics") is None and not s.get("visitor_id") for s in fake_db.tables["tryon_sessions"])
    assert _consent(app_client, "nope", True).status_code == 422
    codes = [_consent(app_client, S1, True).status_code for _ in range(31)]
    assert codes[-1] == 429


def test_n1_session_created_before_consent_then_upgraded_links(app_client, fake_db):
    order = _order()
    sid = _new_session(app_client, shopify_product_id=_pid(order))
    fake_db.tables["tryon_sessions"][0]["created_at"] = "2026-11-29T15:00:00+00:00"
    _consent(app_client, sid, True, visitor_id=VID)
    order["note_attributes"] += [{"name": "_tryon_session_ids", "value": sid}, {"name": "_tryon_visitor_id", "value": VID}]
    _paid(app_client, order)
    [row] = fake_db.tables["order_lines"]
    assert row["attribution"] == "cart_session" and row["session_id"] == sid and row["visitor_id"] == VID


def test_n1_null_session_with_line_property_links():
    """Consent-aware widget line (marked _tryon_c=1); unmarked lines: test_review4."""
    order = _order()
    order["line_items"][0]["properties"] += [{"name": "_tryon_session_id", "value": S1},
                                             {"name": "_tryon_c", "value": "1"}]
    [row] = A.build_order_lines(order, {S1: _sess(pid=_pid(order), consent_analytics=None)}, [], NOW, shop_domain=SHOP)
    assert row["attribution"] == "line_property"


def test_n1_null_cart_session_links_same_cart():
    """Same-cart rule (Revan, 2026-12-16): a consent-unknown session in this order's own cart
    attributes links without a consent_log row (was: needed one)."""
    order = _order()
    order["note_attributes"] += [{"name": "_tryon_session_ids", "value": S1}, {"name": "_tryon_visitor_id", "value": VID}]
    sessions = {S1: _sess(pid=_pid(order), consent_analytics=None)}
    [row] = A.build_order_lines(order, sessions, [], NOW, shop_domain=SHOP)
    assert row["attribution"] == "cart_session"
    [row] = A.build_order_lines(order, sessions, [], NOW, shop_domain=SHOP, consented_visitors={VID})
    assert row["attribution"] == "cart_session"


def test_n1_null_session_upgraded_by_consent_log_end_to_end(app_client, fake_db):
    order = _order()
    order["note_attributes"] += [{"name": "_tryon_session_ids", "value": S1}, {"name": "_tryon_visitor_id", "value": VID}]
    fake_db.tables["tryon_sessions"].append(_sess(pid=_pid(order), consent_analytics=None))
    fake_db.tables["consent_log"].append({"id": 1, "shop_domain": SHOP, "visitor_id": VID, "analytics": True,
                                          "created_at": "2026-11-29T14:00:00+00:00"})
    _paid(app_client, order)
    assert fake_db.tables["order_lines"][0]["attribution"] == "cart_session"


@pytest.mark.parametrize("via", ["line_property", "cart"])
def test_n1_explicit_false_never_links(via):
    order = _order()
    if via == "line_property":
        order["line_items"][0]["properties"].append({"name": "_tryon_session_id", "value": S1})
    else:
        order["note_attributes"] += [{"name": "_tryon_session_ids", "value": S1}, {"name": "_tryon_visitor_id", "value": VID}]
    [row] = A.build_order_lines(order, {S1: _sess(pid=_pid(order), consent_analytics=False, visitor_id=VID)},
                                [_sess(pid=_pid(order), consent_analytics=False, visitor_id=VID)], NOW,
                                shop_domain=SHOP, consented_visitors={VID})
    assert row["attribution"] == "none" and row["session_id"] is None


def test_n1_la_fam_legacy_line_property_links(app_client, fake_db):
    """Live extension la-fam-11: no consent message, so the session stays null, and the
    widget writes _tryon_session_id on every line. Same-cart rule (2026-12-16): the line's own
    session id links, consent unknown."""
    data = load_fixture("sessions_linked.json")
    for sid, d in data.items():
        fake_db.tables["tryon_sessions"].append(dict(d["session"]) | {"consent_analytics": None})
    _paid(app_client, load_fixture("order_18714998866250.json"))
    rows = {r["line_id"]: r for r in fake_db.tables["order_lines"]}
    assert rows["49651198361930"]["attribution"] == "line_property"


def test_n1_track_null_session_keeps_session_drops_visitor(app_client, fake_db):
    sid = _new_session(app_client)
    app_client.post("/api/events/track", json={"event_type": "widget_opened", "shop_domain": SHOP,
                                               "session_id": sid, "visitor_id": VID})
    [ev] = fake_db.tables["analytics_events"]
    assert ev["session_id"] == sid and ev.get("visitor_id") is None


# ---------------------------------------------------------------- #4 gap: /track shop and brand

def test_r4gap_track_without_shop_takes_session_shop(app_client, fake_db):
    sid = _new_session(app_client, consent=True)
    app_client.post("/api/events/track", json={"event_type": "widget_opened", "session_id": sid})
    [ev] = fake_db.tables["analytics_events"]
    assert ev["shop_domain"] == SHOP and ev["brand_id"] == "a3e127f6-d606-44ae-9d9d-779e8c82c2ec"


def test_r4gap_track_without_any_shop_not_stored(app_client, fake_db):
    r = app_client.post("/api/events/track", json={"event_type": "widget_opened", "brand_id": str(uuid.uuid4())})
    assert r.status_code == 200 and fake_db.tables["analytics_events"] == []


def test_r4gap_track_foreign_brand_id_ignored(app_client, fake_db):
    app_client.post("/api/events/track", json={"event_type": "widget_opened", "shop_domain": SHOP,
                                               "brand_id": str(uuid.uuid4())})
    assert fake_db.tables["analytics_events"][0]["brand_id"] == "a3e127f6-d606-44ae-9d9d-779e8c82c2ec"


# ---------------------------------------------------------------- #7 gap: store-beacon visitor ids

def test_r7gap_beacon_with_unconsented_sid_drops_vid(app_client, fake_db):
    fake_db.tables["tryon_sessions"].append(_sess(consent_analytics=None))
    app_client.post("/api/events/store-beacon", content=json.dumps({"t": "used", "shop": SHOP, "vid": VID, "sid": S1}))
    [ev] = fake_db.tables["analytics_events"]
    assert ev.get("visitor_id") is None and "visitor_id" not in ev["event_data"]
    assert fake_db.tables["tryon_sessions"][0].get("visitor_id") is None


def test_r7gap_beacon_null_sid_with_consent_log_keeps_vid(app_client, fake_db):
    fake_db.tables["tryon_sessions"].append(_sess(consent_analytics=None))
    fake_db.tables["consent_log"].append({"id": 1, "shop_domain": SHOP, "visitor_id": VID, "analytics": True,
                                          "created_at": "2026-11-29T14:00:00+00:00"})
    app_client.post("/api/events/store-beacon", content=json.dumps({"t": "used", "shop": SHOP, "vid": VID, "sid": S1}))
    assert fake_db.tables["analytics_events"][0]["visitor_id"] == VID


# ---------------------------------------------------------------- N3 durability

def _redact(client, cid=1, request_id=None, topic="customers/redact"):
    payload = {"shop_domain": SHOP, "customer": {"id": cid, "email": "a@example.test"}, "orders_to_redact": []}
    if request_id:
        payload["data_request"] = {"id": request_id}
    return post_webhook(client, "compliance", payload, topic)


def test_n3_dedupe_by_request_id_and_payload(app_client, fake_db):
    _redact(app_client, request_id=5, topic="customers/data_request")
    _redact(app_client, request_id=5, topic="customers/data_request")
    _redact(app_client)
    _redact(app_client)
    _redact(app_client, cid=2)
    topics = [(r["topic"], r.get("request_id")) for r in fake_db.tables["compliance_requests"]]
    assert topics == [("customers/data_request", "5"), ("customers/redact", None), ("customers/redact", None)]


def test_n3_lease_prevents_double_run(app_client, fake_db, monkeypatch):
    from app.services.collection import compliance
    from app.services.supabase import supabase_service
    row_id = compliance.record("customers/redact", SHOP, {"customer": {"id": 1}, "orders_to_redact": []})
    calls = []
    real = supabase_service.redact_customer

    def slow(*a, **k):
        calls.append(1)
        assert compliance.process_once(row_id) is False  # a second worker finds it leased
        return real(*a, **k)
    monkeypatch.setattr(supabase_service, "redact_customer", slow)
    assert compliance.process_once(row_id) is True
    assert len(calls) == 1
    # an expired lease (worker died) is taken over
    row = fake_db.tables["compliance_requests"][0]
    row.update({"status": "processing", "processing_until": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()})
    assert compliance.process_once(row_id) is True


def test_n3_alert_logged_and_health_count(app_client, fake_db, monkeypatch, caplog):
    from app.services.collection import compliance
    from app.services.supabase import supabase_service
    monkeypatch.setattr(compliance, "RETRY_DELAYS", (0,))
    monkeypatch.setattr(supabase_service, "redact_customer", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    with caplog.at_level(logging.ERROR):
        _redact(app_client)
    assert any("[COMPLIANCE-ALERT]" in r.getMessage() and r.levelno == logging.ERROR for r in caplog.records)
    h = app_client.get("/health/compliance").json()
    assert h["failed"] == 1 and h["status"] == "degraded"


def test_n3_sweeper_runs_open_requests(app_client, fake_db, monkeypatch):
    import asyncio
    from app.services.collection import compliance, jobs
    row_id = compliance.record("customers/redact", SHOP, {"customer": {"id": 1}, "orders_to_redact": []})
    stop = asyncio.Event()

    async def go():
        task = asyncio.create_task(jobs.sweeper_loop(stop, interval=0.01))
        await asyncio.sleep(0.2)
        stop.set()
        await asyncio.wait_for(task, 2)
    asyncio.run(go())
    assert fake_db.tables["compliance_requests"][0]["status"] == "done"


# ---------------------------------------------------------------- N4 retention + identifiers

def test_n4_purge_runs_once_a_day(app_client, fake_db):
    from app.services.collection import jobs
    jobs._LAST_PURGE = None
    assert jobs.maybe_purge(now=NOW) is True
    assert jobs.maybe_purge(now=NOW + timedelta(hours=1)) is False      # in-memory guard
    jobs._LAST_PURGE = None                                                # another replica / restart
    assert jobs.maybe_purge(now=NOW + timedelta(hours=2)) is False      # guard row
    jobs._LAST_PURGE = None
    assert jobs.maybe_purge(now=NOW + timedelta(hours=25)) is True
    assert fake_db.rpc_calls == ["purge_expired_pipeline_data", "purge_expired_pipeline_data"]


def test_n4_identifiers_cleared_after_processing(app_client, fake_db):
    _redact(app_client, cid=42)
    [row] = fake_db.tables["compliance_requests"]
    assert row["status"] == "done" and row.get("customer_id") is None
    text = json.dumps(row.get("payload"))
    assert "email_hash" not in text and "42" not in text and "user_id" not in text


# ---------------------------------------------------------------- N5 legacy URLs

def test_n5_legacy_url_uses_pending_row_and_background(app_client, fake_db, monkeypatch):
    from app.services.collection import compliance
    inline = []
    monkeypatch.setattr(compliance, "process_once", lambda rid: inline.append(rid) or True)
    body = json.dumps({"shop_domain": SHOP, "customer": {"id": 1}, "orders_to_redact": []}).encode()
    r = app_client.post("/api/shopify/webhooks/customers/redact", content=body,
                        headers={"X-Shopify-Hmac-Sha256": sign(body), "X-Shopify-Shop-Domain": SHOP})
    assert r.status_code == 200
    [row] = fake_db.tables["compliance_requests"]
    assert inline == [row["id"]]  # ran once, from the background task
    from app.api.routes import webhooks
    import inspect
    assert "process_once" not in inspect.getsource(webhooks._handle_compliance)


# ---------------------------------------------------------------- N6 minor path shop check

def test_n6_minor_flag_needs_matching_shop(app_client, fake_db):
    fake_db.tables["tryon_sessions"].append(_sess(shop=OTHER, consent_analytics=True, visitor_id=VID))
    fake_db.tables["session_body_inputs"].append({"session_id": S1, "shop_domain": OTHER, "source": "quiz"})
    app_client.post("/api/events/body-inputs", json={"session_id": S1, "shop_domain": SHOP, "source": "quiz",
                                                     "consent_analytics": True, "age_band": "<18"})
    assert fake_db.tables["tryon_sessions"][0]["is_minor"] is False
    assert fake_db.tables["tryon_sessions"][0]["visitor_id"] == VID
    assert fake_db.tables["session_body_inputs"]


# ---------------------------------------------------------------- N7 pixel without vid

def test_n7_pixel_sids_only_and_second_post_counted(app_client, fake_db, capsys):
    fake_db.tables["tryon_sessions"].append(_sess(consent_analytics=True))
    r = app_client.post("/api/events/checkout-pixel", content=json.dumps(
        {"shop": SHOP, "sids": [S1], "checkout_token": "ctok_123456789"}))
    assert r.status_code == 204
    [link] = fake_db.tables["checkout_links"]
    assert link["session_ids"] == [S1] and link.get("visitor_id") is None
    app_client.post("/api/events/checkout-pixel", content=json.dumps(
        {"shop": SHOP, "vid": VID, "sids": [S1], "checkout_token": "ctok_123456789"}))
    assert "ignored_second_reports=1" in capsys.readouterr().out
    empty = app_client.post("/api/events/checkout-pixel", content=json.dumps({"shop": SHOP, "checkout_token": "ctok_99999999"}))
    assert empty.status_code == 204 and len(fake_db.tables["checkout_links"]) == 1


# ---------------------------------------------------------------- N8 schema check + startup warning

def test_n8_check_schema_reports_missing(fake_db):
    import importlib
    from tests.collection.conftest import FakeClient
    check_schema = importlib.import_module("scripts.check_schema")
    assert check_schema.missing(FakeClient(legacy=False)) == []
    gone = check_schema.missing(FakeClient(legacy=True))
    assert "tryon_sessions.consent_analytics" in gone and "order_lines" in gone


def test_n8_startup_warns_without_proxy_secret(monkeypatch, caplog):
    from app.services.collection import jobs
    from app.config import get_settings
    monkeypatch.delenv("TRYON_PROXY_SECRET", raising=False)
    monkeypatch.setattr(get_settings(), "tryon_proxy_secret", "")  # backend/.env may set one
    with caplog.at_level(logging.WARNING):
        jobs.startup_warnings()
    assert any("TRYON_PROXY_SECRET" in r.getMessage() and r.levelno == logging.WARNING for r in caplog.records)
