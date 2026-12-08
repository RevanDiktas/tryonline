"""Pure attribution: real La Fam orders (PII stripped) and Shopify-shaped edge cases."""
from __future__ import annotations

import copy
import hashlib
from datetime import datetime, timezone

import pytest

from tests.collection.conftest import PEPPER, SHOP, load_fixture
from app.services.collection import attribution as A
from app.services.collection.hashing import hash_email

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
LINKED = ("18714998866250", "18501729419594")
UNLINKED = ("18723776725322", "18701940949322")


def _sessions_by_id():
    data = load_fixture("sessions_linked.json")
    return {sid: dict(d["session"]) | {"events": d["events"]} for sid, d in data.items()}


def _build(order, sessions=None, visitor=None, **kw):
    return A.build_order_lines(order, sessions or {}, visitor or [], NOW, shop_domain=SHOP, **kw)


# ---------------------------------------------------------------- real orders

@pytest.mark.parametrize("oid", LINKED)
def test_real_linked_orders_attribute_by_line_property(oid):
    order = load_fixture(f"order_{oid}.json")
    # Real la-fam-11 orders: the line carries no consent marker, so they link in the
    # backfill's legacy mode (history, Revan 2026-12-08), not live (test_review4).
    rows = _build(order, _sessions_by_id(), pepper=PEPPER, legacy_line_property=True)
    tagged = [li for li in order["line_items"] if A.line_session_id(li)]
    assert tagged, "fixture must carry _tryon_session_id"
    by_line = {r["line_id"]: r for r in rows}
    for li in order["line_items"]:
        row = by_line[str(li["id"])]
        if A.line_session_id(li):
            assert row["attribution"] == "line_property"
            assert row["attribution_confidence"] == 1.0
            assert row["session_id"] == A.line_session_id(li)
            assert row["size_recommended"] == "L"  # both sessions last recommended l
            assert row["recommendation_basis"] in ("estimate", "measured")
        else:
            # the hoodie's second colour, bought without the widget: no cart attrs, no visitor
            assert row["attribution"] == "none"
            assert row["session_id"] is None
    assert all(r["ordered_at"].startswith(order["created_at"][:10]) for r in rows)


def test_real_linked_order_scores_and_sizes():
    order = load_fixture("order_18714998866250.json")
    rows = {r["line_id"]: r for r in _build(order, _sessions_by_id(), legacy_line_property=True)}
    widget = rows["49651198361930"]
    assert widget["size_bought"] == "L"
    assert widget["recommendation_score"] == 81.0  # scores["L"] of the estimate_shown event
    assert widget["unit_price"] == 109.0 and widget["currency"] == "EUR"
    assert widget["unit_price_eur"] == 109.0
    assert widget["source_name"] == "web"
    assert widget["customer_id"] is not None
    assert widget["is_bracketed"] is False  # two colours in L is not bracketing


def test_real_linked_order_with_size_swap_records_recommended_vs_bought():
    order = load_fixture("order_18501729419594.json")
    [row] = _build(order, _sessions_by_id(), legacy_line_property=True)
    assert row["attribution"] == "line_property"
    assert row["size_bought"] == "M"
    assert row["size_recommended"] == "L"  # recommended l, shopper picked m
    assert row["recommendation_basis"] == "measured"
    assert row["recommendation_score"] == 93.0  # scores of size_finder_completed for l


@pytest.mark.parametrize("oid", UNLINKED)
def test_real_unlinked_orders_fall_through_to_none(oid):
    order = load_fixture(f"order_{oid}.json")
    rows = _build(order, _sessions_by_id())
    assert rows and all(r["attribution"] == "none" and r["attribution_confidence"] is None for r in rows)
    assert all(r["session_id"] is None and r["visitor_id"] is None for r in rows)
    assert all(r["size_recommended"] is None for r in rows)


def test_real_cap_without_size_has_no_size():
    order = load_fixture("order_18723776725322.json")
    rows = {r["title"]: r for r in _build(order)}
    assert rows["Colored striped logo cap"]["size_bought"] is None
    assert rows["Miss B t-shirt pink (tiny)"]["size_bought"] == "M"


