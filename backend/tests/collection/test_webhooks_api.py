"""Shopify webhooks end to end through TestClient (real order payloads, PII stripped)."""
from __future__ import annotations

import copy
import json

import pytest

from tests.collection.conftest import PEPPER, SHOP, FakeClient, load_fixture, post_webhook, seed_linked_sessions, mark_consented
from app.services.collection.hashing import hash_email

VID = "v_abcdefgh1234"
S1 = "11111111-1111-4111-8111-111111111111"


def _lines(db, order_id=None):
    rows = db.tables["order_lines"]
    return [r for r in rows if order_id is None or r["order_id"] == str(order_id)]


def _paid(client, order):
    r = post_webhook(client, "orders-paid", order, "orders/paid")
    assert r.status_code == 200, r.text
    return r


# ---------------------------------------------------------------- orders/paid

def test_orders_paid_real_linked_order(app_client, fake_db):
    seed_linked_sessions(fake_db)
    order = mark_consented(load_fixture("order_18714998866250.json"))
    _paid(app_client, order)
    rows = {r["line_id"]: r for r in _lines(fake_db)}
    assert rows["49651198361930"]["attribution"] == "line_property"
    assert rows["49651198361930"]["session_id"] == "d76f89db-7f78-49c2-bb8d-62d92622f67d"
    assert rows["49651198361930"]["size_recommended"] == "L" and rows["49651198361930"]["recommendation_score"] == 81.0
    assert rows["49651198394698"]["attribution"] == "none"
    assert rows["49651198361930"]["customer_email_hash"] == hash_email(order["email"], PEPPER)
    assert rows["49651198361930"]["brand_id"] == "a3e127f6-d606-44ae-9d9d-779e8c82c2ec"
    assert rows["49651198361930"]["device_class"] is None or rows["49651198361930"]["device_class"] in ("mobile", "desktop", "tablet")
    # the purchase event the dashboard reads is still written, unchanged in shape
    [purchase] = [e for e in fake_db.tables["analytics_events"] if e["event_type"] == "purchase"]
    assert purchase["session_id"] == "d76f89db-7f78-49c2-bb8d-62d92622f67d"
    assert purchase["event_data"]["order_id"] == "18714998866250" and purchase["event_data"]["items"]
    for r in rows.values():
        assert "ip_address" not in r and "email" not in r


@pytest.mark.parametrize("oid", ["18723776725322", "18701940949322"])
def test_orders_paid_real_unlinked_orders(app_client, fake_db, oid):
    seed_linked_sessions(fake_db)
    _paid(app_client, load_fixture(f"order_{oid}.json"))
    assert {r["attribution"] for r in _lines(fake_db)} == {"none"}


def test_orders_paid_idempotent_redelivery(app_client, fake_db):
    seed_linked_sessions(fake_db)
    order = mark_consented(load_fixture("order_18501729419594.json"))
    _paid(app_client, order)
    first = copy.deepcopy(_lines(fake_db))
    # a return lands between deliveries; a re-delivered orders/paid must not reset it
    fake_db.tables["order_lines"][0]["returned_qty"] = 1
    _paid(app_client, order)
    rows = _lines(fake_db)
    assert len(rows) == len(first) == 1
    assert rows[0]["attribution"] == first[0]["attribution"] == "line_property"
    assert rows[0]["returned_qty"] == 1


def test_orders_paid_before_migration_013_still_200(app_client, monkeypatch):
    from app.services.supabase import supabase_service
    legacy = FakeClient(legacy=True)
    legacy.tables["brands"].append({"id": "b", "shopify_domain": SHOP})
    monkeypatch.setattr(supabase_service, "client", legacy)
    _paid(app_client, load_fixture("order_18701940949322.json"))
    assert [e["event_type"] for e in legacy.tables["analytics_events"]] == ["purchase"]


def test_orders_paid_without_pepper_stores_no_hash(app_client, fake_db, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "data_hash_pepper", "")
    _paid(app_client, load_fixture("order_18701940949322.json"))
    assert _lines(fake_db)[0]["customer_email_hash"] is None


