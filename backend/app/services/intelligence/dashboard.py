"""
Everything the brand dashboard's overview shows, for any date range, from the same Facts the chat
uses (chat.load_facts: the engine's Dataset + fit answers + where each visit came from).

Definitions (shared with the chat tools): orders and items count every sales channel; revenue is
gross item price in EUR; "size-button uses" are widget sessions; sizes compare letter sizes only.
Comparisons are against the previous period of the same length.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Optional

from app.services.intelligence import geo
from app.services.intelligence.chat import LOOSE_FITS, MAIN_SIZES, TZ, Facts
from app.services.intelligence.data import eur, norm_size


def _in(ts: Optional[datetime], start: datetime, end: datetime) -> bool:
    return ts is not None and start <= ts < end


def _letters(c: Counter) -> dict[str, int]:
    return {z: c[z] for z in MAIN_SIZES if c.get(z)}


def _totals(f: Facts, start: datetime, end: datetime) -> dict:
    L = [l for l in f.ds.order_lines if _in(l.get("ordered_at"), start, end)]
    S = [s for s in f.ds.sessions if _in(s.get("created_at"), start, end)]
    items = sum(int(l.get("quantity") or 1) for l in L)
    orders = len({l["order_id"] for l in L})
    revenue = sum(eur(l) * int(l.get("quantity") or 1) for l in L)
    returned = sum(int(l.get("returned_qty") or 0) for l in L)
    return {"orders": orders, "items": items, "revenue_eur": round(revenue), "items_returned": returned,
            "size_button_uses": len(S), "avg_order_eur": round(revenue / orders) if orders else 0,
            "return_rate_pct": round(100 * returned / items, 1) if items else 0.0}


def build(f: Facts, start: datetime, end: datetime) -> dict:
    """start inclusive, end exclusive, both tz-aware."""
    span = end - start
    prev_start = start - span
    L = [l for l in f.ds.order_lines if _in(l.get("ordered_at"), start, end)]
    S = [s for s in f.ds.sessions if _in(s.get("created_at"), start, end)]
    avg_item = (sum(eur(l) * int(l.get("quantity") or 1) for l in f.ds.order_lines)
                / max(1, sum(int(l.get("quantity") or 1) for l in f.ds.order_lines)))

    # ---- series: daily up to ~4 months, weekly beyond
    weekly = span.days > 120
    def bucket(ts: datetime) -> str:
        d = ts.astimezone(TZ).date()
        return (d - timedelta(days=d.weekday())).isoformat() if weekly else d.isoformat()
    ser: dict[str, dict] = {}
    d0 = start.astimezone(TZ).date()
    last = (end - timedelta(microseconds=1)).astimezone(TZ).date()
    while d0 <= last:
        k = (d0 - timedelta(days=d0.weekday())).isoformat() if weekly else d0.isoformat()
        ser.setdefault(k, {"date": k, "orders": set(), "items": 0, "revenue_eur": 0.0, "items_returned": 0, "size_button_uses": 0})
        d0 += timedelta(days=1)
    for l in L:
        b = ser.setdefault(bucket(l["ordered_at"]), {"date": bucket(l["ordered_at"]), "orders": set(), "items": 0,
                                                       "revenue_eur": 0.0, "items_returned": 0, "size_button_uses": 0})
        q = int(l.get("quantity") or 1)
        b["orders"].add(l["order_id"]); b["items"] += q; b["revenue_eur"] += eur(l) * q
        b["items_returned"] += int(l.get("returned_qty") or 0)
    for s in S:
        ser[bucket(s["created_at"])]["size_button_uses"] += 1
    series = [{**b, "orders": len(b["orders"]), "revenue_eur": round(b["revenue_eur"])} for _, b in sorted(ser.items())]

    # ---- places
    countries: dict[str, dict] = defaultdict(lambda: {"sessions": 0, "orders": set(), "items": 0, "revenue_eur": 0.0,
                                                      "items_returned": 0, "given": Counter(), "bought": Counter()})
    cities: dict[tuple, dict] = defaultdict(lambda: {"sessions": 0, "orders": set(), "items": 0, "sizes": Counter()})
    unplaced = Counter()
    for s in S:
        country, city = f.session_place.get(s["session_id"], (s.get("country"), None))
        country = country or s.get("country")
        if not country:
            unplaced["size_checks_without_country"] += 1
            continue
        c = countries[country]; c["sessions"] += 1
        z = norm_size(s.get("size_recommended"))
        if z in MAIN_SIZES:
            c["given"][z] += 1
        hit = geo.city(country, city)
        if not hit:
            unplaced["size_checks_without_city"] += 1
            continue
        k = cities[(country, hit[2], hit[0], hit[1])]; k["sessions"] += 1
        if z in MAIN_SIZES:
            k["sizes"][z] += 1
    for l in L:
        q = int(l.get("quantity") or 1)
        country = l.get("country")
        if not country:
            unplaced["order_lines_without_country"] += 1
            continue
        c = countries[country]
        c["orders"].add(l["order_id"]); c["items"] += q; c["revenue_eur"] += eur(l) * q
        c["items_returned"] += int(l.get("returned_qty") or 0)
        z = norm_size(l.get("size_bought"))
        if z in MAIN_SIZES:
            c["bought"][z] += q
        hit = geo.city(country, l.get("city"))
        if hit:
            k = cities[(country, hit[2], hit[0], hit[1])]; k["orders"].add(l["order_id"]); k["items"] += q
    city_rows = sorted(({"city": k[1], "country": k[0], "lat": k[2], "lon": k[3], "sessions": v["sessions"],
                         "orders": len(v["orders"]), "items": v["items"], "sizes": _letters(v["sizes"])}
                        for k, v in cities.items()), key=lambda r: -(r["sessions"] + r["orders"]))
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
                             "orders": len(v["orders"]), "items": v["items"], "revenue_eur": round(v["revenue_eur"]),
                             "items_returned": v["items_returned"], "sizes": _letters(v["given"]),
                             "given": _letters(v["given"]), "bought": _letters(v["bought"])})
    country_rows.sort(key=lambda r: -(r["sessions"] + r["orders"]))

    # ---- sizes, sold out, fit, timing
    given = Counter(norm_size(s.get("size_recommended")) for s in S)
    bought: Counter = Counter()
    for l in L:
        z = norm_size(l.get("size_bought"))
        if z:
            bought[z] += int(l.get("quantity") or 1)
    so = Counter(norm_size(s["sold_out_size"]) for s in S if s.get("sold_out_size"))
    asked = Counter(a["fit"] for a in f.fit_answers if _in(a["created_at"], start, end))
    sold_fit: Counter = Counter()
    for l in L:
        sold_fit[f.product_fit.get(l["product_id"]) or "untagged"] += int(l.get("quantity") or 1)
    heat = Counter()
    for s in S:
        t = s["created_at"].astimezone(TZ); heat[(t.weekday(), t.hour)] += 1
    first_by_order: dict[str, datetime] = {}
    for l in L:
        first_by_order.setdefault(l["order_id"], l["ordered_at"])
    buy_hours = [0] * 24
    for t in first_by_order.values():
        buy_hours[t.astimezone(TZ).hour] += 1

    # ---- products
    prod: dict[str, dict] = defaultdict(lambda: {"items": 0, "revenue_eur": 0.0, "items_returned": 0, "sizes": Counter()})
    for l in L:
        p = prod[l.get("title") or l["product_id"]]
        q = int(l.get("quantity") or 1)
        p["items"] += q; p["revenue_eur"] += eur(l) * q; p["items_returned"] += int(l.get("returned_qty") or 0)
        p["fit"] = f.product_fit.get(l["product_id"]); p["category"] = f.ds.products.get(l["product_id"], {}).get("category")
        z = norm_size(l.get("size_bought"))
        if z:
            p["sizes"][z] += q
    products = sorted(({"title": t, "items": v["items"], "revenue_eur": round(v["revenue_eur"]), "items_returned": v["items_returned"],
                        "fit": v.get("fit"), "category": v.get("category"),
                        "best_size": v["sizes"].most_common(1)[0][0] if v["sizes"] else None}
                       for t, v in prod.items()), key=lambda r: -r["revenue_eur"])[:20]

    traced = [l for l in L if l.get("session_id") and l.get("size_recommended") and l.get("size_bought")]
    same = sum(1 for l in traced if norm_size(l["size_bought"]) == norm_size(l["size_recommended"]))

    first_order = f.first_order
    return {
        "range": {"start": start.isoformat(), "end": end.isoformat(), "days": max(1, round(span.total_seconds() / 86400)),
                  "granularity": "week" if weekly else "day",
                  "orders_recorded_since": first_order.isoformat() if first_order else None,
                  "previous": {"start": prev_start.isoformat(), "end": start.isoformat(),
                               "has_orders": bool(first_order and first_order < start)},
                  "loaded_at": f.loaded_at.isoformat()},
        "totals": _totals(f, start, end),
        "previous": _totals(f, prev_start, start),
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
        "recommendation": {"traced": len(traced), "same_size": same},
        "products": products,
        "gaps": {"returns_without_reason": sum(1 for l in L if (l.get("returned_qty") or 0) > 0 and not l.get("return_reason")),
                 "products_without_fit": sum(1 for p in f.ds.products.values() if not f.product_fit.get(str(p.get("product_id")))),
                 "order_lines_without_country": unplaced.get("order_lines_without_country", 0)},
        "catalogue": f.catalogue,
    }


def parse_range(start: Optional[str], end: Optional[str], days: Optional[int], now: Optional[datetime] = None) -> tuple[datetime, datetime]:
    """Dates are Amsterdam calendar days; `end` is inclusive. Without dates: the last `days` days up to now."""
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
    return now - timedelta(days=d), now