def test_real_bracketed_order():
    order = load_fixture("order_bracketed.json")
    rows = _build(order)
    assert len(rows) == 2
    assert all(r["is_bracketed"] for r in rows)
    assert rows[0]["bracket_sizes"] == ["L", "M"]


# ---------------------------------------------------------------- ladder

def _unlinked_with_cart(attrs):
    order = load_fixture("order_18701940949322.json")
    order["note_attributes"] = order["note_attributes"] + [{"name": k, "value": v} for k, v in attrs.items()]
    return order


def _session(sid, product_id=None, handle=None, title=None, created="2026-11-29T15:00:00+00:00", **extra):
    # A consented widget session (these tests are about the ladder; consent has its own tests)
    return {"id": sid, "shop_domain": SHOP, "shopify_product_id": product_id, "product_handle": handle,
            "product_name": title, "created_at": created, "consent_analytics": True, **extra}


S1 = "11111111-1111-4111-8111-111111111111"
S2 = "22222222-2222-4222-8222-222222222222"
S3 = "33333333-3333-4333-8333-333333333333"
VID = "vis_abcdefgh12"


def test_cart_session_by_numeric_product():
    order = _unlinked_with_cart({"_tryon_session_ids": f"{S2},{S1}", "_tryon_session_id": S1, "_tryon_visitor_id": VID})
    pid = str(order["line_items"][0]["product_id"])
    sessions = {S1: _session(S1, product_id="999"), S2: _session(S2, product_id=pid, visitor_id=VID,
                events=[{"event_type": "size_recommended", "event_data": {"size": "m", "basis": "estimate"},
                         "created_at": "2026-11-29T15:01:00+00:00"}])}
    [row] = _build(order, sessions)
    assert row["attribution"] == "cart_session" and row["attribution_confidence"] == 0.8
    assert row["session_id"] == S2 and row["visitor_id"] == VID
    assert row["size_recommended"] == "M"


def test_cart_session_by_handle_from_product_attributes():
    order = _unlinked_with_cart({"_tryon_session_ids": S1})
    pid = str(order["line_items"][0]["product_id"])
    sessions = {S1: _session(S1, product_id="striped-wsaewtf-longsleeve-green")}  # legacy: handle in product_id
    [row] = _build(order, sessions, products_by_id={pid: {"handle": "striped-wsaewtf-longsleeve-green"}})
    assert row["attribution"] == "cart_session"


def test_visitor_when_no_session_touched_product():
    order = _unlinked_with_cart({"_tryon_session_ids": S1, "_tryon_visitor_id": VID})
    [row] = _build(order, {S1: _session(S1, product_id="999", size_recommended="xl")})
    assert row["attribution"] == "visitor" and row["attribution_confidence"] == 0.4
    # review #3: no session for a product the session never touched
    assert row["session_id"] is None and row["visitor_id"] == VID
    assert row["size_recommended"] is None  # a size for another product says nothing here


def test_visitor_session_matching_product_from_earlier_cart():
    order = _unlinked_with_cart({"_tryon_visitor_id": VID})
    pid = str(order["line_items"][0]["product_id"])
    [row] = _build(order, {}, [_session(S3, product_id=pid, visitor_id=VID)])
    assert row["attribution"] == "cart_session" and row["attribution_confidence"] == 0.7
    assert row["session_id"] == S3


def test_session_after_order_or_too_old_is_ignored():
    order = _unlinked_with_cart({"_tryon_session_ids": f"{S1},{S2}"})
    pid = str(order["line_items"][0]["product_id"])
    sessions = {S1: _session(S1, product_id=pid, created="2026-12-03T00:00:00+00:00"),   # after the order
                S2: _session(S2, product_id=pid, created="2026-09-01T00:00:00+00:00")}   # 3 months before
    [row] = _build(order, sessions)
    # review #3: "visitor" needs a widget session of this shopper in the window; ids alone are not proof
    assert row["attribution"] == "none"
    assert row["session_id"] is None


def test_invalid_session_ids_ignored():
    order = load_fixture("order_18701940949322.json")
    order["line_items"][0]["properties"].append({"name": "_tryon_session_id", "value": "not-a-uuid"})
    order["note_attributes"].append({"name": "_tryon_session_ids", "value": "x,y,'; drop table"})
    order["note_attributes"].append({"name": "_tryon_visitor_id", "value": "bad id!"})
    [row] = _build(order)
    assert row["attribution"] == "none"