def test_orders_paid_real_bracketed(app_client, fake_db):
    _paid(app_client, load_fixture("order_bracketed.json"))
    rows = _lines(fake_db)
    assert all(r["is_bracketed"] and r["bracket_sizes"] == ["L", "M"] for r in rows)


def test_orders_paid_bad_hmac(app_client):
    body = json.dumps({"id": 1}).encode()
    r = app_client.post("/api/webhooks/shopify/orders-paid", content=body,
                        headers={"X-Shopify-Hmac-Sha256": "bad", "X-Shopify-Shop-Domain": SHOP})
    assert r.status_code == 401


# ---------------------------------------------------------------- refunds

def _refund_for(order, line_index=0, restock="return", created="2026-12-12T10:00:00+01:00", rid=555):
    li = order["line_items"][line_index]
    return {"id": rid, "order_id": order["id"], "created_at": created, "note": "Te groot",
            "refund_line_items": [{"id": 1, "line_item_id": li["id"], "quantity": 1, "restock_type": restock,
                                   "subtotal": float(li["price"]), "line_item": copy.deepcopy(li)}],
            "transactions": [{"kind": "refund", "amount": li["price"], "status": "success"}]}


def test_refund_updates_line(app_client, fake_db):
    order = load_fixture("order_18701940949322.json")
    _paid(app_client, order)
    r = post_webhook(app_client, "refunds-created", _refund_for(order), "refunds/create")
    assert r.status_code == 200
    [row] = _lines(fake_db)
    assert row["returned_qty"] == 1 and row["refunded_amount"] == 65.0
    assert row["days_to_return"] == 12 and row["return_reason_note"] == "Te groot"
    # the dashboard's return event is still written once, now naming the line
    [ev] = [e for e in fake_db.tables["analytics_events"] if e["event_type"] == "return"]
    assert ev["event_data"]["items"][0]["line_item_id"] == str(order["line_items"][0]["id"])


def test_refund_before_purchase_row_exists(app_client, fake_db):
    order = load_fixture("order_18701940949322.json")
    assert post_webhook(app_client, "refunds-created", _refund_for(order), "refunds/create").status_code == 200
    assert _lines(fake_db) == []
    _paid(app_client, order)  # orders/paid folds the earlier refund in
    [row] = _lines(fake_db)
    assert row["returned_qty"] == 1 and row["days_to_return"] == 12


def test_refund_redelivery_counts_once(app_client, fake_db):
    order = load_fixture("order_18701940949322.json")
    _paid(app_client, order)
    for _ in range(3):
        post_webhook(app_client, "refunds-created", _refund_for(order), "refunds/create")
    [row] = _lines(fake_db)
    assert row["returned_qty"] == 1 and row["refunded_amount"] == 65.0


def test_real_cancel_refund(app_client, fake_db):
    order = load_fixture("order_refunded.json")
    _paid(app_client, order)
    post_webhook(app_client, "refunds-created", load_fixture("refund_real.json"), "refunds/create")
    [row] = _lines(fake_db)
    assert row["returned_qty"] == 0 and row["refunded_amount"] == 79.0 and row["returned_at"] is None


# ---------------------------------------------------------------- returns

def test_returns_request_then_close(app_client, fake_db):
    order = load_fixture("order_bracketed.json")
    _paid(app_client, order)
    li = order["line_items"][0]
    req = {"id": 77, "admin_graphql_api_id": "gid://shopify/Return/77", "status": "requested",
           "order": {"id": order["id"]},
           "return_line_items": [{"id": 1, "quantity": 1, "return_reason": "size_too_large",
                                  "return_reason_note": "", "customer_note": "Valt groot",
                                  "fulfillment_line_item": {"line_item": {"id": li["id"]}}}]}
    assert post_webhook(app_client, "returns", req, "returns/request").status_code == 200
    row = next(r for r in _lines(fake_db) if r["line_id"] == str(li["id"]))
    assert (row["return_reason"], row["return_status"], row["return_id"]) == ("SIZE_TOO_LARGE", "requested", "77")
    assert row["return_reason_note"] == "Valt groot"
    assert post_webhook(app_client, "returns", {"id": 77}, "returns/close").status_code == 200
    row = next(r for r in _lines(fake_db) if r["line_id"] == str(li["id"]))
    assert row["return_status"] == "closed" and row["return_reason"] == "SIZE_TOO_LARGE"
    other = next(r for r in _lines(fake_db) if r["line_id"] != str(li["id"]))
    assert other.get("return_status") is None


