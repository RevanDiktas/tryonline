"""
Brand chat: Claude answers a brand's questions from its own data.

Claude never does the maths. Every number comes from one of the fixed metric tools below,
computed from the same Dataset the intelligence engine uses (data.py definitions: norm_size,
eur, sessions, order lines). Claude picks the tools, then phrases the answer in one or two
sentences. Each tool also returns a chart spec the dashboard draws with its own components.

Scope: every read is for the one shop the caller is allowed to see (the route passes it in).
Nothing here writes.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo

from app.services.intelligence.data import Dataset, SupabaseSource, eur, norm_size, ordered_sizes, parse_ts

logger = logging.getLogger(__name__)

MODEL = "claude-opus-5-5"
MAX_TOOL_ROUNDS = 6
EFFORT = os.environ.get("BRAND_CHAT_EFFORT", "low")   # chat: low keeps answers fast; tools do the maths
CACHE_SECONDS = 600
TZ = ZoneInfo("Europe/Amsterdam")
WINDOWS = (("7 days", 7), ("30 days", 30), ("90 days", 90), ("6 months", 182), ("1 year", 365))
MAIN_SIZES = ["XS", "S", "M", "L", "XL", "XXL"]
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
LOOSE_FITS = {"relaxed", "oversized", "boxy"}


# ------------------------------------------------------------------------------- facts

@dataclass
class Facts:
    shop: str
    ds: Dataset
    fit_answers: list[dict] = field(default_factory=list)   # size_finder_completed: created_at, fit, country
    product_fit: dict[str, str] = field(default_factory=dict)
    session_place: dict[str, tuple] = field(default_factory=dict)   # session_id -> (country, city)
    catalogue: Optional[dict] = None   # counts of the store's products and garments; None = not read
    loaded_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def now(self) -> datetime:
        return self.loaded_at

    @property
    def first_order(self) -> Optional[datetime]:
        return min((l["ordered_at"] for l in self.ds.order_lines if l.get("ordered_at")), default=None)


_cache: dict[str, tuple[float, Facts]] = {}
_lock = threading.Lock()


def _read_fit(client, shop: str, start: datetime) -> tuple[list[dict], dict[str, str]]:
    rows, offset = [], 0
    while True:
        batch = (client.table("analytics_events").select("created_at,preferred_fit,country")
                 .eq("shop_domain", shop).eq("event_type", "size_finder_completed")
                 .gte("created_at", start.isoformat()).order("created_at")
                 .range(offset, offset + 999).execute().data or [])
        rows += batch
        offset += len(batch)
        if len(batch) < 1000:
            break
    answers = [{"created_at": parse_ts(r["created_at"]), "fit": (r.get("preferred_fit") or "").lower(),
                "country": r.get("country")} for r in rows if r.get("preferred_fit")]
    attrs = client.table("product_attributes").select("product_id,fit").eq("shop_domain", shop).execute().data or []
    return answers, {str(a["product_id"]): (a.get("fit") or "").lower() for a in attrs if a.get("fit")}


def _read_places(client, shop: str, start: datetime) -> dict[str, tuple]:
    """First country / city seen for each widget session (the events carry them; sessions do not)."""
    out: dict[str, tuple] = {}
    offset = 0
    while True:
        batch = (client.table("analytics_events").select("id,session_id,country,city")
                 .eq("shop_domain", shop).gte("created_at", start.isoformat()).not_.is_("session_id", "null")
                 .order("created_at").order("id").range(offset, offset + 999).execute().data or [])
        for r in batch:
            sid = str(r["session_id"])
            c, city = out.get(sid, (None, None))
            out[sid] = (c or r.get("country"), city or r.get("city"))
        offset += len(batch)
        if len(batch) < 1000:
            return out


def _read_catalogue(client, shop: str) -> dict:
    """What the store has set up: Shopify products (synced storefront), how many lack a fit tag,
    garments with measurements, garments with 3D models, and brand size charts."""
    attrs, offset = [], 0
    while True:
        batch = (client.table("product_attributes").select("product_id,fit").eq("shop_domain", shop)
                 .range(offset, offset + 999).execute().data or [])
        attrs += batch
        offset += len(batch)
        if len(batch) < 1000:
            break
    brand_ids = [b["id"] for b in (client.table("brands").select("id").eq("shopify_domain", shop).execute().data or [])]
    garments, charts = [], 0
    if brand_ids:
        garments = (client.table("garments").select("size_chart,sizes").in_("brand_id", brand_ids)
                    .eq("is_active", True).execute().data or [])
        charts = len(client.table("brand_size_charts").select("id").in_("brand_id", brand_ids).execute().data or [])
    return {
        "products": len(attrs),
        "products_without_fit": sum(1 for a in attrs if not (a.get("fit") or "").strip()),
        "garments": len(garments),
        "garments_with_measurements": sum(1 for g in garments if g.get("size_chart")),
        "garments_in_3d": sum(1 for g in garments if any((g.get("sizes") or {}).values())),
        "size_charts": charts,
    }


def load_facts(shop: str, source: Optional[SupabaseSource] = None) -> Facts:
    with _lock:
        hit = _cache.get(shop)
        if hit and time.time() - hit[0] < CACHE_SECONDS:
            return hit[1]
    src = source or SupabaseSource()
    now = datetime.now(timezone.utc)
    start = now - timedelta(days=365)
    ds = src.load(shop, start, now)
    try:
        answers, pfit = _read_fit(src.client, shop, start)
    except Exception as exc:   # fit is optional context; the rest still answers
        logger.warning("chat: fit read failed: %s", exc)
        answers, pfit = [], {}
    try:
        places = _read_places(src.client, shop, start)
    except Exception as exc:
        logger.warning("chat: place read failed: %s", exc)
        places = {}
    try:
        catalogue = _read_catalogue(src.client, shop)
    except Exception as exc:
        logger.warning("chat: catalogue read failed: %s", exc)
        catalogue = None
    facts = Facts(shop=shop, ds=ds, fit_answers=answers, product_fit=pfit, session_place=places,
                  catalogue=catalogue, loaded_at=now)
    with _lock:
        _cache[shop] = (time.time(), facts)
    return facts


# ------------------------------------------------------------------------------- helpers

def _since(f: Facts, days: int) -> datetime:
    return f.now - timedelta(days=days)


def _lines(f: Facts, days: int = 365, country: Optional[str] = None, category: Optional[str] = None,
           search: Optional[str] = None) -> list[dict]:
    cut = _since(f, days)
    out = []
    for l in f.ds.order_lines:
        if not l.get("ordered_at") or l["ordered_at"] < cut:
            continue
        if country and (l.get("country") or "") != country:
            continue
        if category and (f.ds.products.get(l["product_id"], {}).get("category") or "") != category:
            continue
        if search and search.lower() not in (l.get("title") or "").lower():
            continue
        out.append(l)
    return out


def _sessions(f: Facts, days: int = 365, country: Optional[str] = None) -> list[dict]:
    cut = _since(f, days)
    return [s for s in f.ds.sessions if s.get("created_at") and s["created_at"] >= cut
            and (not country or (s.get("country") or "") == country)]


def _countries(f: Facts) -> list[str]:
    c = Counter(l.get("country") for l in f.ds.order_lines if l.get("country"))
    c.update(s.get("country") for s in f.ds.sessions if s.get("country"))
    return [k for k, _ in c.most_common()]


def _match_country(f: Facts, name: Optional[str]) -> Optional[str]:
    if not name:
        return None
    n = name.strip().lower()
    aliases = {"nl": "netherlands", "holland": "netherlands", "uk": "united kingdom", "gb": "united kingdom",
               "us": "united states", "usa": "united states", "de": "germany", "fr": "france", "be": "belgium"}
    n = aliases.get(n, n)
    for c in _countries(f):
        if c.lower() == n:
            return c
    raise ToolError(f"No data for country '{name}'. Countries with data: {', '.join(_countries(f)[:15])}")


def _categories(f: Facts) -> list[str]:
    return sorted({p.get("category") for p in f.ds.products.values() if p.get("category")})


def _units(lines) -> int:
    return sum(int(l.get("quantity") or 1) for l in lines)


def _revenue(lines) -> float:
    return sum(eur(l) * int(l.get("quantity") or 1) for l in lines)


def _returned(lines) -> int:
    return sum(int(l.get("returned_qty") or 0) for l in lines)


def _avg_item(f: Facts) -> float:
    u = _units(f.ds.order_lines)
    return _revenue(f.ds.order_lines) / u if u else 0.0


def _size_counts(values) -> dict[str, int]:
    c = Counter(norm_size(v) for v in values if norm_size(v))
    return {k: c[k] for k in ordered_sizes(c.keys())}


def _letters(counts: dict[str, int]) -> tuple[dict[str, int], dict[str, int]]:
    """Letter sizes (XS..XXL) apart from number sizes (shoes, jeans), which do not share a scale."""
    return ({k: v for k, v in counts.items() if k in MAIN_SIZES}, {k: v for k, v in counts.items() if k not in MAIN_SIZES})


def _shares(counts: dict[str, int]) -> dict[str, float]:
    t = sum(counts.values())
    return {k: round(100 * v / t, 1) for k, v in counts.items()} if t else {}


def _per_n(counts: dict[str, int], n: int, sizes: list[str]) -> list[int]:
    """Largest-remainder split of n pieces over sizes by counts."""
    t = sum(counts.get(z, 0) for z in sizes)
    if not t:
        return [0] * len(sizes)
    raw = [n * counts.get(z, 0) / t for z in sizes]
    base = [int(r) for r in raw]
    left = n - sum(base)
    for i in sorted(range(len(sizes)), key=lambda i: raw[i] - base[i], reverse=True)[:left]:
        base[i] += 1
    return base


LABELS = {"orders": "Orders", "items": "Items", "revenue_eur": "Revenue (€)", "items_returned": "Items returned",
          "size_button_uses": "Size-button uses"}


def _label(key: str) -> str:
    return LABELS.get(key, key.replace("_", " ").capitalize())


def _week(dt: datetime) -> str:
    d = dt.astimezone(TZ).date()
    monday = d - timedelta(days=d.weekday())
    return monday.isoformat()


def _date_span(f: Facts, days: int) -> str:
    start = max(_since(f, days), f.first_order or _since(f, days))
    return f"{start.astimezone(TZ):%-d %b %Y} to {f.now.astimezone(TZ):%-d %b %Y}"


class ToolError(Exception):
    pass


# ------------------------------------------------------------------------------- tools
# Each returns (result for Claude, chart spec or None, globe focus or None).

def t_overview(f: Facts, metric: str = "orders") -> tuple:
    rows = []
    for label, d in WINDOWS:
        L = _lines(f, d)
        rows.append({"window": label, "orders": len({l["order_id"] for l in L}), "items": _units(L),
                     "revenue_eur": round(_revenue(L)), "items_returned": _returned(L),
                     "size_button_uses": len(_sessions(f, d))})
    web = [l for l in f.ds.order_lines if str(l.get("source_name") or "web").lower() == "web"]
    key = {"orders": "orders", "revenue": "revenue_eur", "items": "items", "returns": "items_returned",
           "size_button": "size_button_uses"}.get(metric, "orders")
    chart = {"type": "bars", "title": _label(key), "unit": "eur" if key == "revenue_eur" else "count",
             "rows": [{"name": r["window"], "v": r[key]} for r in rows]}
    return ({"windows": rows, "orders_recorded_since": f.first_order.astimezone(TZ).strftime("%-d %b %Y") if f.first_order else None,
             "note": "All sales channels (online store, POS, other apps). Revenue is gross item price in EUR before discounts.",
             "online_store_share_of_items_pct": round(100 * _units(web) / max(1, _units(f.ds.order_lines)))}, chart, None)


def t_sizes(f: Facts, country: Optional[str] = None, category: Optional[str] = None, days: int = 365) -> tuple:
    c = _match_country(f, country)
    if category and category not in _categories(f):
        raise ToolError(f"Unknown category '{category}'. Categories: {', '.join(_categories(f))}")
    given = _size_counts(s.get("size_recommended") for s in _sessions(f, days, c))
    bought: Counter = Counter()
    for l in _lines(f, days, c, category):
        z = norm_size(l.get("size_bought"))
        if z:
            bought[z] += int(l.get("quantity") or 1)
    bought_all = {k: bought[k] for k in ordered_sizes(bought.keys())}
    given, other_given = _letters(given)
    bought_d, other_bought = _letters(bought_all)
    note = "Size-button results are not split by category (the widget does not send the product yet)." if category else None
    return ({"scope": c or "all countries", "category": category, "period": _date_span(f, days),
             "size_button_results": given, "size_button_share_pct": _shares(given),
             "items_bought_by_size": bought_d, "bought_share_pct": _shares(bought_d),
             "number_sizes_left_out": {"size_button": sum(other_given.values()), "bought": sum(other_bought.values())},
             "note": note},
            {"type": "sizes", "title": f"Sizes · {c or 'all countries'}{' · ' + category if category else ''}",
             "given": given, "bought": bought_d}, c)


def t_countries(f: Facts, metric: str = "orders", days: int = 365, limit: int = 10) -> tuple:
    agg: dict[str, dict] = defaultdict(lambda: {"orders": set(), "items": 0, "revenue_eur": 0.0, "items_returned": 0,
                                                "size_button_uses": 0, "given": Counter(), "bought": Counter()})
    for l in _lines(f, days):
        a = agg[l.get("country") or "Unknown"]
        a["orders"].add(l["order_id"]); q = int(l.get("quantity") or 1)
        a["items"] += q; a["revenue_eur"] += eur(l) * q; a["items_returned"] += int(l.get("returned_qty") or 0)
        if norm_size(l.get("size_bought")):
            a["bought"][norm_size(l["size_bought"])] += q
    for s in _sessions(f, days):
        a = agg[s.get("country") or "Unknown"]
        a["size_button_uses"] += 1
        if s.get("size_recommended"):
            a["given"][s["size_recommended"]] += 1
    rows = []
    for name, a in agg.items():
        rows.append({"country": name, "orders": len(a["orders"]), "items": a["items"], "revenue_eur": round(a["revenue_eur"]),
                     "items_returned": a["items_returned"], "size_button_uses": a["size_button_uses"],
                     "most_given_size": a["given"].most_common(1)[0][0] if a["given"] else None,
                     "most_bought_size": a["bought"].most_common(1)[0][0] if a["bought"] else None})
    key = metric if metric in ("orders", "items", "revenue_eur", "items_returned", "size_button_uses") else "orders"
    rows.sort(key=lambda r: r[key], reverse=True)
    rows = rows[:max(1, min(limit, 25))]
    return ({"period": _date_span(f, days), "sorted_by": key, "countries": rows},
            {"type": "hbars", "title": f"{_label(key)} by country", "unit": "eur" if key == "revenue_eur" else "count",
             "rows": [{"name": r["country"], "v": r[key]} for r in rows]}, None)


def t_sold_out(f: Facts, country: Optional[str] = None, days: int = 365) -> tuple:
    c = _match_country(f, country)
    S = [s for s in _sessions(f, days, c) if s.get("sold_out_size")]
    by, numbers = _letters(_size_counts(s["sold_out_size"] for s in S))
    avg = _avg_item(f)
    return ({"scope": c or "all countries", "period": _date_span(f, days),
             "times_shoppers_size_was_sold_out": len(S), "by_size": by, "number_sizes": numbers,
             "average_item_price_eur": round(avg),
             "demand_at_risk_eur_upper_bound": round(len(S) * avg),
             "note": "Upper bound: assumes each of those shoppers would have bought one item at the average price. "
                     "Some bought another size or came back later."},
            {"type": "hbars", "title": "Size sold out when the shopper looked", "unit": "count",
             "rows": [{"name": k, "v": v} for k, v in by.items()]}, c)


def t_products(f: Facts, sort_by: str = "revenue", category: Optional[str] = None, search: Optional[str] = None,
               days: int = 365, limit: int = 10) -> tuple:
    if category and category not in _categories(f):
        raise ToolError(f"Unknown category '{category}'. Categories: {', '.join(_categories(f))}")
    agg: dict[str, dict] = defaultdict(lambda: {"items": 0, "revenue_eur": 0.0, "items_returned": 0, "sizes": Counter()})
    for l in _lines(f, days, None, category, search):
        a = agg[l.get("title") or l["product_id"]]
        q = int(l.get("quantity") or 1)
        a["items"] += q; a["revenue_eur"] += eur(l) * q; a["items_returned"] += int(l.get("returned_qty") or 0)
        a["fit"] = f.product_fit.get(l["product_id"]) or None
        a["category"] = f.ds.products.get(l["product_id"], {}).get("category")
        if norm_size(l.get("size_bought")):
            a["sizes"][norm_size(l["size_bought"])] += q
    key = {"revenue": "revenue_eur", "units": "items", "items": "items", "returns": "items_returned"}.get(sort_by, "revenue_eur")
    rows = [{"product": t, "items": a["items"], "revenue_eur": round(a["revenue_eur"]), "items_returned": a["items_returned"],
             "category": a.get("category"), "fit_tag": a.get("fit"),
             "best_selling_size": a["sizes"].most_common(1)[0][0] if a["sizes"] else None} for t, a in agg.items()]
    rows.sort(key=lambda r: r[key], reverse=True)
    rows = rows[:max(1, min(limit, 25))]
    return ({"period": _date_span(f, days), "sorted_by": key, "products_matched": len(agg), "products": rows},
            {"type": "hbars", "title": f"Top products · {_label(key).lower()}", "unit": "eur" if key == "revenue_eur" else "count",
             "rows": [{"name": r["product"], "v": r[key]} for r in rows]}, None)


def t_categories(f: Facts, days: int = 365) -> tuple:
    agg: dict[str, dict] = defaultdict(lambda: {"items": 0, "revenue_eur": 0.0, "items_returned": 0})
    for l in _lines(f, days):
        a = agg[f.ds.products.get(l["product_id"], {}).get("category") or "untagged"]
        q = int(l.get("quantity") or 1)
        a["items"] += q; a["revenue_eur"] += eur(l) * q; a["items_returned"] += int(l.get("returned_qty") or 0)
    rows = sorted(({"category": k, "items": v["items"], "revenue_eur": round(v["revenue_eur"]),
                    "items_returned": v["items_returned"]} for k, v in agg.items()), key=lambda r: -r["revenue_eur"])
    return ({"period": _date_span(f, days), "categories": rows},
            {"type": "hbars", "title": "Revenue by category", "unit": "eur",
             "rows": [{"name": r["category"], "v": r["revenue_eur"]} for r in rows]}, None)


def t_trend(f: Facts, metric: str = "orders", days: int = 90) -> tuple:
    buckets: dict[str, dict] = defaultdict(lambda: {"orders": set(), "items": 0, "revenue_eur": 0.0, "discount_eur": 0.0,
                                                    "items_returned": 0, "size_button_uses": 0})
    for l in _lines(f, days):
        b = buckets[_week(l["ordered_at"])]
        q = int(l.get("quantity") or 1)
        b["orders"].add(l["order_id"]); b["items"] += q; b["revenue_eur"] += eur(l) * q
        b["items_returned"] += int(l.get("returned_qty") or 0)
        b["discount_eur"] += float(l.get("discount_amount") or 0) if str(l.get("currency") or "").upper() == "EUR" else 0.0
    for s in _sessions(f, days):
        buckets[_week(s["created_at"])]["size_button_uses"] += 1
    key = metric if metric in ("orders", "items", "revenue_eur", "items_returned", "size_button_uses") else "orders"
    rows = []
    for wk in sorted(buckets):
        b = buckets[wk]
        rows.append({"week_starting": wk, "orders": len(b["orders"]), "items": b["items"], "revenue_eur": round(b["revenue_eur"]),
                     "discount_eur": round(b["discount_eur"]),
                     "discount_pct_of_revenue": round(100 * b["discount_eur"] / b["revenue_eur"], 1) if b["revenue_eur"] else None,
                     "items_returned": b["items_returned"], "size_button_uses": b["size_button_uses"]})
    cur = _week(f.now)
    note = f"The week starting {cur} is not over yet." if rows and rows[-1]["week_starting"] == cur else None
    label = lambda wk: datetime.fromisoformat(wk).strftime("%-d %b")
    return ({"period": _date_span(f, days), "weeks": rows, "note": note},
            {"type": "columns", "title": f"{_label(key)} per week", "unit": "eur" if key == "revenue_eur" else "count",
             "rows": [{"name": label(r["week_starting"]), "v": r[key]} for r in rows]}, None)


def t_timing(f: Facts, what: str = "purchases", days: int = 365) -> tuple:
    hours, dows = [0] * 24, [0] * 7
    if what == "size_checks":
        stamps = [s["created_at"] for s in _sessions(f, days)]
    else:
        first: dict[str, datetime] = {}
        for l in _lines(f, days):
            first.setdefault(l["order_id"], l["ordered_at"])
        stamps = list(first.values())
    for t in stamps:
        lt = t.astimezone(TZ)
        hours[lt.hour] += 1; dows[lt.weekday()] += 1
    peak_h = max(range(24), key=lambda h: hours[h]) if stamps else None
    peak_d = max(range(7), key=lambda d: dows[d]) if stamps else None
    return ({"what": what, "period": _date_span(f, days), "timezone": "Amsterdam", "n": len(stamps),
             "by_hour": hours, "by_weekday": dict(zip(DAYS, dows)),
             "peak_hour": f"{peak_h:02d}:00" if peak_h is not None else None, "peak_day": DAYS[peak_d] if peak_d is not None else None},
            {"type": "columns", "title": f"{'Size checks' if what == 'size_checks' else 'Orders'} by hour (Amsterdam)", "unit": "count",
             "rows": [{"name": f"{h:02d}", "v": hours[h]} for h in range(24)]}, None)


def t_fit(f: Facts, days: int = 365) -> tuple:
    cut = _since(f, days)
    asked = Counter(a["fit"] for a in f.fit_answers if a["created_at"] and a["created_at"] >= cut)
    sold: Counter = Counter()
    for l in _lines(f, days):
        sold[f.product_fit.get(l["product_id"]) or "no fit tag"] += int(l.get("quantity") or 1)
    tagged = sum(v for k, v in sold.items() if k != "no fit tag")
    loose_sold = sum(v for k, v in sold.items() if k in LOOSE_FITS)
    asked_total = sum(asked.values())
    return ({"period": _date_span(f, days),
             "fit_shoppers_asked_for": dict(asked), "loose_asked_pct": round(100 * asked.get("loose", 0) / asked_total, 1) if asked_total else None,
             "items_sold_by_product_fit_tag": dict(sold),
             "loose_fits_share_of_tagged_items_pct": round(100 * loose_sold / tagged, 1) if tagged else None,
             "note": "Shopper answer comes from the size quiz (loose / regular / tight-slim). Product fit comes from the "
                     "store's product fit tags; untagged products are left out of the share. No product is tagged boxy."},
            {"type": "hbars", "title": "Fit shoppers ask for", "unit": "count",
             "rows": [{"name": k.capitalize(), "v": v} for k, v in asked.most_common()]}, None)


def t_recommendation(f: Facts, days: int = 365) -> tuple:
    L = [l for l in _lines(f, days) if l.get("session_id") and l.get("size_recommended") and l.get("size_bought")]
    same = [l for l in L if norm_size(l["size_bought"]) == norm_size(l["size_recommended"])]
    diff = [l for l in L if l not in same]
    rr = lambda ls: round(100 * _returned(ls) / max(1, _units(ls)), 1)
    return ({"period": _date_span(f, days), "purchases_traced_to_a_size_check": len(L),
             "bought_the_recommended_size": len(same), "bought_another_size": len(diff),
             "return_rate_pct_recommended_size": rr(same) if same else None,
             "return_rate_pct_other_size": rr(diff) if diff else None,
             "note": "Only purchases where the shopper used the size button in the same visit and agreed to analytics "
                     "can be traced. Correlation, not proof that the button caused the size choice."},
            {"type": "hbars", "title": "Traced purchases", "unit": "count",
             "rows": [{"name": "Recommended size", "v": len(same)}, {"name": "Other size", "v": len(diff)}]}, None)


MIN_SALES_FOR_SPLIT = 100      # fewer items sold in scope than this: split by the size button instead
MIN_GIVEN_FOR_RATE = 20        # a size needs this many size-button results for its own sold-out rate
MAX_SOLD_OUT_RATE = 0.6        # cap, so a size that was nearly always gone cannot blow up the split
MIN_TRACED_FOR_SHIFT = 5       # traced purchases of a given size needed to use how buyers moved from it


def _sold_out_rates(sessions: list[dict], sizes: list[str]) -> dict[str, float]:
    """Share of size-button shoppers per size who found that size sold out. A size with few results
    takes the overall rate."""
    given = Counter(norm_size(s.get("size_recommended")) for s in sessions if norm_size(s.get("size_recommended")))
    gone = Counter(norm_size(s.get("sold_out_size")) for s in sessions if norm_size(s.get("sold_out_size")))
    tg = sum(given[z] for z in sizes)
    overall = min(MAX_SOLD_OUT_RATE, sum(gone[z] for z in sizes) / tg) if tg else 0.0
    return {z: min(MAX_SOLD_OUT_RATE, gone[z] / given[z]) if given[z] >= MIN_GIVEN_FOR_RATE else overall for z in sizes}


def _buyer_shift(lines: list[dict]) -> dict[str, Counter]:
    """For each size the button gave, the sizes buyers then bought (traced purchases)."""
    out: dict[str, Counter] = defaultdict(Counter)
    for l in lines:
        g, b = norm_size(l.get("size_recommended")), norm_size(l.get("size_bought"))
        if g in MAIN_SIZES and b in MAIN_SIZES:
            out[g][b] += int(l.get("quantity") or 1)
    return out


def t_production(f: Facts, pieces: int = 100, country: Optional[str] = None, category: Optional[str] = None) -> tuple:
    """Split N pieces over letter sizes by demand. Main method: items sold in the scope, with sales
    lost to sold-out sizes added back (sold / share of shoppers who found the size in stock). With too
    few sales: the size button's results, moved the way traced buyers moved from them."""
    c = _match_country(f, country)
    if category and category not in _categories(f):
        raise ToolError(f"Unknown category '{category}'. Categories: {', '.join(_categories(f))}")
    pieces = max(10, min(int(pieces), 100000))
    sessions = _sessions(f, 365, c)
    lines = _lines(f, 365, c, category)
    bought: Counter = Counter()
    for l in lines:
        z = norm_size(l.get("size_bought"))
        if z in MAIN_SIZES:
            bought[z] += int(l.get("quantity") or 1)
    given = Counter(norm_size(s.get("size_recommended")) for s in sessions if norm_size(s.get("size_recommended")) in MAIN_SIZES)
    sizes = [z for z in MAIN_SIZES if given.get(z) or bought.get(z)]
    rates = _sold_out_rates(sessions, sizes)
    sold_total = sum(bought.values())

    if sold_total >= MIN_SALES_FOR_SPLIT:
        method = "sales_plus_sold_out"
        demand = {z: bought[z] / (1 - rates[z]) for z in sizes}
        basis = (f"{sold_total} items sold{' in ' + category if category else ''} in the past year, with sales lost "
                 f"to sold-out sizes added back")
    else:
        method = "size_button"
        shift = _buyer_shift(_lines(f, 365, c))
        demand = defaultdict(float)
        for g in sizes:
            moved = shift.get(g)
            if moved and sum(moved.values()) >= MIN_TRACED_FOR_SHIFT:
                t = sum(moved.values())
                for b, n in moved.items():
                    demand[b] += given[g] * n / t
            else:
                demand[g] += given[g]
        sizes = [z for z in MAIN_SIZES if demand.get(z) or bought.get(z)]
        basis = (f"only {sold_total} items sold{' in ' + category if category else ''}, so this follows the "
                 f"{sum(given.values())} sizes the size button gave, moved the way buyers moved from them")

    weights = {z: round(demand.get(z, 0) * 1000) for z in sizes}
    make, sold = _per_n(weights, pieces, sizes), _per_n(dict(bought), pieces, sizes)
    by_button = _per_n(dict(given), pieces, sizes)
    return ({"pieces": pieces, "scope": c or "all countries", "category": category, "method": method,
             "split": dict(zip(sizes, make)), "split_by_what_sold": dict(zip(sizes, sold)),
             "split_by_size_button_only": dict(zip(sizes, by_button)),
             "sold_out_rate_pct": {z: round(100 * rates[z]) for z in sizes},
             "based_on": basis, "items_sold": sold_total, "size_button_results": sum(given.values()),
             "note": "Estimate. 'split' is the recommendation: demand per size from what sold, plus what sold-out "
                     "sizes cost (shoppers who found their size gone). 'split_by_size_button_only' counts everyone "
                     "who checked a size, buyers or not, across all categories; quote it only if asked."},
            {"type": "split", "title": f"{pieces} pieces · {c or 'all countries'}{' · ' + category if category else ''}",
             "sizes": sizes, "make": make, "sold": sold}, c)


