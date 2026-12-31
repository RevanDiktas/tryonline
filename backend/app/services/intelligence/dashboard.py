"""
Everything the brand dashboard's overview shows, for any range of whole Amsterdam days.

Two steps, one definition:
  day_payload(facts, day_start, day_end)  counts one day of raw rows into plain counters
                                          (JSON, stored per store per day in dashboard_daily)
  merge(days, ...)                         adds day counters up into what the overview reads

build(facts, start, end) runs both on in-memory Facts (tests, the check script); production reads
the stored day rows (daily.py) and calls merge directly. The numbers are the same by construction.

Definitions (shared with the chat tools): orders and items count every sales channel; revenue is
gross item price in EUR; "size-button uses" are widget sessions; sizes compare letter sizes only.
Comparisons are against the previous period of the same length.

Returns count on the day they came in (Revan, 2026-12-31), not on the order day.

Returns avoided (estimate, 2026-12-31, Revan's choice of baseline): online items bought by size-button
users against online items of the same products bought without it, on orders at least MATURITY_DAYS
old (their returns have arrived): the range's length, shifted back MATURITY_DAYS. For each product, the others'
return rate (store-wide when the product has fewer than MIN_OTHER_ITEMS other items) times the
size-button items is what would have come back; avoided = that minus what did come back, never below
zero. A comparison, not proof of cause: the dashboard says so.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from typing import Iterable, Optional

from app.services.intelligence import geo
from app.services.intelligence.chat import LOOSE_FITS, MAIN_SIZES, TZ, Facts
from app.services.intelligence.config import Settings as _Settings
from app.services.intelligence.data import eur, is_web, norm_size

PAYLOAD_VERSION = 2
MIN_OTHER_ITEMS = 20
# Orders this old have had their returns arrive (engine setting: 30-day return window + 7 days).
MATURITY_DAYS = _Settings().return_maturity_days
# kg CO2e per return avoided: reverse transport + handling + repackaging of one returned apparel item.
# Univ. Bamberg EUROM 2022 (795 kt / 1.3 bn items, DE 2021) ~0.61 kg; Roichman et al. 2024, Resour.
# Conserv. Recycl. 210:107811, Table 1 (EU, 0.32-0.67 kg per item). NOT the ~5 kg in older docs:
# that only appears when production emissions of discarded returns are added. Checked 2026-12-31.
CO2_KG_PER_RETURN: Optional[float] = 0.6
CO2_SOURCE: Optional[str] = ("Reverse transport, handling and repackaging of one returned item "
                             "(Univ. Bamberg 2022; Roichman et al. 2024)")

T_KEYS = ("orders", "items", "revenue_eur", "items_returned", "size_button_uses")


def _in(ts: Optional[datetime], start: datetime, end: datetime) -> bool:
    return ts is not None and start <= ts < end


def _letters(c) -> dict[str, int]:
    return {z: int(c[z]) for z in MAIN_SIZES if c.get(z)}


def day_bounds(d: date) -> tuple[datetime, datetime]:
    """An Amsterdam calendar day as UTC [start, end)."""
    s = datetime.combine(d, time(0), tzinfo=TZ)
    e = datetime.combine(d + timedelta(days=1), time(0), tzinfo=TZ)
    return s.astimezone(timezone.utc), e.astimezone(timezone.utc)


def previous_start(start: datetime, end: datetime) -> datetime:
    """The previous period: the same number of whole Amsterdam days, just before start."""
    first = start.astimezone(TZ).date()
    return day_bounds(first - timedelta(days=len(days_between(start, end))))[0]


def days_between(start: datetime, end: datetime) -> list[date]:
    """Amsterdam days touched by [start, end)."""
    d0 = start.astimezone(TZ).date()
    last = (end - timedelta(microseconds=1)).astimezone(TZ).date()
    out = []
    while d0 <= last:
        out.append(d0)
        d0 += timedelta(days=1)
    return out


# ------------------------------------------------------------------------------- one day

def day_payload(f: Facts, start: datetime, end: datetime) -> dict:
    """Counters for the raw rows in [start, end) (normally one Amsterdam day). JSON-safe."""
    L = [l for l in f.ds.order_lines if _in(l.get("ordered_at"), start, end)]
    R = [l for l in f.ds.order_lines if (l.get("returned_qty") or 0) > 0 and _in(l.get("returned_at"), start, end)]
    S = [s for s in f.ds.sessions if _in(s.get("created_at"), start, end)]
    unplaced: Counter = Counter()
    countries: dict[str, dict] = {}
    cities: dict[str, dict] = {}

    def country_row(name):
        return countries.setdefault(name, {"sessions": 0, "orders": set(), "items": 0, "revenue_eur": 0.0,
                                           "items_returned": 0, "given": Counter(), "bought": Counter()})

    def city_row(country, hit):
        return cities.setdefault(f"{country}|{hit[2]}", {"country": country, "city": hit[2], "lat": hit[0], "lon": hit[1],
                                                         "sessions": 0, "orders": set(), "items": 0, "sizes": Counter()})

    given, so, heat = Counter(), Counter(), Counter()
    for s in S:
        z = norm_size(s.get("size_recommended"))
        if z:
            given[z] += 1
        if s.get("sold_out_size"):
            so[norm_size(s["sold_out_size"])] += 1
        heat[str(s["created_at"].astimezone(TZ).hour)] += 1
        country, city = f.session_place.get(s["session_id"], (s.get("country"), None))
        country = country or s.get("country")
        if not country:
            unplaced["size_checks_without_country"] += 1
            continue
        c = country_row(country); c["sessions"] += 1
        if z in MAIN_SIZES:
            c["given"][z] += 1
        hit = geo.city(country, city)
        if not hit:
            unplaced["size_checks_without_city"] += 1
            continue
        k = city_row(country, hit); k["sessions"] += 1
        if z in MAIN_SIZES:
            k["sizes"][z] += 1

    orders, items, revenue, returned = set(), 0, 0.0, 0
    bought: Counter = Counter()
    prods: dict[str, dict] = {}
    first_by_order: dict[str, datetime] = {}
    traced = same = no_reason = 0

    def prod_row(l):
        p = prods.setdefault(l.get("title") or l["product_id"], {"pid": l["product_id"], "items": 0, "revenue_eur": 0.0,
                                                                "items_returned": 0, "sizes": Counter(),
                                                                "ib": 0, "rb": 0, "iw": 0, "rw": 0})
        p["pid"] = l["product_id"]
        return p

    # Returns count on the day they came in (Revan, 2026-12-31), whatever day the order was.
    for l in R:
        r = int(l["returned_qty"])
        returned += r
        prod_row(l)["items_returned"] += r
        if not l.get("return_reason"):
            no_reason += 1
        if l.get("country"):
            country_row(l["country"])["items_returned"] += r
    for l in L:
        q = int(l.get("quantity") or 1)
        r = int(l.get("returned_qty") or 0)   # by order day: only for the size-button comparison
        v = eur(l) * q
        orders.add(l["order_id"]); items += q; revenue += v
        first_by_order.setdefault(l["order_id"], l["ordered_at"])
        z = norm_size(l.get("size_bought"))
        if z:
            bought[z] += q
        p = prod_row(l)
        p["items"] += q; p["revenue_eur"] += v
        if z:
            p["sizes"][z] += q
        if is_web(l):
            p["iw"] += q; p["rw"] += r
            if l.get("session_id"):
                p["ib"] += q; p["rb"] += r
        if l.get("session_id") and l.get("size_recommended") and l.get("size_bought"):
            traced += 1
            same += norm_size(l["size_bought"]) == norm_size(l["size_recommended"])
        country = l.get("country")
        if not country:
            unplaced["order_lines_without_country"] += 1
            continue
        c = country_row(country)
        c["orders"].add(l["order_id"]); c["items"] += q; c["revenue_eur"] += v
        if z in MAIN_SIZES:
            c["bought"][z] += q
        hit = geo.city(country, l.get("city"))
        if hit:
            k = city_row(country, hit); k["orders"].add(l["order_id"]); k["items"] += q

    buy_hours = Counter(str(t.astimezone(TZ).hour) for t in first_by_order.values())
    asked = Counter(a["fit"] for a in f.fit_answers if _in(a["created_at"], start, end))

    def plain(d: dict) -> dict:
        return {k: (len(v) if isinstance(v, set) else dict(v) if isinstance(v, Counter)
                    else round(v, 4) if isinstance(v, float) else v) for k, v in d.items()}

    return {
        "v": PAYLOAD_VERSION,
        "t": {"orders": len(orders), "items": items, "revenue_eur": round(revenue, 4), "items_returned": returned,
              "size_button_uses": len(S)},
        "first_order_at": min(first_by_order.values()).isoformat() if first_by_order else None,
        "countries": {k: plain(v) for k, v in countries.items()},
        "cities": {k: plain(v) for k, v in cities.items()},
        "unplaced": dict(unplaced),
        "given": dict(given), "bought": dict(bought), "sold_out": dict(so),
        "fit_asked": dict(asked), "heat": dict(heat), "buy_hours": dict(buy_hours),
        "products": {k: plain(v) for k, v in prods.items()},
        "traced": traced, "same_size": same, "returns_without_reason": no_reason,
    }


# ------------------------------------------------------------------------------- merge

def _sum_t(payloads: Iterable[dict]) -> dict:
    t = {k: 0 for k in T_KEYS}
    for p in payloads:
        for k in T_KEYS:
            t[k] += p["t"].get(k, 0)
    return t


def totals_view(t: dict) -> dict:
    orders, items = t["orders"], t["items"]
    return {"orders": orders, "items": items, "revenue_eur": round(t["revenue_eur"]), "items_returned": t["items_returned"],
            "size_button_uses": t["size_button_uses"], "avg_order_eur": round(t["revenue_eur"] / orders) if orders else 0,
            "return_rate_pct": round(100 * t["items_returned"] / items, 1) if items else 0.0}


def cohort_products(payloads: Iterable[dict]) -> dict[str, dict]:
    """Size-button vs other counters per product, summed over order days."""
    out: dict[str, dict] = {}
    for p in payloads:
        for title, q in p.get("products", {}).items():
            a = out.setdefault(title, {"ib": 0, "rb": 0, "iw": 0, "rw": 0})
            for k in a:
                a[k] += q.get(k, 0)
    return out


def returns_view(products: dict[str, dict], items_returned: int, items: int,
                 orders_from: Optional[date] = None, orders_to: Optional[date] = None) -> dict:
    """Returns (by the day they came in), returns avoided (estimate, on orders old enough for their
    returns to have arrived: `products` holds those orders' counters) and CO2."""
    ib = sum(p["ib"] for p in products.values()); rb = sum(p["rb"] for p in products.values())
    io = sum(p["iw"] - p["ib"] for p in products.values()); ro = sum(p["rw"] - p["rb"] for p in products.values())
    store_rate = ro / io if io else None
    expected = 0.0
    for p in products.values():
        if not p["ib"]:
            continue
        other_i, other_r = p["iw"] - p["ib"], p["rw"] - p["rb"]
        rate = other_r / other_i if other_i >= MIN_OTHER_ITEMS else store_rate
        if rate is not None:
            expected += p["ib"] * rate
    avoided = max(0, round(expected - rb)) if store_rate is not None and ib else 0
    co2 = round(avoided * CO2_KG_PER_RETURN, 1) if CO2_KG_PER_RETURN is not None else None
    return {
        "items_returned": items_returned, "return_rate_pct": round(100 * items_returned / items, 1) if items else 0.0,
        "size_button": {"items": ib, "returned": rb, "rate_pct": round(100 * rb / ib, 1) if ib else None},
        "others": {"items": io, "returned": ro, "rate_pct": round(100 * store_rate, 1) if store_rate is not None else None},
        "avoided": avoided, "expected_without_button": round(expected, 1),
        "orders_from": orders_from.isoformat() if orders_from else None,
        "orders_to": orders_to.isoformat() if orders_to else None, "maturity_days": MATURITY_DAYS,
        "method": "Online items bought by size-button users vs items of the same products bought without it. "
                  "An estimate from a comparison, not proof of cause.",
        "co2_kg": co2, "co2_kg_per_return": CO2_KG_PER_RETURN, "co2_source": CO2_SOURCE,
    }


def merge(days: list[tuple[date, dict]], start: datetime, end: datetime, *, prev_t: dict, avg_item: float,
          first_order: Optional[datetime], product_fit: dict[str, str], product_category: dict[str, Optional[str]],
          products_without_fit: int, catalogue: Optional[dict], loaded_at: datetime,
          today: Optional[tuple[date, dict]] = None, yesterday: Optional[tuple[date, dict]] = None,
          cohort: Optional[tuple[date, date, list[dict]]] = None,
          today_cohort: Optional[tuple[date, Optional[dict]]] = None,
          yesterday_cohort: Optional[tuple[date, Optional[dict]]] = None) -> dict:
    """days: (Amsterdam date, payload) for every day in [start, end), missing days allowed.
    cohort: (first, last order day, payloads) of the orders the returns-avoided estimate uses."""
    n_days = len(days_between(start, end))
    prev_start = previous_start(start, end)
    weekly = n_days > 120
    by_day = dict(days)
    P = list(by_day.values())

    def bucket(d: date) -> str:
        return (d - timedelta(days=d.weekday())).isoformat() if weekly else d.isoformat()

    ser: dict[str, dict] = {}
    for d in days_between(start, end):
        b = ser.setdefault(bucket(d), {"date": bucket(d), **{k: 0 for k in T_KEYS}})
        p = by_day.get(d)
        if p:
            for k in T_KEYS:
                b[k] += p["t"].get(k, 0)
    series = [{**b, "revenue_eur": round(b["revenue_eur"])} for _, b in sorted(ser.items())]

    countries: dict[str, dict] = defaultdict(lambda: {"sessions": 0, "orders": 0, "items": 0, "revenue_eur": 0.0,
                                                      "items_returned": 0, "given": Counter(), "bought": Counter()})
    cities: dict[str, dict] = {}
    unplaced, given, bought, so, asked, heat = Counter(), Counter(), Counter(), Counter(), Counter(), Counter()
    buy_hours = [0] * 24
    prods: dict[str, dict] = {}
    traced = same = no_reason = 0
    for d, p in by_day.items():
        for name, c in p["countries"].items():
            a = countries[name]
            for k in ("sessions", "orders", "items", "revenue_eur", "items_returned"):
                a[k] += c[k]
            a["given"].update(c["given"]); a["bought"].update(c["bought"])
        for key, c in p["cities"].items():
            a = cities.setdefault(key, {"country": c["country"], "city": c["city"], "lat": c["lat"], "lon": c["lon"],
                                        "sessions": 0, "orders": 0, "items": 0, "sizes": Counter()})
            a["sessions"] += c["sessions"]; a["orders"] += c["orders"]; a["items"] += c["items"]; a["sizes"].update(c["sizes"])
        unplaced.update(p["unplaced"]); given.update(p["given"]); bought.update(p["bought"])
        so.update(p["sold_out"]); asked.update(p["fit_asked"])
        wd = d.weekday()
        for h, n in p["heat"].items():
            heat[(wd, int(h))] += n
        for h, n in p["buy_hours"].items():
            buy_hours[int(h)] += n
        for title, q in p["products"].items():
            a = prods.setdefault(title, {"pid": q["pid"], "items": 0, "revenue_eur": 0.0, "items_returned": 0,
                                         "sizes": Counter(), "ib": 0, "rb": 0, "iw": 0, "rw": 0})
            a["pid"] = q["pid"]
            for k in ("items", "revenue_eur", "items_returned", "ib", "rb", "iw", "rw"):
                a[k] += q[k]
            a["sizes"].update(q["sizes"])
        traced += p["traced"]; same += p["same_size"]; no_reason += p["returns_without_reason"]

    city_rows = sorted(({"city": v["city"], "country": v["country"], "lat": v["lat"], "lon": v["lon"], "sessions": v["sessions"],
                         "orders": v["orders"], "items": v["items"], "sizes": _letters(v["sizes"])}
                        for v in cities.values()), key=lambda r: -(r["sessions"] + r["orders"]))
    centre: dict[str, list] = {}
    for r in city_rows:
        w = r["sessions"] + r["orders"]; a = centre.setdefault(r["country"], [0.0, 0.0, 0])
        a[0] += r["lat"] * w; a[1] += r["lon"] * w; a[2] += w
    country_rows = []
    for name, v in countries.items():
        if centre.get(name, [0, 0, 0])[2]:
            a = centre[name]; lat, lon = a[0] / a[2], a[1] / a[2]
        else:
            cap = geo.capital(name)
            if not cap:
                unplaced["countries_not_on_map"] += 1
                continue
            lat, lon = cap
        country_rows.append({"country": name, "lat": round(lat, 3), "lon": round(lon, 3), "sessions": v["sessions"],
                             "orders": v["orders"], "items": v["items"], "revenue_eur": round(v["revenue_eur"]),
                             "items_returned": v["items_returned"], "sizes": _letters(v["given"]),
                             "given": _letters(v["given"]), "bought": _letters(v["bought"])})
    country_rows.sort(key=lambda r: -(r["sessions"] + r["orders"]))

    sold_fit: Counter = Counter()
    for v in prods.values():
        sold_fit[product_fit.get(v["pid"]) or "untagged"] += v["items"]
    products = sorted(({"title": t, "items": v["items"], "revenue_eur": round(v["revenue_eur"]), "items_returned": v["items_returned"],
                        "fit": product_fit.get(v["pid"]), "category": product_category.get(v["pid"]),
                        "best_size": v["sizes"].most_common(1)[0][0] if v["sizes"] else None}
                       for t, v in prods.items()), key=lambda r: -r["revenue_eur"])[:20]

    t = _sum_t(P)
    out = {
        "range": {"start": start.isoformat(), "end": end.isoformat(), "days": n_days,
                  "granularity": "week" if weekly else "day",
                  "orders_recorded_since": first_order.isoformat() if first_order else None,
                  "previous": {"start": prev_start.isoformat(), "end": start.isoformat(),
                               "has_orders": bool(first_order and first_order < start)},
                  "loaded_at": loaded_at.isoformat()},
        "totals": totals_view(t),
        "previous": totals_view(prev_t),
        "series": series,
        "countries": country_rows,
        "cities": city_rows,
        "unplaced": dict(unplaced),
        "sizes": {"given": _letters(given), "bought": _letters(bought)},
        "sold_out": {"total": sum(so.values()), "by_size": _letters(so), "avg_item_eur": round(avg_item),
                     "demand_upper_eur": round(sum(so.values()) * avg_item)},
        "fit": {"asked": dict(asked), "sold": dict(sold_fit),
                "loose_asked_pct": round(100 * asked.get("loose", 0) / max(1, sum(asked.values())), 1),
                "loose_sold_pct": round(100 * sum(v for k, v in sold_fit.items() if k in LOOSE_FITS)
                                        / max(1, sum(v for k, v in sold_fit.items() if k != "untagged")), 1)},
        "heat": [[d, h, n] for (d, h), n in sorted(heat.items())],
        "buy_hours": buy_hours,
        "recommendation": {"traced": traced, "same_size": same},
        "products": products,
        "returns": returns_view(cohort_products(cohort[2]) if cohort else {}, t["items_returned"], t["items"],
                                cohort[0] if cohort else None, cohort[1] if cohort else None),
        "gaps": {"returns_without_reason": no_reason, "products_without_fit": products_without_fit,
                 "order_lines_without_country": unplaced.get("order_lines_without_country", 0)},
        "catalogue": catalogue,
    }
    if today is not None:
        out["today"] = _day_view(*today, cohort=today_cohort)
    if yesterday is not None:
        out["yesterday"] = _day_view(*yesterday, cohort=yesterday_cohort)
    return out


def _day_view(d: date, p: Optional[dict], cohort: Optional[tuple[date, Optional[dict]]] = None) -> dict:
    """One day's headline numbers for the today strip. Returns avoided: the orders of the day whose
    returns have just had time to arrive (MATURITY_DAYS earlier)."""
    p = p or {"t": {k: 0 for k in T_KEYS}, "products": {}}
    t = _sum_t([p])
    cp = cohort_products([cohort[1]] if cohort and cohort[1] else [])
    return {"date": d.isoformat(), **totals_view(t),
            "returns": returns_view(cp, t["items_returned"], t["items"],
                                    cohort[0] if cohort else None, cohort[0] if cohort else None)}


def cohort_window(start: datetime, end: datetime, now: datetime) -> tuple[date, date]:
    """Order days for the returns-avoided estimate: the range's length, ending MATURITY_DAYS before
    the range ends (and never later than MATURITY_DAYS before today)."""
    rng = days_between(start, end)
    last = min(rng[-1], now.astimezone(TZ).date()) - timedelta(days=MATURITY_DAYS)
    return last - timedelta(days=len(rng) - 1), last


# ------------------------------------------------------------------------------- in-memory

def build(f: Facts, start: datetime, end: datetime, with_today: bool = False) -> dict:
    """start inclusive, end exclusive, both tz-aware. Counts each Amsterdam day from Facts, then merges:
    the same path production takes from stored day rows."""
    prev_start = previous_start(start, end)

    def payloads(s: datetime, e: datetime) -> list[tuple[date, dict]]:
        out = []
        for d in days_between(s, e):
            ds, de = day_bounds(d)
            out.append((d, day_payload(f, max(ds, s), min(de, e))))
        return out

    all_lines = f.ds.order_lines
    q = sum(int(l.get("quantity") or 1) for l in all_lines)
    avg_item = sum(eur(l) * int(l.get("quantity") or 1) for l in all_lines) / max(1, q)
    today = yesterday = tc = yc = None
    if with_today:
        td = f.now.astimezone(TZ).date()
        today = (td, day_payload(f, *day_bounds(td)))
        yesterday = (td - timedelta(days=1), day_payload(f, *day_bounds(td - timedelta(days=1))))
        m = timedelta(days=MATURITY_DAYS)
        tc = (td - m, day_payload(f, *day_bounds(td - m)))
        yc = (td - m - timedelta(days=1), day_payload(f, *day_bounds(td - m - timedelta(days=1))))
    c0, c1 = cohort_window(start, end, f.now)
    cohort = (c0, c1, [p for _, p in payloads(day_bounds(c0)[0], day_bounds(c1)[1])])
    return merge(payloads(start, end), start, end, prev_t=_sum_t(p for _, p in payloads(prev_start, start)),
                 avg_item=avg_item, first_order=f.first_order, product_fit=f.product_fit,
                 product_category={pid: p.get("category") for pid, p in f.ds.products.items()},
                 products_without_fit=sum(1 for p in f.ds.products.values() if not f.product_fit.get(str(p.get("product_id")))),
                 catalogue=f.catalogue, loaded_at=f.loaded_at, today=today, yesterday=yesterday,
                 cohort=cohort, today_cohort=tc, yesterday_cohort=yc)


def parse_range(start: Optional[str], end: Optional[str], days: Optional[int], now: Optional[datetime] = None) -> tuple[datetime, datetime]:
    """Whole Amsterdam calendar days; `end` is inclusive. Without dates: the last `days` days including
    today (7 = today and the 6 days before). The end is never later than now."""
    now = now or datetime.now(timezone.utc)
    if start and end:
        s = datetime.fromisoformat(start).replace(tzinfo=TZ)
        e = datetime.fromisoformat(end).replace(tzinfo=TZ) + timedelta(days=1)
        if e <= s:
            raise ValueError("end must be on or after start")
        if (e - s).days > 731:
            raise ValueError("ranges up to two years")
        return s.astimezone(timezone.utc), min(e.astimezone(timezone.utc), now)
    d = max(1, min(int(days or 30), 731))
    today = now.astimezone(TZ).date()
    s, _ = day_bounds(today - timedelta(days=d - 1))
    return s, now