def test_returns_unknown_topic_and_bad_hmac(app_client):
    assert post_webhook(app_client, "returns", {"id": 1}, "returns/reopen").status_code == 200
    r = app_client.post("/api/webhooks/shopify/returns", content=b"{}", headers={"X-Shopify-Hmac-Sha256": "x"})
    assert r.status_code == 401


# ---------------------------------------------------------------- checkout pixel

def _pixel(client, **kw):
    body = {"shop": SHOP, "vid": VID, "sids": [S1], "checkout_token": "ctok_123456789", "order_id": None} | kw
    return client.post("/api/events/checkout-pixel", content=json.dumps(body), headers={"Content-Type": "text/plain"})


def _seed_session_for(db, order):
    db.tables["tryon_sessions"].append({"id": S1, "shop_domain": SHOP, "visitor_id": VID, "consent_analytics": True,
                                        "shopify_product_id": str(order["line_items"][0]["product_id"]),
                                        "created_at": "2026-11-29T15:00:00+00:00"})


def test_pixel_first_then_order(app_client, fake_db):
    order = load_fixture("order_18701940949322.json")
    order["checkout_token"] = "ctok_123456789"
    _seed_session_for(fake_db, order)
    assert _pixel(app_client).status_code == 204
    assert fake_db.tables["checkout_links"][0]["session_ids"] == [S1]
    _paid(app_client, order)
    [row] = _lines(fake_db)
    assert row["attribution"] == "cart_session" and row["session_id"] == S1 and row["checkout_token"] == "ctok_123456789"


def test_order_first_then_pixel_reattributes(app_client, fake_db):
    order = load_fixture("order_18701940949322.json")
    order["checkout_token"] = "ctok_123456789"  # review #2: joined on the paid order's token only
    _seed_session_for(fake_db, order)
    _paid(app_client, order)
    assert _lines(fake_db)[0]["attribution"] == "none"
    assert _pixel(app_client, order_id=f"gid://shopify/Order/{order['id']}").status_code == 204
    [row] = _lines(fake_db)
    assert row["attribution"] == "cart_session" and row["session_id"] == S1 and row["visitor_id"] == VID


def test_pixel_never_downgrades_line_property(app_client, fake_db):
    seed_linked_sessions(fake_db)
    order = mark_consented(load_fixture("order_18501729419594.json"))
    _paid(app_client, order)
    _pixel(app_client, sids=[], order_id=str(order["id"]))
    assert _lines(fake_db)[0]["attribution"] == "line_property"


@pytest.mark.parametrize("bad", [{"vid": "x"}, {"checkout_token": "a b"}, {"shop": "nope.myshopify.com"}])
def test_pixel_dropped(app_client, fake_db, bad):
    assert _pixel(app_client, **bad).status_code == 204
    assert fake_db.tables["checkout_links"] == []


# ---------------------------------------------------------------- compliance

def _seed_customer_data(app_client, db):
    seed_linked_sessions(db)
    order = mark_consented(load_fixture("order_18714998866250.json"))
    order["note_attributes"].append({"name": "_tryon_visitor_id", "value": VID})
    _paid(app_client, order)
    other = load_fixture("order_18701940949322.json")  # another customer, must survive
    _paid(app_client, other)
    sid = "d76f89db-7f78-49c2-bb8d-62d92622f67d"
    db.tables["session_body_inputs"].append({"session_id": sid, "shop_domain": SHOP, "source": "quiz"})
    db.tables["interaction_points"].append({"id": 1, "shop_domain": SHOP, "visitor_id": VID, "surface": "pdp", "kind": "tap"})
    db.tables["consent_log"].append({"id": 2, "shop_domain": SHOP, "visitor_id": VID, "analytics": True})
    db.tables["checkout_links"].append({"shop_domain": SHOP, "checkout_token": "t1", "visitor_id": VID})
    db.tables["shopper_brand_stats"].append({"shop_domain": SHOP, "shopper_key": VID})
    db.tables["shopper_brand_stats"].append({"shop_domain": SHOP, "shopper_key": "e:" + hash_email(order["email"], PEPPER)})
    return order, other


