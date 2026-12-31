"""Brand chat: the metric tools compute the right numbers, Claude only ever sees tool output,
and the login-free preview route stays shut unless a developer opens it locally."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import deps
from app.api.routes import intelligence as R
from app.services.intelligence import chat as C
from app.services.intelligence.data import Dataset

SHOP = "shop-a.myshopify.com"
NOW = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)


def _line(i, size, country="Netherlands", days_ago=3, price=100.0, qty=1, ret=0, pid="p1", title="Longsleeve green",
          source="web", rec=None, session=None, discount=0.0):
    return {"order_id": f"o{i}", "line_id": f"o{i}:0", "ordered_at": NOW - timedelta(days=days_ago), "product_id": pid,
            "title": title, "size_bought": size, "quantity": qty, "unit_price": price, "unit_price_eur": price,
            "currency": "EUR", "source_name": source, "returned_qty": ret, "country": country,
            "size_recommended": rec, "session_id": session, "discount_amount": discount}


def _session(i, rec, country="Netherlands", days_ago=3, sold_out=None):
    return {"session_id": f"s{i}", "created_at": NOW - timedelta(days=days_ago), "country": country,
            "size_recommended": rec, "sold_out_size": sold_out, "product_id": None}


@pytest.fixture()
def facts():
    lines = [_line(1, "M"), _line(2, "M"), _line(3, "L", ret=1), _line(4, "S", country="France", days_ago=40, source="pos"),
             _line(5, "M", rec="M", session="s1"), _line(6, "L", rec="M", session="s2"), _line(7, "7", title="Sneaker")]
    sessions = [_session(1, "L"), _session(2, "L", sold_out="L"), _session(3, "XL"), _session(4, "M", country="France", days_ago=40),
                _session(5, "7")]
    ds = Dataset(shop=SHOP, window_start=NOW - timedelta(days=365), window_end=NOW, order_lines=lines, sessions=sessions,
                 products={"p1": {"product_id": "p1", "category": "tops", "title": "Longsleeve green"}})
    return C.Facts(shop=SHOP, ds=ds, product_fit={"p1": "oversized"},
                   fit_answers=[{"created_at": NOW - timedelta(days=2), "fit": "loose", "country": None},
                                {"created_at": NOW - timedelta(days=2), "fit": "regular", "country": None}],
                   loaded_at=NOW)


def test_overview_counts_every_channel_by_window(facts):
    d, chart, _ = C.run_tool(facts, "overview", {"metric": "revenue"})
    w = {r["window"]: r for r in d["windows"]}
    assert w["7 days"]["orders"] == 6 and w["7 days"]["items_returned"] == 1 and w["7 days"]["size_button_uses"] == 4
    assert w["90 days"]["orders"] == 7 and w["90 days"]["revenue_eur"] == 700   # the POS order counts too
    assert chart["rows"][0] == {"name": "7 days", "v": 600}


def test_sizes_keep_number_sizes_apart_and_focus_the_country(facts):
    d, chart, focus = C.run_tool(facts, "sizes", {"country": "nl"})
    assert focus == "Netherlands"
    assert d["size_button_results"] == {"L": 2, "XL": 1}
    assert d["items_bought_by_size"] == {"M": 3, "L": 2}
    assert d["number_sizes_left_out"] == {"size_button": 1, "bought": 1}
    assert chart["type"] == "sizes" and chart["given"] == {"L": 2, "XL": 1}


def test_unknown_country_is_a_tool_error_not_a_guess(facts):
    with pytest.raises(C.ToolError):
        C.run_tool(facts, "sizes", {"country": "Narnia"})


def test_sold_out_upper_bound_uses_the_average_item_price(facts):
    d, _, _ = C.run_tool(facts, "sold_out", {})
    assert d["times_shoppers_size_was_sold_out"] == 1 and d["by_size"] == {"L": 1}
    assert d["demand_at_risk_eur_upper_bound"] == 100


def test_production_split_adds_up_to_the_pieces_asked(facts):
    d, chart, _ = C.run_tool(facts, "production", {"pieces": 300, "country": "Netherlands"})
    assert sum(d["split"].values()) == 300
    assert d["method"] == "size_button"            # 3 items sold in NL: too few, so the size button decides
    assert d["split"] == {"M": 0, "L": 200, "XL": 100}
    assert sum(chart["sold"]) == 300 and chart["make"] == [0, 200, 100]


def _sales_facts(n_m=60, n_l=40, given_m=40, gone_m=20, given_l=40, gone_l=4):
    lines = [_line(i, "M") for i in range(n_m)] + [_line(1000 + i, "L") for i in range(n_l)]
    sessions = ([_session(i, "M", sold_out="M" if i < gone_m else None) for i in range(given_m)]
                + [_session(500 + i, "L", sold_out="L" if i < gone_l else None) for i in range(given_l)]
                + [_session(900 + i, "7", sold_out="7") for i in range(5)])
    ds = Dataset(shop=SHOP, window_start=NOW - timedelta(days=365), window_end=NOW, order_lines=lines, sessions=sessions,
                 products={"p1": {"product_id": "p1", "category": "tops", "title": "Longsleeve green"}})
    return C.Facts(shop=SHOP, ds=ds, loaded_at=NOW)


def test_production_adds_back_sales_lost_to_sold_out_sizes():
    # 60 M and 40 L sold; half the M shoppers found M gone (rate 0.5), 1 in 10 L shoppers found L gone.
    # Demand M = 60 / 0.5 = 120, L = 40 / 0.9 = 44.4 -> 100 pieces: 73 M, 27 L.
    d, chart, _ = C.run_tool(_sales_facts(), "production", {"pieces": 100, "category": "tops"})
    assert d["method"] == "sales_plus_sold_out" and d["items_sold"] == 100
    assert d["split"] == {"M": 73, "L": 27}
    assert d["split_by_what_sold"] == {"M": 60, "L": 40}
    assert d["split_by_size_button_only"] == {"M": 50, "L": 50}
    assert d["sold_out_rate_pct"] == {"M": 50, "L": 10}
    assert chart["sizes"] == ["M", "L"]            # shoe size 7 never enters a letter-size split


def test_production_caps_the_sold_out_rate():
    d, _, _ = C.run_tool(_sales_facts(gone_m=40), "production", {"pieces": 100})   # M always gone: cap 0.6
    assert d["sold_out_rate_pct"]["M"] == 60


def test_production_fallback_moves_given_sizes_the_way_buyers_moved():
    lines = [_line(i, "M", rec="L", session=f"t{i}") for i in range(6)]
    sessions = [_session(i, "L") for i in range(10)]
    ds = Dataset(shop=SHOP, window_start=NOW - timedelta(days=365), window_end=NOW, order_lines=lines, sessions=sessions,
                 products={})
    d, _, _ = C.run_tool(C.Facts(shop=SHOP, ds=ds, loaded_at=NOW), "production", {"pieces": 50})
    assert d["method"] == "size_button"
    assert d["split"] == {"M": 50}                 # every traced buyer given L bought M; L had no demand left


def test_sold_out_keeps_number_sizes_off_the_letter_chart():
    d, chart, _ = C.run_tool(_sales_facts(), "sold_out", {})
    assert d["by_size"] == {"M": 20, "L": 4} and d["number_sizes"] == {"7": 5}
    assert [r["name"] for r in chart["rows"]] == ["M", "L"]


def test_fit_and_recommendation(facts):
    d, _, _ = C.run_tool(facts, "fit", {})
    assert d["fit_shoppers_asked_for"] == {"loose": 1, "regular": 1}
    assert d["loose_fits_share_of_tagged_items_pct"] == 100.0
    r, _, _ = C.run_tool(facts, "recommendation", {})
    assert r["purchases_traced_to_a_size_check"] == 2 and r["bought_the_recommended_size"] == 1


def test_unknown_arguments_are_dropped(facts):
    d, _, _ = C.run_tool(facts, "categories", {"days": 365, "shop": "other-shop.myshopify.com"})
    assert d["categories"][0]["category"] == "tops"


# ------------------------------------------------------------------------------- the loop

class FakeClient:
    """Asks for one tool, then answers with the number it was given."""

    def __init__(self):
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.calls.append({**kw, "messages": list(kw["messages"])})   # snapshot: the loop appends
        if len(self.calls) == 1:
            return SimpleNamespace(stop_reason="tool_use", content=[
                SimpleNamespace(type="tool_use", id="t1", name="sizes", input={"country": "Netherlands"})])
        result = kw["messages"][-1]["content"][0]
        assert result["type"] == "tool_result" and '"L": 2' in result["content"]
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text="Mostly **L**.")])


def test_answer_runs_tools_and_returns_chart_and_focus(facts, monkeypatch):
    fake = FakeClient()
    monkeypatch.setattr(C, "_client", lambda: fake)
    out = C.answer(SHOP, [{"role": "user", "text": "hi"}, {"role": "assistant", "text": "hello"}], "Sizes in NL?", facts)
    assert out["text"] == "Mostly **L**." and out["focus"] == "Netherlands"
    assert out["charts"][0]["type"] == "sizes"
    first = fake.calls[0]
    assert first["model"] == "claude-opus-5-5" and all(t["strict"] for t in first["tools"])
    assert [m["role"] for m in first["messages"]] == ["user", "assistant", "user"]


# ------------------------------------------------------------------------------- routes

@pytest.fixture()
def app():
    a = FastAPI()
    a.include_router(R.router, prefix="/api/intelligence")
    return a


def test_preview_route_is_404_without_the_env_var(app, monkeypatch):
    monkeypatch.delenv("INTELLIGENCE_PREVIEW_SHOP", raising=False)
    r = TestClient(app).post("/api/intelligence/preview/chat", json={"question": "hi"})
    assert r.status_code == 404


def test_preview_route_is_404_for_a_forwarded_caller(app, monkeypatch):
    monkeypatch.setenv("INTELLIGENCE_PREVIEW_SHOP", SHOP)
    monkeypatch.setattr(C, "answer", lambda *a, **k: {"text": "x"})
    r = TestClient(app).post("/api/intelligence/preview/chat", json={"question": "hi"}, headers={"x-forwarded-for": "1.2.3.4"})
    assert r.status_code == 404


def test_brand_chat_answers_for_the_callers_shop_only(app, monkeypatch):
    seen = {}
    monkeypatch.setattr(C, "answer", lambda shop, history, q: seen.update(shop=shop) or {"text": "ok", "charts": []})
    app.dependency_overrides[deps.get_brand_shop] = lambda: SHOP
    r = TestClient(app).post("/api/intelligence/chat", json={"question": "hi", "history": []})
    assert r.status_code == 200 and seen["shop"] == SHOP


def test_brand_chat_needs_a_login(app):
    r = TestClient(app).post("/api/intelligence/chat", json={"question": "hi"})
    assert r.status_code in (401, 403)


# ------------------------------------------------------------------------------- dashboard

def test_dashboard_range_totals_previous_period_and_places(facts):
    from app.services.intelligence import dashboard as D
    facts.session_place = {"s1": ("Netherlands", "Amsterdam"), "s2": ("Netherlands", "Den Haag"), "s3": ("Netherlands", "Nowhere-on-map")}
    d = D.build(facts, NOW - timedelta(days=7), NOW)
    assert d["totals"]["orders"] == 6 and d["totals"]["size_button_uses"] == 4
    assert d["previous"]["orders"] == 0 and d["range"]["granularity"] == "day"
    nl = next(c for c in d["countries"] if c["country"] == "Netherlands")
    assert nl["given"] == {"L": 2, "XL": 1} and nl["bought"] == {"M": 3, "L": 2}
    placed = {c["city"]: c for c in d["cities"]}
    assert placed["Amsterdam"]["lat"] == pytest.approx(52.37, abs=0.05)
    assert "Den Haag" not in placed and "The Hague" in placed   # Dutch spelling resolves
    assert d["unplaced"]["size_checks_without_city"] == 2   # Nowhere-on-map + s5 without a city: never put at a made-up spot
    assert d["sold_out"]["total"] == 1 and d["recommendation"] == {"traced": 2, "same_size": 1}


def test_dashboard_parse_range_is_inclusive_and_bounded():
    from app.services.intelligence import dashboard as D
    s, e = D.parse_range("2026-11-23", "2026-11-29", None, now=NOW)
    assert (e - s).days == 7
    with pytest.raises(ValueError):
        D.parse_range("2026-11-29", "2026-11-23", None, now=NOW)
    s, e = D.parse_range(None, None, 30, now=NOW)   # whole Amsterdam days: today + the 29 before
    assert e == NOW and s == datetime(2026, 11, 8, 23, tzinfo=timezone.utc) and len(D.days_between(s, e)) == 30


def test_preview_dashboard_is_404_without_the_env_var(app, monkeypatch):
    monkeypatch.delenv("INTELLIGENCE_PREVIEW_SHOP", raising=False)
    assert TestClient(app).get("/api/intelligence/preview/dashboard?days=30").status_code == 404


def test_brand_dashboard_needs_a_login(app):
    assert TestClient(app).get("/api/intelligence/dashboard?days=30").status_code in (401, 403)


class _Q:
    """A tiny stand-in for the Supabase query builder: filters on eq / in_, pages with range."""
    def __init__(self, rows):
        self.rows = rows
    def select(self, *_a, **_k):
        return self
    def eq(self, k, v):
        return _Q([r for r in self.rows if r.get(k) == v])
    def in_(self, k, vs):
        return _Q([r for r in self.rows if r.get(k) in vs])
    def range(self, a, b):
        return _Q(self.rows[a:b + 1])
    def execute(self):
        return type("R", (), {"data": self.rows})()


class _DB:
    def __init__(self, tables):
        self.tables = tables
    def table(self, name):
        return _Q(self.tables.get(name, []))


def test_catalogue_counts_only_the_callers_store():
    db = _DB({
        "product_attributes": [{"shop_domain": SHOP, "product_id": str(i), "fit": "boxy" if i < 3 else None} for i in range(1205)]
                              + [{"shop_domain": "other.myshopify.com", "product_id": "x", "fit": None}],
        "brands": [{"id": "b1", "shopify_domain": SHOP}, {"id": "b2", "shopify_domain": "other.myshopify.com"}],
        "garments": [
            {"brand_id": "b1", "is_active": True, "size_chart": {"m": {"chest": 52}}, "sizes": {"m": "a.glb"}},
            {"brand_id": "b1", "is_active": True, "size_chart": {"m": {"chest": 52}}, "sizes": {}},
            {"brand_id": "b1", "is_active": False, "size_chart": {"m": {"chest": 52}}, "sizes": {"m": "b.glb"}},
            {"brand_id": "b2", "is_active": True, "size_chart": {"m": {"chest": 52}}, "sizes": {"m": "c.glb"}},
        ],
        "brand_size_charts": [{"id": "c1", "brand_id": "b2"}],
    })
    assert C._read_catalogue(db, SHOP) == {
        "products": 1205, "products_without_fit": 1202, "garments": 2,
        "garments_with_measurements": 2, "garments_in_3d": 1, "size_charts": 0,
    }
