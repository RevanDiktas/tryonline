"""Backfill inference, product classification and the UA parser."""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from tests.collection.conftest import BACKEND, SHOP, load_fixture

sys.path.insert(0, str(BACKEND / "scripts"))

from app.services.collection import attribution as A  # noqa: E402
from app.services.collection.ua import parse_user_agent  # noqa: E402
import backfill_order_lines as backfill  # noqa: E402
import sync_product_attributes as sync  # noqa: E402

NOW = datetime(2026, 12, 5, tzinfo=timezone.utc)


# ---------------------------------------------------------------- inference

def _cand(sid, pid, sizes, created, cart=True, **kw):
    # consented by default; consent rules for inference: test_review4 (R4-3)
    return {"id": sid, "shopify_product_id": pid, "sizes": sizes, "added_to_cart": cart, "created_at": created,
            "consent_analytics": True} | kw


def _line(pid="16037296963914", size="M", at="2026-11-29T17:42:46+01:00"):
    return {"product_id": pid, "size_bought": size, "ordered_at": at, "title": "x"}


def test_infer_requires_cart_and_size():
    c = [_cand("a", "16037296963914", ["m"], "2026-11-29T10:00:00+00:00", cart=False),
         _cand("b", "16037296963914", ["l"], "2026-11-29T10:00:00+00:00"),
         _cand("c", "999", ["m"], "2026-11-29T10:00:00+00:00")]
    assert A.infer_attribution(_line(), c) is None
    assert A.infer_attribution(_line(size=None), c) is None


def test_infer_confidence_window_and_ties():
    c = [_cand("a", "16037296963914", ["M"], "2026-11-28T10:00:00+00:00")]
    r = A.infer_attribution(_line(), c)
    assert r["attribution"] == "inferred" and r["attribution_confidence"] == 0.6 and r["session_id"] == "a"
    old = [_cand("a", "16037296963914", ["m"], "2026-11-24T10:00:00+00:00")]
    assert A.infer_attribution(_line(), old)["attribution_confidence"] == 0.3
    assert A.infer_attribution(_line(), [_cand("a", "16037296963914", ["m"], "2026-11-10T10:00:00+00:00")]) is None
    tie = c + [_cand("b", "16037296963914", ["m"], "2026-11-28T11:00:00+00:00")]
    r = A.infer_attribution(_line(), tie)
    assert r["session_id"] == "b" and r["attribution_confidence"] == 0.5  # newest wins, ambiguity costs


def test_infer_one_session_one_line():
    c = [_cand("a", "16037296963914", ["m"], "2026-11-28T10:00:00+00:00")]
    claimed: set = set()
    assert A.infer_attribution(_line(), c, claimed=claimed)["session_id"] == "a"
    assert A.infer_attribution(_line(), c, claimed=claimed) is None


def test_backfill_order_real_exact_and_refund_outcome():
    order = load_fixture("order_18501729419594.json")
    sessions = {sid: dict(d["session"]) | {"events": d["events"]}
                for sid, d in load_fixture("sessions_linked.json").items()}
    claimed: set = set()
    # la-fam-11 history: links in legacy mode only (Revan, 2026-12-08)
    [row] = backfill.backfill_order(order, SHOP, sessions, [], {}, NOW, None, claimed, legacy_until=NOW)
    assert row["attribution"] == "line_property" and row["session_id"] in claimed
    refunded = load_fixture("order_refunded.json")
    refunded["refunds"] = [load_fixture("refund_real.json")]
    [row] = backfill.backfill_order(refunded, SHOP, {}, [], {}, NOW, None, set())
    assert row["refunded_amount"] == 79.0 and row["returned_qty"] == 0


def test_backfill_never_infers_pos_orders():
    order = load_fixture("order_18701940949322.json")
    order["source_name"] = "pos"
    li = order["line_items"][0]
    cand = [_cand("a", str(li["product_id"]), ["M"], "2026-11-29T10:00:00+00:00")]
    [row] = backfill.backfill_order(order, SHOP, {}, cand, {}, NOW, None, set())
    assert row["attribution"] == "none"


# ---------------------------------------------------------------- product classification

