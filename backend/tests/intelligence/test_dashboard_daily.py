"""Daily totals: stored day counters merge into the same overview, returns avoided is the comparison
Revan chose (size-button buyers vs buyers of the same products without it), and today has its own numbers."""
import json
from datetime import datetime, timedelta, timezone

from app.services.intelligence import chat as C
from app.services.intelligence import dashboard as D
from app.services.intelligence.data import Dataset

SHOP = "shop-a.myshopify.com"
NOW = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)


def _line(i, days_ago, ret=0, pid="p1", session=None, source="web", qty=1, returned_days_ago=None):
    returned_at = NOW - timedelta(days=returned_days_ago if returned_days_ago is not None else max(0, days_ago - 10), hours=2) if ret else None
    return {"returned_at": returned_at, "order_id": f"o{i}", "line_id": f"o{i}:0", "ordered_at": NOW - timedelta(days=days_ago, hours=1), "product_id": pid,
            "title": pid, "size_bought": "M", "quantity": qty, "unit_price": 50.0, "unit_price_eur": 50.0, "currency": "EUR",
            "source_name": source, "returned_qty": ret, "country": "Netherlands", "session_id": session,
            "size_recommended": "M" if session else None}


def _facts(lines, sessions=()):
    ds = Dataset(shop=SHOP, window_start=NOW - timedelta(days=365), window_end=NOW, order_lines=list(lines), sessions=list(sessions))
    return C.Facts(shop=SHOP, ds=ds, loaded_at=NOW)


def test_returns_avoided_compares_the_same_products():
    # p1: 40 others, 10 returned (25%); 20 with the button, 2 returned -> 5 expected, 3 avoided
    lines = [_line(i, 45, ret=1 if i < 10 else 0) for i in range(40)]
    lines += [_line(100 + i, 45, ret=1 if i < 2 else 0, session=f"s{i}") for i in range(20)]
    # POS lines never count toward the comparison (no button in a shop)
    lines += [_line(200 + i, 45, ret=1, source="pos") for i in range(30)]
    r = D.build(_facts(lines), *D.parse_range(None, None, 30, now=NOW))["returns"]
    assert r["orders_to"] == (NOW.date() - timedelta(days=D.MATURITY_DAYS)).isoformat()
    assert r["size_button"] == {"items": 20, "returned": 2, "rate_pct": 10.0}
    assert r["others"]["items"] == 40 and r["others"]["rate_pct"] == 25.0
    assert r["expected_without_button"] == 5.0 and r["avoided"] == 3
    assert r["co2_kg"] == round(3 * D.CO2_KG_PER_RETURN, 1)


def test_returns_avoided_is_never_negative_and_small_products_use_the_store_rate():
    lines = [_line(i, 40, pid="big", ret=1 if i < 5 else 0) for i in range(50)]          # store rate 10%
    lines += [_line(100 + i, 40, pid="small", ret=0) for i in range(3)]                    # too few others
    lines += [_line(200 + i, 40, pid="small", ret=1, session=f"s{i}") for i in range(10)]  # all came back
    r = D.build(_facts(lines), *D.parse_range(None, None, 7, now=NOW))["returns"]
    assert r["expected_without_button"] == round(10 * 5 / 53, 1)
    assert r["avoided"] == 0


def test_stored_payloads_round_trip_through_json_and_merge_the_same():
    lines = [_line(i, i % 20, ret=i % 7 == 0, session=f"s{i}" if i % 3 == 0 else None) for i in range(80)]
    sessions = [{"session_id": f"s{i}", "created_at": NOW - timedelta(days=i % 20, hours=2), "country": "Netherlands",
                 "size_recommended": "M", "sold_out_size": None, "product_id": None} for i in range(0, 80, 3)]
    f = _facts(lines, sessions)
    s, e = D.parse_range(None, None, 14, now=NOW)
    direct = D.build(f, s, e)
    stored = [(d, json.loads(json.dumps(D.day_payload(f, *D.day_bounds(d))))) for d in D.days_between(s, e)]
    prev = [json.loads(json.dumps(D.day_payload(f, *D.day_bounds(d)))) for d in D.days_between(D.previous_start(s, e), s)]
    merged = D.merge(stored, s, e, prev_t=D._sum_t(prev), avg_item=50.0, first_order=f.first_order, product_fit={},
                     product_category={}, products_without_fit=0, catalogue=None, loaded_at=NOW,
                     cohort=(lambda c: (c[0], c[1], [json.loads(json.dumps(D.day_payload(f, *D.day_bounds(d))))
                                                     for d in D.days_between(D.day_bounds(c[0])[0], D.day_bounds(c[1])[1])]))(D.cohort_window(s, e, NOW)))
    for k in ("totals", "previous", "series", "countries", "sizes", "recommendation", "returns", "heat", "buy_hours"):
        assert merged[k] == direct[k], k


