"""Adversarial cases: the inputs judged most likely to break the layer."""
from __future__ import annotations

import copy
import json

from tests.collection.conftest import SHOP, load_fixture, post_webhook
from app.services.collection import attribution as A

S = ["%08d-1111-4111-8111-111111111111" % i for i in range(1, 14)]


def test_mixed_case_shop_header_keeps_refunds_joined(app_client, fake_db):
    """Shopify sends the shop header as configured; a mixed-case domain must still join the
    refund event to the order lines (they are keyed by the lower-cased shop)."""
    order = load_fixture("order_18701940949322.json")
    loud = "La-Fam-AMS.myshopify.com"
    assert post_webhook(app_client, "orders-paid", order, "orders/paid", shop=loud).status_code == 200
    li = order["line_items"][0]
    refund = {"id": 4242, "order_id": order["id"], "created_at": "2026-12-03T10:00:00+01:00",
              "refund_line_items": [{"line_item_id": li["id"], "quantity": 1, "restock_type": "return",
                                     "subtotal": 65.0, "line_item": copy.deepcopy(li)}]}
    assert post_webhook(app_client, "refunds-created", refund, "refunds/create", shop=loud).status_code == 200
    [row] = fake_db.tables["order_lines"]
    assert row["shop_domain"] == SHOP
    assert row["returned_qty"] == 1 and row["days_to_return"] == 3  # 3 d 16 h, floored


def test_messy_cart_attributes(app_client, fake_db):
    """Upper-case and padded UUIDs, duplicates, junk, a trailing comma, more than ten ids,
    and a line property naming a session that does not exist."""
    order = load_fixture("order_bracketed.json")
    pid = str(order["line_items"][0]["product_id"])
    listed = ", ".join([s.upper() for s in S[:12]] + [" junk", S[3], ""])
    order["note_attributes"] += [{"name": "_tryon_session_ids", "value": listed},
                                 {"name": "_tryon_session_id", "value": f"  {S[12].upper()} "}]
    order["line_items"][1]["properties"].append({"name": "_tryon_session_id", "value": S[0].upper()})
    # S[12] is the newest (the single attribute); S[2] is old in the list but matches the product
    fake_db.tables["tryon_sessions"] += [
        {"id": S[12], "shop_domain": SHOP, "shopify_product_id": "1", "created_at": "2026-12-04T20:00:00+00:00",
         "consent_analytics": True},
        {"id": S[11], "shop_domain": SHOP, "shopify_product_id": pid, "created_at": "2026-12-04T21:00:00+00:00",
         "consent_analytics": True},
    ]
    assert A.cart_session_ids(order)[0] == S[12]
    assert post_webhook(app_client, "orders-paid", order, "orders/paid").status_code == 200
    rows = {r["line_id"]: r for r in fake_db.tables["order_lines"]}
    first, second = (rows[str(li["id"])] for li in order["line_items"])
    # review #1: an unknown session in a line property is a claim, not proof; the line falls
    # through to the cart attribute session that did touch this product
    assert second["attribution"] == "cart_session" and second["session_id"] == S[11]
    assert first["attribution"] == "cart_session" and first["session_id"] == S[11]
    assert first["is_bracketed"] and second["is_bracketed"]
    [purchase] = [e for e in fake_db.tables["analytics_events"] if e["event_type"] == "purchase"]
    assert purchase["event_data"]["order_id"] == str(order["id"])