def t_data_gaps(f: Facts) -> tuple:
    n = f.ds.counts()
    untagged = sum(1 for p in f.ds.products.values() if not f.product_fit.get(str(p.get("product_id"))))
    return ({"returns_with_a_reason": n["returns_with_reason"], "returned_lines": n["returned_lines"],
             "products_without_fit_tag": untagged, "products": n["products"],
             "purchases_traced_to_a_size_check": n["order_lines_attributed"], "order_lines": n["order_lines"],
             "visits_linked_across_days": "not yet: the store has no cookie banner, so EU visits cannot be linked",
             "orders_recorded_since": f.first_order.astimezone(TZ).strftime("%-d %b %Y") if f.first_order else None,
             "size_button_events_with_product": "few: the widget does not send the product with most size checks yet"},
            None, None)


TOOLS: dict[str, tuple[Callable, dict, str]] = {}


def _tool(name: str, fn: Callable, desc: str, props: dict, required: Optional[list] = None):
    TOOLS[name] = (fn, {"type": "object", "properties": props, "required": required or [], "additionalProperties": False}, desc)


_DAYS = {"type": "integer", "enum": [7, 30, 90, 182, 365], "description": "Look-back window in days (182 = 6 months)."}
_COUNTRY = {"type": "string", "description": "Country name in English, e.g. Netherlands. Omit for all countries."}
_CATEGORY = {"type": "string", "description": "Product category, e.g. tops, bottoms, outerwear, knitwear, accessories."}
_tool("overview", t_overview, "Orders, items, revenue, items returned and size-button uses for 7 days, 30 days, 90 days, 6 months and 1 year.",
      {"metric": {"type": "string", "enum": ["orders", "revenue", "items", "returns", "size_button"], "description": "Which one to chart."}})