def test_customers_redact_cascades(app_client, fake_db):
    order, other = _seed_customer_data(app_client, fake_db)
    payload = {"shop_domain": SHOP, "customer": {"id": order["customer"]["id"], "email": order["email"]},
               "orders_to_redact": []}
    assert post_webhook(app_client, "compliance", payload, "customers/redact").status_code == 200
    assert [r["order_id"] for r in _lines(fake_db)] == [str(other["id"])]
    for t in ("session_body_inputs", "interaction_points", "consent_log", "checkout_links", "shopper_brand_stats"):
        assert fake_db.tables[t] == [], t
    assert all(s.get("visitor_id") != VID for s in fake_db.tables["tryon_sessions"])
    [rec] = fake_db.tables["compliance_requests"]
    assert rec["topic"] == "customers/redact" and rec["export"]["order_lines"] == 2


def test_customers_redact_by_order_ids_only(app_client, fake_db):
    order, other = _seed_customer_data(app_client, fake_db)
    payload = {"shop_domain": SHOP, "customer": {"id": 1}, "orders_to_redact": [order["id"]]}
    post_webhook(app_client, "compliance", payload, "customers/redact")
    assert [r["order_id"] for r in _lines(fake_db)] == [str(other["id"])]


def test_data_request_stores_export(app_client, fake_db):
    order, _ = _seed_customer_data(app_client, fake_db)
    payload = {"shop_domain": SHOP, "customer": {"id": order["customer"]["id"], "email": order["email"]},
               "orders_requested": [order["id"]], "data_request": {"id": 9001}}
    post_webhook(app_client, "compliance", payload, "customers/data_request")
    [rec] = fake_db.tables["compliance_requests"]
    assert rec["request_id"] == "9001" and len(rec["export"]["order_lines"]) == 2
    assert rec["export"]["consent_log"] and order["email"] not in json.dumps(rec)
    assert len(_lines(fake_db)) == 3  # nothing deleted


def test_shop_redact_deletes_every_pipeline_row(app_client, fake_db):
    _seed_customer_data(app_client, fake_db)
    fake_db.tables["brand_actions"].append({"id": "a1", "shop_domain": SHOP})
    fake_db.tables["action_outcomes"].append({"id": 1, "action_id": "a1"})
    fake_db.tables["model_runs"].append({"id": "m", "shop_domain": SHOP})
    fake_db.tables["order_lines"].append({"id": 99, "shop_domain": "other.myshopify.com", "order_id": "1", "line_id": "1"})
    post_webhook(app_client, "compliance", {"shop_domain": SHOP, "shop_id": 1}, "shop/redact")
    assert [r["shop_domain"] for r in fake_db.tables["order_lines"]] == ["other.myshopify.com"]
    for t in ("session_body_inputs", "interaction_points", "consent_log", "checkout_links",
              "shopper_brand_stats", "brand_actions", "action_outcomes", "model_runs"):
        assert fake_db.tables[t] == [], t
    assert [r["topic"] for r in fake_db.tables["compliance_requests"]] == ["shop/redact"]