def _product(title, options=None, variants=None, ptype="", tags="", body=""):
    return {"id": 1, "handle": "h", "title": title, "product_type": ptype, "tags": tags, "body_html": body,
            "options": options or [], "variants": variants or []}


@pytest.mark.parametrize("title,cat", [
    ("Checkered F denim jeans", "bottoms"), ("Knit striped hoodie pink", "tops"), ("Running rico joggers", "bottoms"),
    ("checkered f caps green", "accessories"), ("striped body warmer black/grey", "outerwear"),
    ("Tears longsleeves", "tops"), ("Wool cardigan", "knitwear"), ("Knit beanie", "accessories"),
    ("Short sleeve shirt", "tops"), ("Glasblume 05", None), ("Zomerjurk", None), ("Lange jurk", "dresses"),
])
def test_category(title, cat):
    assert sync.classify(_product(title))["category"] == cat


def test_classify_options_sizes_stock_colour():
    p = _product("Miss B t-shirt", options=[{"name": "Maat", "position": 1}, {"name": "Kleur", "position": 2}],
                 variants=[{"option1": "S", "option2": "Zwart", "price": "60.00", "inventory_quantity": 3},
                           {"option1": "M", "option2": "Zwart", "price": "60.00", "inventory_quantity": -1},
                           {"option1": "2XL", "option2": "Zwart", "price": "62.00", "inventory_quantity": 1}],
                 body="<p>100% organic cotton, oversized fit</p>")
    r = sync.classify(p)
    assert r["sizes"] == ["S", "M", "XXL"] and r["stock_by_size"] == {"s": 3, "m": 0, "xxl": 1}
    assert (r["colour"], r["colour_family"], r["material"], r["fit"], r["price"]) == ("Zwart", "black", "cotton", "oversized", 60.0)


def test_classify_storefront_has_no_stock_and_unnamed_size_option():
    p = _product("striped tee blue/red", options=[{"name": "Title"}],
                 variants=[{"option1": "S", "price": "50"}, {"option1": "M", "price": "50"}])
    r = sync.classify(p)
    assert r["sizes"] == ["S", "M"] and r["stock_by_size"] is None
    assert r["colour_family"] == "multi" and r["pattern"] == "stripe"


# ---------------------------------------------------------------- UA

@pytest.mark.parametrize("ua,hints,expect", [
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.5 Mobile/15E148 Safari/604.1",
     {}, ("mobile", "ios", "safari")),
    ("Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/120.0 Mobile/15E148 Safari/604.1",
     {}, ("tablet", "ios", "chrome")),
    ("Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) SamsungBrowser/31.0 Chrome/148.0.0.0 Mobile Safari/537.36",
     {}, ("mobile", "android", "samsung")),
    ("Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 Chrome/148.0.0.0 Safari/537.36",
     {"ch_mobile": "?0", "ch_platform": '"Android"'}, ("tablet", "android", "chrome")),
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/153.0.0.0 Safari/537.36 Edg/153.0",
     {"ch_mobile": "?0", "ch_platform": '"macOS"'}, ("desktop", "macos", "edge")),
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0", {}, ("desktop", "windows", "firefox")),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/22B83 Instagram 357.0.0",
     {}, ("mobile", "ios", "instagram")),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/22B83 [FBAN/FBIOS;FBAV/490.0]",
     {}, ("mobile", "ios", "facebook")),
    ("Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)", {}, (None, None, None)),
    ("", {}, (None, None, None)),
    (None, {"ch_mobile": "?1", "ch_platform": '"Android"'}, ("mobile", "android", None)),
])
def test_user_agent(ua, hints, expect):
    r = parse_user_agent(ua, **hints)
    assert (r["device_class"], r["os"], r["browser"]) == expect


def test_real_order_user_agents():
    for oid, expect in (("18501729419594", ("desktop", "macos", "chrome")), ("18701940949322", ("mobile", "android", "samsung"))):
        ua = load_fixture(f"order_{oid}.json")["client_details"]["user_agent"]
        r = parse_user_agent(ua)
        assert (r["device_class"], r["os"], r["browser"]) == expect