def test_pixel_link_attributes_cartless_checkout():
    order = load_fixture("order_18701940949322.json")
    pid = str(order["line_items"][0]["product_id"])
    link = {"visitor_id": VID, "session_ids": [S1], "checkout_token": "tok"}
    [row] = _build(order, {S1: _session(S1, product_id=pid)}, checkout_link=link)
    assert row["attribution"] == "cart_session" and row["session_id"] == S1
    [row] = _build(order, {}, checkout_link={"visitor_id": VID, "session_ids": []})
    assert row["attribution"] == "none" and row["visitor_id"] is None  # review #3: no widget session
    [row] = _build(order, {}, [_session(S1, product_id="999", visitor_id=VID)],
                   checkout_link={"visitor_id": VID, "session_ids": []})
    assert row["attribution"] == "visitor" and row["visitor_id"] == VID and row["session_id"] is None


def test_non_web_orders_are_never_attributed():
    order = load_fixture("order_18714998866250.json")
    order["source_name"] = "pos"
    rows = _build(order, _sessions_by_id())
    assert all(r["attribution"] == "none" and r["session_id"] is None for r in rows)
    assert rows[0]["source_name"] == "pos"


def test_reattribute_only_upgrades():
    order = load_fixture("order_18701940949322.json")
    pid = str(order["line_items"][0]["product_id"])
    rows = _build(order)
    assert rows[0]["attribution"] == "none"
    link = {"visitor_id": VID, "session_ids": [S1]}
    changes = A.reattribute_lines(rows, link, {S1: _session(S1, product_id=pid)}, [], NOW)
    assert changes[rows[0]["line_id"]]["attribution"] == "cart_session"
    rows[0]["attribution"] = "line_property"
    assert A.reattribute_lines(rows, link, {S1: _session(S1, product_id=pid)}, [], NOW) == {}


# ---------------------------------------------------------------- size and colour

@pytest.mark.parametrize("names,title,size,colour", [
    (["Maat", "Kleur"], "M / Zwart", "M", "Zwart"),
    (["Taille", "Couleur"], "38 / Noir", "38", "Noir"),
    (["Größe", "Farbe"], "XL / Blau", "XL", "Blau"),
    (["Talla", "Color"], "S / Rojo", "S", "Rojo"),
    (["Taglia", "Colore"], "L / Nero", "L", "Nero"),
    (["Farbe", "Größe"], "Schwarz / 2XL", "XXL", "Schwarz"),
    (["Colour", "Size (EU)"], "Navy / 42.5", "42.5", "Navy"),
])
def test_named_options_multi_language(names, title, size, colour):
    li = {"variant_title": title, "properties": []}
    assert A.extract_size_colour(li, names) == (size, colour)


@pytest.mark.parametrize("title,size,colour", [
    ("M / Black", "M", "Black"),
    ("Zwart / XS", "XS", "Zwart"),
    ("W30 L32 / Indigo", "W30 L32", "Indigo"),
    ("One size", "ONE SIZE", None),
    ("Einheitsgröße", "EINHEITSGRÖSSE", None),
    ("Default Title", None, None),
    ("Cotton / M", "M", None),
    ("S/M", "S/M", None),
])
def test_unnamed_options_by_size_token(title, size, colour):
    assert A.extract_size_colour({"variant_title": title, "properties": []}) == (size, colour)


def test_size_from_line_property_and_tryon_fallback():
    li = {"variant_title": None, "properties": [{"name": "Size", "value": "m"}]}
    assert A.extract_size_colour(li)[0] == "M"
    li = {"variant_title": "Blue", "properties": [{"name": "_tryon_size", "value": "l"}]}
    assert A.extract_size_colour(li) == ("L", "Blue")


def test_known_sizes_beat_token_guess():
    li = {"variant_title": "2 / 104", "properties": []}  # pack of 2, kids size 104
    assert A.extract_size_colour(li, known_sizes=["98", "104", "110"])[0] == "104"


# ---------------------------------------------------------------- hashing