def test_type_confused_beacons(app_client, fake_db):
    bodies = [
        b'{"t":"visit","shop":"la-fam-ams.myshopify.com","vid":12345678901}',
        b'{"t":["visit"],"shop":"la-fam-ams.myshopify.com","vid":"v_abcdefgh1234"}',
        b'{"t":"visit","shop":{"x":1},"vid":"v_abcdefgh1234"}',
        b'{"shop":"la-fam-ams.myshopify.com","surface":"pdp","points":{"k":"click"}}',
        b'{"shop":"la-fam-ams.myshopify.com","surface":"pdp","points":[{"k":"click","x":true},{"k":"click","x":NaN},'
        b'{"k":"click","v":Infinity},{"k":["click"]},{"k":"click","el":"a b"},{"k":"dwell","v":1500,"t":-5}]}',
        b'{"shop":"la-fam-ams.myshopify.com","vid":"v_abcdefgh1234","analytics":1}',
        b'{"shop":"la-fam-ams.myshopify.com","vid":"v_abcdefgh1234","checkout_token":"abcdefgh12","sids":"%s,nope","order_id":{"id":1}}'
        % S[0].encode(),
        b'null', b'42', b'"string"', b'{"t":"visit"' + b' ' * 3000 + b'}',
    ]
    paths = ["store-beacon", "store-beacon", "store-beacon", "interactions", "interactions", "consent",
             "checkout-pixel", "store-beacon", "interactions", "consent", "store-beacon"]
    for path, body in zip(paths, bodies):
        r = app_client.post(f"/api/events/{path}", content=body, headers={"Content-Type": "text/plain"})
        assert r.status_code == 204, (path, body[:60])
    assert fake_db.tables["analytics_events"] == []
    assert fake_db.tables["consent_log"] == []
    assert fake_db.tables["interaction_points"] == []  # every point in the one batch was bad
    [link] = fake_db.tables["checkout_links"]  # string sid list tolerated, order id ignored
    assert "session_ids" not in link and "order_id" not in link  # S[0] is no session of this shop


def test_session_survives_odd_handles(app_client, fake_db):
    """The widget reads the handle from the URL: percent-encoded, unicode or with a query
    string glued on. None of that may cost the shopper their session (attribution needs it)."""
    for handle in ("caf%C3%A9-shirt", "café-shirt", "Shirt?variant=123", "x" * 300):
        r = app_client.post("/api/events/tryon-session",
                            json={"shop_domain": SHOP, "product_id": handle, "product_handle": handle})
        assert r.status_code == 200, (handle, r.text)
    stored = [s.get("product_handle") for s in fake_db.tables["tryon_sessions"]]
    assert stored[0] == "café-shirt" and stored[1] == "café-shirt" and stored[2] == "shirt"
    assert stored[3] is None or len(stored[3]) <= 255


def test_partial_refunds_of_multi_quantity_line(app_client, fake_db):
    order = load_fixture("order_18701940949322.json")
    li = order["line_items"][0]
    li["quantity"] = 3
    post_webhook(app_client, "orders-paid", order, "orders/paid")
    for rid, qty, at in ((1, 1, "2026-12-02T10:00:00+01:00"), (2, 2, "2026-12-09T10:00:00+01:00")):
        refund = {"id": rid, "order_id": order["id"], "created_at": at,
                  "refund_line_items": [{"line_item_id": li["id"], "quantity": qty, "restock_type": "return",
                                         "subtotal": 65.0 * qty, "line_item": copy.deepcopy(li)}]}
        post_webhook(app_client, "refunds-created", refund, "refunds/create")
    [row] = fake_db.tables["order_lines"]
    assert row["quantity"] == 3 and row["returned_qty"] == 3 and row["refunded_amount"] == 195.0
    assert row["days_to_return"] == 2  # first item back after 2 days


def test_customers_redact_without_pepper(app_client, fake_db, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "data_hash_pepper", "")
    order = load_fixture("order_18701940949322.json")
    post_webhook(app_client, "orders-paid", order, "orders/paid")
    assert fake_db.tables["order_lines"][0]["customer_email_hash"] is None
    payload = {"shop_domain": SHOP, "customer": {"id": order["customer"]["id"], "email": order["email"]},
               "orders_to_redact": []}
    assert post_webhook(app_client, "compliance", payload, "customers/redact").status_code == 200
    assert fake_db.tables["order_lines"] == []