_tool("sizes", t_sizes, "Sizes the size button gave shoppers vs sizes bought, for a country and/or category.",
      {"country": _COUNTRY, "category": _CATEGORY, "days": _DAYS})
_tool("countries", t_countries, "Per-country orders, items, revenue, returns, size-button uses and the most common size given and bought.",
      {"metric": {"type": "string", "enum": ["orders", "items", "revenue_eur", "items_returned", "size_button_uses"]}, "days": _DAYS,
       "limit": {"type": "integer"}})
_tool("sold_out", t_sold_out, "How often the shopper's size was sold out when they looked, by size, and the demand at risk in EUR.",
      {"country": _COUNTRY, "days": _DAYS})
_tool("products", t_products, "Best or worst products by revenue, units or returns, optionally within a category or matching a title search.",
      {"sort_by": {"type": "string", "enum": ["revenue", "units", "returns"]}, "category": _CATEGORY,
       "search": {"type": "string", "description": "Text in the product title, e.g. longsleeve."}, "days": _DAYS, "limit": {"type": "integer"}})
_tool("categories", t_categories, "Items, revenue and returns per product category.", {"days": _DAYS})
_tool("trend", t_trend, "Week-by-week orders, items, revenue, returns and size-button uses.",
      {"metric": {"type": "string", "enum": ["orders", "items", "revenue_eur", "items_returned", "size_button_uses"]}, "days": _DAYS})