def test_email_hash_contract():
    expected = hashlib.sha256((PEPPER + "shopper@example.test").encode()).hexdigest()
    assert hash_email("  Shopper@Example.TEST ", PEPPER) == expected
    assert hash_email("shopper@example.test", None) is None
    assert hash_email("shopper@example.test", "") is None
    assert hash_email("not an email", PEPPER) is None
    assert A.hash_email is hash_email  # one helper everywhere (amendment 2)


def test_order_lines_hash_or_nothing():
    order = load_fixture("order_18701940949322.json")
    assert _build(order, pepper=PEPPER)[0]["customer_email_hash"] == hash_email(order["email"], PEPPER)
    assert _build(order)[0]["customer_email_hash"] is None
    row = _build(order, pepper=PEPPER)[0]
    assert "email" not in row and order["email"] not in str(row)


# ---------------------------------------------------------------- refunds and returns

def test_real_cancel_refund_is_money_not_a_return():
    order = load_fixture("order_refunded.json")
    rows = _build(order)
    refund = A.refund_from_payload(load_fixture("refund_real.json"))
    out = A.apply_refunds(rows, [refund])
    [upd] = out.values()
    assert upd["returned_qty"] == 0 and upd["returned_at"] is None
    assert upd["refunded_amount"] == 79.0


def _refund(rid, line_id, qty, at, restock="return", note=None, subtotal=60.0):
    return {"refund_id": rid, "created_at": at, "note": note,
            "items": [{"line_item_id": line_id, "variant_id": None, "quantity": qty, "subtotal": subtotal,
                       "restock_type": restock}]}


def test_refunds_sum_dedupe_cap_and_days():
    order = load_fixture("order_bracketed.json")
    rows = _build(order)
    lid = rows[0]["line_id"]
    refunds = [_refund("r1", lid, 1, "2026-12-14T10:00:00+01:00", note="too big"),
               _refund("r1", lid, 1, "2026-12-14T10:00:00+01:00"),  # same refund delivered twice
               _refund("r2", lid, 1, "2026-12-20T10:00:00+01:00", subtotal=0)]
    upd = A.apply_refunds(rows, refunds)[lid]
    assert upd["returned_qty"] == 1  # capped at the line's quantity
    assert upd["days_to_return"] == 9
    assert upd["return_reason_note"] == "too big"
    assert upd["refunded_amount"] == 60.0


def test_refund_event_without_line_id_matches_by_variant():
    order = load_fixture("order_bracketed.json")
    rows = _build(order)
    ev = {"created_at": "2026-12-10T00:00:00+00:00",
          "event_data": {"refund_id": "9", "items": [{"variant_id": rows[1]["variant_id"], "quantity": 1, "subtotal": 60}]}}
    out = A.apply_refunds(rows, [A.refund_from_event(ev)])
    assert list(out) == [rows[1]["line_id"]] and out[rows[1]["line_id"]]["returned_qty"] == 1


def test_parse_return_payload_shapes():
    rest = {"id": 991, "status": "requested", "order": {"id": 18708275822922},
            "return_line_items": [{"id": 5, "quantity": 1, "return_reason": "size_too_small",
                                   "fulfillment_line_item": {"line_item": {"id": 49636809736522}}}]}
    r = A.parse_return_payload(rest, "returns/request")
    assert r == {"return_id": "991", "order_id": "18708275822922", "status": "requested",
                 "lines": [{"line_id": "49636809736522", "reason": "SIZE_TOO_SMALL", "note": None, "qty": 1}]}
    gql = {"admin_graphql_api_id": "gid://shopify/Return/991", "order": {"admin_graphql_api_id": "gid://shopify/Order/1"},
           "return_line_items": [{"line_item": {"admin_graphql_api_id": "gid://shopify/LineItem/7"},
                                  "return_reason": "WEIRD_NEW_REASON", "quantity": 1}]}
    r = A.parse_return_payload(gql, "returns/approve")
    assert r["return_id"] == "991" and r["status"] == "open" and r["lines"][0]["reason"] == "OTHER"
    assert A.parse_return_payload({"id": 991}, "returns/close") == {"return_id": "991", "order_id": None,
                                                                   "status": "closed", "lines": []}