def test_customers_redact_reaches_widget_events_and_sessions(app_client, fake_db):
    """2026-12-05: redact also covers the older tables. The customer's own widget events,
    sessions and purchase/return events go; another shopper's stay."""
    order, other = _seed_customer_data(app_client, fake_db)
    sid = "d76f89db-7f78-49c2-bb8d-62d92622f67d"
    keep_sid = "00000000-0000-4000-8000-000000000001"
    ev = fake_db.tables["analytics_events"]
    ev.append({"id": 9101, "shop_domain": SHOP.upper(), "session_id": sid, "event_type": "size_recommended", "event_data": {}})
    ev.append({"id": 9102, "shop_domain": SHOP, "visitor_id": VID, "event_type": "quiz_answer", "event_data": {}})
    ev.append({"id": 9103, "shop_domain": SHOP, "session_id": keep_sid, "event_type": "size_recommended", "event_data": {}})
    ev.append({"id": 9104, "shop_domain": "other.myshopify.com", "session_id": sid, "event_type": "size_recommended", "event_data": {}})
    fake_db.tables["tryon_sessions"].append({"id": keep_sid, "shop_domain": SHOP})
    payload = {"shop_domain": SHOP, "customer": {"id": order["customer"]["id"], "email": order["email"]},
               "orders_to_redact": [order["id"]]}
    post_webhook(app_client, "compliance", payload, "customers/redact")
    left = {e["id"] for e in fake_db.tables["analytics_events"]}
    assert {9101, 9102}.isdisjoint(left) and {9103, 9104} <= left
    # the customer's purchase event is gone, the other customer's stays
    purchases = [e for e in fake_db.tables["analytics_events"] if e.get("event_type") == "purchase"]
    assert [str(p["event_data"]["order_id"]) for p in purchases] == [str(other["id"])]
    left_sessions = {s["id"] for s in fake_db.tables["tryon_sessions"]}
    assert sid not in left_sessions and keep_sid in left_sessions
    assert "b4394803-a1ec-483e-b6a4-c15de657d9a5" in left_sessions  # another shopper's session
    [rec] = fake_db.tables["compliance_requests"]
    assert rec["export"]["analytics_events"] >= 3 and rec["export"]["tryon_sessions"] >= 1


def test_data_request_exports_widget_events(app_client, fake_db):
    order, _ = _seed_customer_data(app_client, fake_db)
    fake_db.tables["analytics_events"].append(
        {"id": 9201, "shop_domain": SHOP, "visitor_id": VID, "event_type": "quiz_answer", "event_data": {"step": "height"}})
    payload = {"shop_domain": SHOP, "customer": {"id": order["customer"]["id"], "email": order["email"]},
               "orders_requested": [order["id"]], "data_request": {"id": 9002}}
    post_webhook(app_client, "compliance", payload, "customers/data_request")
    [rec] = fake_db.tables["compliance_requests"]
    ids = {e["id"] for e in rec["export"]["analytics_events"]}
    assert 9201 in ids and rec["export"]["tryon_sessions"]
    assert order["email"] not in json.dumps(rec)


def test_shop_redact_removes_widget_events_and_sessions(app_client, fake_db):
    _seed_customer_data(app_client, fake_db)
    fake_db.tables["analytics_events"].append({"id": 9301, "shop_domain": "other.myshopify.com", "event_type": "x", "event_data": {}})
    post_webhook(app_client, "compliance", {"shop_domain": SHOP, "shop_id": 1}, "shop/redact")
    assert [e["id"] for e in fake_db.tables["analytics_events"]] == [9301]
    assert all((s.get("shop_domain") or "").lower() != SHOP for s in fake_db.tables["tryon_sessions"])


def test_legacy_gdpr_url_runs_full_redact_without_logging_email(app_client, fake_db, capsys):
    from tests.collection.conftest import sign
    order, other = _seed_customer_data(app_client, fake_db)
    payload = {"shop_domain": SHOP, "customer": {"id": order["customer"]["id"], "email": order["email"]},
               "orders_to_redact": []}
    body = json.dumps(payload).encode()
    r = app_client.post("/api/shopify/webhooks/customers/redact", content=body,
                        headers={"X-Shopify-Hmac-Sha256": sign(body), "X-Shopify-Shop-Domain": SHOP,
                                 "Content-Type": "application/json"})
    assert r.status_code == 200
    assert [x["order_id"] for x in _lines(fake_db)] == [str(other["id"])]
    assert order["email"] not in capsys.readouterr().out
    bad = app_client.post("/api/shopify/webhooks/customers/redact", content=body,
                          headers={"X-Shopify-Hmac-Sha256": "nope", "Content-Type": "application/json"})
    assert bad.status_code == 401