_tool("timing", t_timing, "When shoppers check sizes or order: by hour of day and day of week (Amsterdam time).",
      {"what": {"type": "string", "enum": ["purchases", "size_checks"]}, "days": _DAYS})
_tool("fit", t_fit, "Fit shoppers ask for in the size quiz (loose / regular / slim) vs the fit of what they buy (product fit tags).", {"days": _DAYS})
_tool("recommendation", t_recommendation, "Of purchases traced to a size check, how many were in the recommended size, and return rates.", {"days": _DAYS})
_tool("production", t_production, "Split a production run of N pieces across letter sizes: what sold in the category plus sales lost to sold-out sizes (falls back to the size button when sales are few). Pass the category when the question names a garment type. An estimate.",
      {"pieces": {"type": "integer"}, "country": _COUNTRY, "category": _CATEGORY}, ["pieces"])
_tool("data_gaps", t_data_gaps, "What the data cannot answer yet (return reasons, fit tags, journeys across visits) and why.", {})


def tool_defs() -> list[dict]:
    return [{"name": n, "description": d, "input_schema": s, "strict": True} for n, (_, s, d) in TOOLS.items()]


def run_tool(f: Facts, name: str, args: dict) -> tuple[dict, Optional[dict], Optional[str]]:
    if name not in TOOLS:
        raise ToolError(f"Unknown tool {name}")
    fn, schema, _ = TOOLS[name]
    allowed = set(schema["properties"])
    clean = {k: v for k, v in (args or {}).items() if k in allowed and v not in (None, "")}
    return fn(f, **clean)