def test_today_and_yesterday_numbers():
    lines = [_line(1, 0), _line(2, 20, ret=1, returned_days_ago=0), _line(3, 1), _line(4, 5)]
    d = D.build(_facts(lines), *D.parse_range(None, None, 7, now=NOW), with_today=True)
    assert d["today"]["date"] == "2026-12-08" and d["today"]["orders"] == 1 and d["today"]["items_returned"] == 1
    assert d["yesterday"]["orders"] == 1


def test_returns_count_on_the_day_they_came_in():
    # ordered 50 days ago, back 2 days ago: in the 7-day returns, not in the order's day
    lines = [_line(1, 50, ret=1, returned_days_ago=2), _line(2, 3)]
    d = D.build(_facts(lines), *D.parse_range(None, None, 7, now=NOW))
    assert d["totals"]["items_returned"] == 1 and d["totals"]["orders"] == 1
    assert sum(x["items_returned"] for x in d["series"]) == 1
    assert d["returns"]["items_returned"] == 1


def test_previous_period_is_the_same_number_of_whole_days():
    s, e = D.parse_range(None, None, 7, now=NOW)
    p = D.previous_start(s, e)
    assert len(D.days_between(p, s)) == 7 and (s - p) == timedelta(days=7)


# ------------------------------------------------------------------------------- overview from stored rows

class _Q:
    """Minimal stand-in for the PostgREST builder over dashboard_daily rows (eq/gte/lte/order/range,
    and 'alias:payload->key' column selects the way PostgREST returns them)."""
    def __init__(self, rows, cols="*"):
        self.rows, self.cols = rows, cols
    def select(self, cols="*", **_k):
        return _Q(self.rows, cols)
    def eq(self, k, v):
        return _Q([r for r in self.rows if r.get(k) == v], self.cols)
    def gte(self, k, v):
        return _Q([r for r in self.rows if r.get(k) >= v], self.cols)
    def lte(self, k, v):
        return _Q([r for r in self.rows if r.get(k) <= v], self.cols)
    def order(self, k, **_k):
        return _Q(sorted(self.rows, key=lambda r: r.get(k)), self.cols)
    def limit(self, n):
        return _Q(self.rows[:n], self.cols)
    def range(self, a, b):
        return _Q(self.rows[a:b + 1], self.cols)
    def execute(self):
        out = []
        for r in self.rows:
            row = {}
            for c in self.cols.split(","):
                if ":" in c:
                    alias, path = c.split(":"); col, key = path.split("->")
                    row[alias] = (r.get(col) or {}).get(key)
                else:
                    row[c] = r.get(c)
            out.append(row)
        return type("R", (), {"data": out})()


class _DB:
    def __init__(self, tables):
        self.tables = tables
    def table(self, name):
        return _Q(self.tables.get(name, []))


def test_overview_from_stored_rows_matches_build(monkeypatch):
    from app.services.intelligence import daily
    lines = [_line(i, i % 60, ret=i % 5 == 0, session=f"s{i}" if i % 3 == 0 else None) for i in range(200)]
    f = _facts(lines)
    stored = []
    for d in D.days_between(NOW - timedelta(days=400), NOW):
        p = json.loads(json.dumps(D.day_payload(f, *D.day_bounds(d))))
        stored.append({"shop_domain": SHOP, "day": d.isoformat(), "payload": p, "orders": p["t"]["orders"],
                       "items": p["t"]["items"], "revenue_eur": p["t"]["revenue_eur"], "first_order_at": p["first_order_at"]})
    monkeypatch.setattr(daily, "_store_meta", lambda c, s: {"fit": {}, "category": {}, "without_fit": 0, "catalogue": None})
    db = _DB({"dashboard_daily": stored})
    for n in (7, 30, 90):
        s, e = D.parse_range(None, None, n, now=NOW)
        raw = D.build(f, s, e, with_today=True)
        got = daily.overview(SHOP, s, e, now=NOW, client=db)
        for k in ("totals", "previous", "series", "returns", "today", "yesterday", "recommendation"):
            assert got[k] == raw[k], (n, k)
