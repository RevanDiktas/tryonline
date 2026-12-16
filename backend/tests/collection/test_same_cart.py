"""
Same-cart rule (Revan, 2026-12-16) and Shopify's client id (migration 016).

A consent-unknown session named by the order's own cart links; refusals, minors, withdrawn
visitors and every cross-visit path (the cart's visitor id, the pixel) still need consent.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from tests.collection.conftest import SHOP, load_fixture
from app.services.collection import attribution as A

VID = "v_abcdefgh1234"
S1 = "11111111-1111-4111-8111-111111111111"
CID = "c1f2e3d4-aaaa-4bbb-8ccc-0123456789ab"
NOW = datetime(2026, 12, 5, tzinfo=timezone.utc)


def _order(cart_sid=True, vid=None):
    order = load_fixture("order_18701940949322.json")  # one line, ordered 2026-11-29
    attrs = []
    if cart_sid:
        attrs.append({"name": "_tryon_session_ids", "value": S1})
    if vid:
        attrs.append({"name": "_tryon_visitor_id", "value": vid})
    order["note_attributes"] = (order.get("note_attributes") or []) + attrs
    return order


def _sess(order, **kw):
    return {"id": S1, "shop_domain": SHOP, "shopify_product_id": str(order["line_items"][0]["product_id"]),
            "created_at": "2026-11-29T15:00:00+00:00", "is_minor": False, "consent_analytics": None} | kw


def test_cart_attribute_unknown_consent_links():
    order = _order()
    [row] = A.build_order_lines(order, {S1: _sess(order)}, [], NOW, shop_domain=SHOP)
    assert row["attribution"] == "cart_session" and row["session_id"] == S1


def test_cart_attribute_refused_never_links():
    order = _order()
    [row] = A.build_order_lines(order, {S1: _sess(order, consent_analytics=False)}, [], NOW, shop_domain=SHOP)
    assert row["attribution"] == "none"


def test_cart_attribute_minor_never_links():
    order = _order()
    [row] = A.build_order_lines(order, {S1: _sess(order, is_minor=True)}, [], NOW, shop_domain=SHOP)
    assert row["attribution"] == "none"


def test_cart_attribute_withdrawn_visitor_never_links():
    order = _order(vid=VID)
    [row] = A.build_order_lines(order, {S1: _sess(order)}, [], NOW, shop_domain=SHOP, withdrawn_visitors={VID})
    assert row["attribution"] == "none"


def test_cart_attribute_other_shop_never_links():
    order = _order()
    [row] = A.build_order_lines(order, {S1: _sess(order, shop_domain="other.myshopify.com")}, [], NOW, shop_domain=SHOP)
    assert row["attribution"] == "none"


def test_cross_visit_session_still_needs_consent():
    """A session of the cart's visitor, not in this cart: consent unknown -> no link."""
    order = _order(cart_sid=False, vid=VID)
    vs = [_sess(order, visitor_id=VID)]
    [row] = A.build_order_lines(order, {}, vs, NOW, shop_domain=SHOP)
    assert row["attribution"] == "none"
    [row] = A.build_order_lines(order, {}, vs, NOW, shop_domain=SHOP, consented_visitors={VID})
    assert row["attribution"] == "cart_session"


def test_pixel_session_still_needs_consent():
    order = _order(cart_sid=False)
    link = {"session_ids": [S1], "visitor_id": None}
    [row] = A.build_order_lines(order, {S1: _sess(order)}, [], NOW, shop_domain=SHOP, checkout_link=link)
    assert row["attribution"] == "none"


# ---------------------------------------------------------------- client-link endpoint

def _post(app_client, path, body):
    return app_client.post(f"/api/events/{path}", content=json.dumps(body), headers={"Content-Type": "text/plain"})


def _consent(fake_db, analytics):
    fake_db.tables["consent_log"].append({"shop_domain": SHOP, "visitor_id": VID, "analytics": analytics,
                                          "created_at": "2026-12-01T00:00:00+00:00"})


def test_client_link_stored_for_consented_visitor(app_client, fake_db):
    _consent(fake_db, True)
    assert _post(app_client, "client-link", {"shop": SHOP, "vid": VID, "cid": CID}).status_code == 204
    assert _post(app_client, "client-link", {"shop": SHOP, "vid": VID, "cid": CID}).status_code == 204
    [row] = fake_db.tables["shopify_client_links"]
    assert (row["shop_domain"], row["client_id"], row["visitor_id"]) == (SHOP, CID, VID)


def test_client_link_dropped_without_consent_or_bad_input(app_client, fake_db):
    assert _post(app_client, "client-link", {"shop": SHOP, "vid": VID, "cid": CID}).status_code == 204  # no consent row
    _consent(fake_db, False)
    assert _post(app_client, "client-link", {"shop": SHOP, "vid": VID, "cid": CID}).status_code == 204  # refused
    for bad in ({"shop": SHOP, "vid": VID}, {"shop": SHOP, "vid": VID, "cid": "<x>"},
                {"shop": "unknown.myshopify.com", "vid": VID, "cid": CID}):
        assert _post(app_client, "client-link", bad).status_code == 204
    assert fake_db.tables["shopify_client_links"] == []


def _widget_session(fake_db):
    fake_db.tables["tryon_sessions"].append({"id": S1, "shop_domain": SHOP, "visitor_id": VID, "consent_analytics": True,
                                             "is_minor": False, "created_at": "2026-12-01T00:00:00+00:00"})


def test_checkout_with_only_client_id_finds_the_visitor(app_client, fake_db):
    _consent(fake_db, True)
    _widget_session(fake_db)
    fake_db.tables["shopify_client_links"].append({"shop_domain": SHOP, "client_id": CID, "visitor_id": VID,
                                                   "last_seen_at": "2026-12-02T00:00:00+00:00"})
    assert _post(app_client, "checkout-pixel", {"shop": SHOP, "cid": CID, "checkout_token": "abcdefgh12"}).status_code == 204
    [link] = fake_db.tables["checkout_links"]
    assert link["visitor_id"] == VID and link["client_id"] == CID


def test_checkout_client_id_of_withdrawn_visitor_links_nothing(app_client, fake_db):
    _consent(fake_db, True)
    fake_db.tables["consent_log"].append({"shop_domain": SHOP, "visitor_id": VID, "analytics": False,
                                          "created_at": "2026-12-03T00:00:00+00:00"})
    fake_db.tables["shopify_client_links"].append({"shop_domain": SHOP, "client_id": CID, "visitor_id": VID,
                                                   "last_seen_at": "2026-12-02T00:00:00+00:00"})
    assert _post(app_client, "checkout-pixel", {"shop": SHOP, "cid": CID, "checkout_token": "abcdefgh12"}).status_code == 204
    assert fake_db.tables["checkout_links"] == []


def test_checkout_unknown_client_id_stores_nothing(app_client, fake_db):
    assert _post(app_client, "checkout-pixel", {"shop": SHOP, "cid": CID, "checkout_token": "abcdefgh12"}).status_code == 204
    assert fake_db.tables["checkout_links"] == []


def test_redact_removes_client_links(fake_db):
    from app.services.supabase import supabase_service
    fake_db.tables["shopify_client_links"].append({"shop_domain": SHOP, "client_id": CID, "visitor_id": VID})
    supabase_service.redact_shop(SHOP)
    assert fake_db.tables["shopify_client_links"] == []