# ------------------------------------------------------------------------------- Claude

SYSTEM = """You are TryOn, the analyst inside a fashion brand's dashboard. The person asking runs the brand: a creative founder, not a data analyst.

How to answer:
- Every number must come from a tool result in this conversation. Never estimate, round up or invent a number a tool did not return. Call tools first, then answer.
- Answer in at most two short sentences, under 45 words. No headings, no lists, no paragraphs of explanation. Put the single most important number in **bold**. The dashboard draws the chart from the tool you called, so do not describe the chart.
- Use plain words: "items", "orders", "size button", "sold out". Say the period when it matters ("since 9 Oct").
- When you predict or suggest (a production split, demand at risk), say it is an estimate and what it is based on, in a few words.
- When something is a correlation, do not present it as a cause. When the data cannot answer, say what is missing in one sentence, and only claim something is missing if data_gaps or a tool note says so.
- Answer in the language the question is written in.
- Only talk about this brand's data. Decline anything unrelated in one sentence."""


def _client():
    import anthropic
    return anthropic.Anthropic()


def answer(shop: str, history: list[dict], question: str, facts: Optional[Facts] = None) -> dict:
    """history: prior turns as [{"role": "user"|"assistant", "text": str}]. Returns text, charts, focus, tools."""
    import anthropic

    f = facts or load_facts(shop)
    messages: list[Any] = [{"role": h["role"], "content": h["text"]} for h in history[-12:]
                           if h.get("role") in ("user", "assistant") and h.get("text")]
    messages.append({"role": "user", "content": question})
    charts: list[dict] = []
    focus: Optional[str] = None
    used: list[dict] = []
    client = _client()
    system = [{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}]
    for _ in range(MAX_TOOL_ROUNDS):
        resp = client.beta.messages.create(
            model=MODEL, max_tokens=16000, system=system, tools=tool_defs(), messages=messages,
            thinking={"type": "adaptive"}, output_config={"effort": EFFORT},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        )
        if resp.stop_reason == "refusal":
            return {"text": "I can't answer that one.", "charts": [], "focus": None, "tools": used}
        messages.append({"role": "assistant", "content": resp.content})
        calls = [b for b in resp.content if b.type == "tool_use"]
        if resp.stop_reason != "tool_use" or not calls:
            text = "".join(b.text for b in resp.content if b.type == "text").strip()
            return {"text": text, "charts": charts[-2:], "focus": focus, "tools": used}
        results = []
        for b in calls:
            try:
                data, chart, fc = run_tool(f, b.name, b.input if isinstance(b.input, dict) else {})
                if chart:
                    charts.append(chart)
                focus = fc or focus
                used.append({"tool": b.name, "input": b.input})
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": json.dumps(data, default=str)})
            except ToolError as exc:
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": str(exc), "is_error": True})
            except Exception as exc:
                logger.exception("chat tool %s failed", b.name)
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": f"Tool failed: {type(exc).__name__}", "is_error": True})
        messages.append({"role": "user", "content": results})
    return {"text": "That needed more steps than I allow. Try asking a narrower question.", "charts": charts[-2:], "focus": focus, "tools": used}


def preview_shop() -> Optional[str]:
    """Local preview only: the shop the dev preview may read without a login. Never set on Railway."""
    return (os.environ.get("INTELLIGENCE_PREVIEW_SHOP") or "").strip() or None
