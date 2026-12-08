"""
Data access: one Dataset shape, two backends.

    SupabaseSource   paged reads through the service client (read-only). Uses the 013 tables
                     (order_lines, session_body_inputs, product_attributes, interaction_points)
                     when they exist; until migration 013 is applied it falls back to what can
                     be derived from analytics_events + tryon_sessions and says so in
                     Dataset.notes.
    SyntheticSource  synthetic.py's generated world, with its planted ground truth.

Everything downstream works on the plain records below, so every test runs offline.

Records (plain dicts):
    product     product_id, title, category, colour_family, pattern, price, sizes[list],
                stock_by_size{size: units}
    session     session_id, product_id, created_at(datetime), device_class, os, browser, source,
                country, visitor_id, user_id, size_recommended, size_selected,
                sold_out_size, added_to_cart, cart_ok, cart_fail, purchased
    body        (by session_id) gender, height_cm, weight_kg, age_band, shape{chest,belly,hips},
                fit_preference, source
    order line  the order_lines columns; ordered_at / returned_at as datetimes
"""
from __future__ import annotations

import logging
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

# ------------------------------------------------------------------------------- sizes

SIZE_ORDER = ["XXXS", "XXS", "XS", "S", "M", "L", "XL", "XXL", "3XL", "4XL", "5XL"]
_SIZE_ALIASES = {"2XL": "XXL", "XXXL": "3XL", "2XS": "XXS", "XXXXL": "4XL", "ONE SIZE": "OS", "ONESIZE": "OS"}
_SIZE_TOKEN = re.compile(r"(?:^|[\s/\-_|(])((?:X{0,3}S|M|X{0,4}L|[2-5]XL|[2-3]XS)|\d{2})(?:$|[\s/\-_|)])", re.I)

# Bands that are, or may include, minors. Nothing about a minor is ever used: the collection
# layer stores no body data for them, and the engine drops any that slips through (legacy
# "15-24" included) from every signal, model and segment.
MINOR_BANDS = {"<18", "15-24", "under_18", "13-17"}
AGE_BANDS = ["<18", "18-24", "25-34", "35-44", "45-54", "55-64", "65+"]
RETURN_SIZE_SMALL = "SIZE_TOO_SMALL"
RETURN_SIZE_LARGE = "SIZE_TOO_LARGE"
SIZE_REASONS = (RETURN_SIZE_SMALL, RETURN_SIZE_LARGE)


def norm_size(value: Any) -> Optional[str]:
    """Canonical uppercase size (2XL -> XXL), the form order_lines stores; compare on this."""
    if value is None:
        return None
    s = str(value).strip().upper()
    if not s:
        return None
    return _SIZE_ALIASES.get(s, s)


def size_sort_key(size: str):
    s = norm_size(size) or ""
    if s in SIZE_ORDER:
        return (0, SIZE_ORDER.index(s), "")
    try:
        return (1, float(s), "")
    except ValueError:
        return (2, 0, s)


def ordered_sizes(sizes) -> list[str]:
    return sorted({norm_size(s) for s in sizes if norm_size(s)}, key=size_sort_key)


def size_from_text(text: Optional[str]) -> Optional[str]:
    """Last size-like token in a variant title / SKU ('Black / M' -> 'M'). None when unsure."""
    if not text:
        return None
    hits = _SIZE_TOKEN.findall(" " + text + " ")
    return norm_size(hits[-1]) if hits else None


def is_web(line: dict) -> bool:
    sn = line.get("source_name")
    return sn is None or str(sn).lower() == "web"


def eur(line: dict) -> float:
    """Money in EUR: unit_price_eur (converted at order time). Without it, unit_price is used
    only when the line says its currency IS EUR (an identity, not a conversion). Anything else,
    including a missing currency, is unpriced (0): SEK is never read as EUR (review #19)."""
    v = line.get("unit_price_eur")
    if v is not None:
        return float(v)
    cur = str(line.get("currency") or "").upper()
    return float(line.get("unit_price") or 0) if cur == "EUR" else 0.0


def age_index(band: Optional[str]) -> Optional[int]:
    return AGE_BANDS.index(band) if band in AGE_BANDS else None


def parse_ts(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def device_from_ua(ua: Optional[str]) -> Optional[str]:
    if not ua:
        return None
    u = ua.lower()
    if "ipad" in u or "tablet" in u or ("android" in u and "mobile" not in u):
        return "tablet"
    if "mobi" in u or "iphone" in u or "android" in u:
        return "mobile"
    return "desktop"


# ------------------------------------------------------------------------------- dataset

@dataclass
class Dataset:
    shop: str
    window_start: datetime
    window_end: datetime
    products: dict[str, dict] = field(default_factory=dict)
    sessions: list[dict] = field(default_factory=list)
    body_inputs: dict[str, dict] = field(default_factory=dict)
    order_lines: list[dict] = field(default_factory=list)
    interactions: list[dict] = field(default_factory=list)
    action_history: list[dict] = field(default_factory=list)   # brand_actions + outcomes
    source: str = "unknown"
    notes: list[str] = field(default_factory=list)
    truth: Optional[dict] = None   # synthetic only: the planted answers

    @property
    def days(self) -> float:
        return max(1.0, (self.window_end - self.window_start).total_seconds() / 86400.0)

    def per_30d(self, count: float, days: Optional[float] = None) -> float:
        return count * 30.0 / (days or self.days)

    @property
    def web_lines(self) -> list[dict]:
        """Lines that count toward rates (contract 0.6): online-store orders only. POS and draft
        orders are stored but excluded. Lines with no source_name (event-derived fallback,
        synthetic legacy) are treated as web and the run says so in notes."""
        cache = self.__dict__.get("_web_cache")
        if cache is None or cache[0] != len(self.order_lines):
            cache = (len(self.order_lines), [l for l in self.order_lines if is_web(l)])
            self.__dict__["_web_cache"] = cache
        return cache[1]

    def mature_lines(self, maturity_days: int) -> list[dict]:
        """Web lines old enough that a return would have arrived (right-censoring)."""
        cutoff = self.window_end - timedelta(days=maturity_days)
        return [l for l in self.web_lines if l["ordered_at"] <= cutoff]

    def product_sizes(self, product_id: str) -> list[str]:
        p = self.products.get(product_id) or {}
        sizes = p.get("sizes") or []
        if sizes:
            return ordered_sizes(sizes)
        seen = {l.get("size_bought") for l in self.order_lines if l.get("product_id") == product_id}
        seen |= {s.get("size_recommended") for s in self.sessions if s.get("product_id") == product_id}
        return ordered_sizes(x for x in seen if x)

    def price(self, product_id: str) -> float:
        """Average EUR price actually paid on web lines; the catalogue price when unsold."""
        cache = self.__dict__.get("_price_cache")
        if cache is None or cache[0] != len(self.order_lines):
            tot: dict = {}
            for l in self.order_lines:
                v = eur(l)
                if is_web(l) and v > 0:
                    t = tot.setdefault(l.get("product_id"), [0.0, 0])
                    t[0] += v; t[1] += 1
            cache = (len(self.order_lines), {k: a / n for k, (a, n) in tot.items()})
            self.__dict__["_price_cache"] = cache
        if product_id in cache[1]:
            return cache[1][product_id]
        p = self.products.get(product_id) or {}
        if p.get("price") and str(p.get("currency") or "").upper() == "EUR":
            return float(p["price"])
        return 0.0          # not priced yet: never a shop-currency price taken as EUR

    def title(self, product_id: str) -> str:
        p = self.products.get(product_id) or {}
        return p.get("title") or str(product_id)

    def drop_minors(self) -> int:
        """Remove every trace of a shopper whose age band is (or may be) under 18: their body
        inputs, their sessions, the order lines and interactions joined to those sessions.
        Returns how many sessions were dropped. Idempotent."""
        minors = {sid for sid, b in self.body_inputs.items() if (b.get("age_band") or "") in MINOR_BANDS}
        if not minors:
            return 0
        self.body_inputs = {k: v for k, v in self.body_inputs.items() if k not in minors}
        self.sessions = [s for s in self.sessions if s.get("session_id") not in minors]
        self.order_lines = [l for l in self.order_lines if l.get("session_id") not in minors]
        self.interactions = [i for i in self.interactions if i.get("session_id") not in minors]
        for k in ("_web_cache", "_price_cache"):
            self.__dict__.pop(k, None)
        self.notes.append(f"{len(minors)} session(s) with an under-18 age band dropped from everything.")
        return len(minors)

    def counts(self) -> dict[str, int]:
        return {
            "products": len(self.products), "sessions": len(self.sessions),
            "sessions_with_body": sum(1 for s in self.sessions if s["session_id"] in self.body_inputs),
            "sessions_with_recommendation": sum(1 for s in self.sessions if s.get("size_recommended")),
            "order_lines": len(self.order_lines),
            "order_lines_with_size": sum(1 for l in self.order_lines if l.get("size_bought")),
            "order_lines_attributed": sum(1 for l in self.order_lines if l.get("session_id")),
            "returned_lines": sum(1 for l in self.order_lines if (l.get("returned_qty") or 0) > 0),
            "returns_with_reason": sum(1 for l in self.order_lines
                                       if (l.get("returned_qty") or 0) > 0 and l.get("return_reason")),
            "interactions": len(self.interactions),
        }


class DataSource:
    name = "base"

    def load(self, shop: str, start: datetime, end: datetime) -> Dataset:  # pragma: no cover
        raise NotImplementedError


# ------------------------------------------------------------------------------- synthetic

class SyntheticSource(DataSource):
    name = "synthetic"

    def __init__(self, scenario: str = "all", seed: int = 0, **overrides: Any):
        self.scenario = scenario
        self.seed = seed
        self.overrides = overrides

    def load(self, shop: str = "synthetic.myshopify.com", start=None, end=None) -> Dataset:
        from app.services.intelligence.synthetic import generate
        ds = generate(self.scenario, seed=self.seed, shop=shop, **self.overrides)
        ds.drop_minors()
        return ds


# ------------------------------------------------------------------------------- supabase

PAGE = 1000
MAX_ROWS = 400_000


def _missing_table(exc: Exception) -> bool:
    s = str(exc)
    return "PGRST205" in s or "42P01" in s or "does not exist" in s or "Could not find the table" in s


class SupabaseSource(DataSource):
    """Read-only. Never writes."""
    name = "supabase"

    def __init__(self, client=None):
        self._client = client

    @property
    def client(self):
        if self._client is None:
            from app.services.supabase import supabase_service
            self._client = supabase_service.client
        return self._client

    def _paged(self, table: str, columns: str, apply: Callable[[Any], Any], order: tuple[str, ...]) -> list[dict]:
        rows: list[dict] = []
        offset = 0
        while True:
            q = apply(self.client.table(table).select(columns))
            for col in order:
                q = q.order(col)
            batch = q.range(offset, offset + PAGE - 1).execute().data or []
            if not batch:
                return rows
            rows.extend(batch)
            offset += len(batch)
            if len(rows) >= MAX_ROWS:
                logger.warning("intelligence: %s read capped at %d rows", table, MAX_ROWS)
                return rows

    def _try(self, table: str, columns: str, apply, order) -> Optional[list[dict]]:
        try:
            return self._paged(table, columns, apply, order)
        except Exception as exc:
            if _missing_table(exc):
                return None
            raise

    def load(self, shop: str, start: datetime, end: datetime) -> Dataset:
        ds = Dataset(shop=shop, window_start=start, window_end=end, source="supabase")
        s_iso, e_iso = start.isoformat(), end.isoformat()
        win = lambda q: q.eq("shop_domain", shop).gte("created_at", s_iso).lte("created_at", e_iso)

        events = self._paged(
            "analytics_events",
            "id,event_type,session_id,user_id,product_id,variant_id,user_agent,event_data,created_at,country,city",
            win, ("created_at", "id"))
        tryon = self._paged("tryon_sessions", "*", win, ("created_at", "id"))

        lines = self._try("order_lines", "*",
                          lambda q: q.eq("shop_domain", shop).gte("ordered_at", s_iso).lte("ordered_at", e_iso),
                          ("ordered_at", "id"))
        body = self._try("session_body_inputs", "*", win, ("created_at", "session_id"))
        attrs = self._try("product_attributes", "*", lambda q: q.eq("shop_domain", shop), ("product_id",))
        inter = self._try("interaction_points", "shop_domain,session_id,product_id,surface,kind,element,value,created_at",
                          win, ("created_at", "id"))
        history = self._load_history(shop)

        if lines is None:
            ds.source = "supabase_fallback"
            ds.notes.append("order_lines missing (migration 013 not applied): order lines derived from "
                            "purchase/return events; no size bought, no line-level return reason, "
                            "events and orders do not share a product key (handle vs numeric id).")
            lines = derive_lines_from_events(events)
        else:
            lines = [_clean_line(l) for l in lines]
        if body is None:
            ds.notes.append("session_body_inputs missing: no body data (quiz answers live in shoppers' localStorage).")
            body = []
        if attrs is None:
            ds.notes.append("product_attributes missing: no category / colour / pattern / stock; "
                            "colour derived from product titles where possible.")
            attrs = []
        if inter is None:
            inter = []

        ds.order_lines = lines
        ds.body_inputs = {str(b["session_id"]): _clean_body(b) for b in body}
        ds.sessions = derive_sessions(events, tryon)
        ds.products = build_products(attrs, lines, ds.sessions)
        ds.interactions = inter
        ds.action_history = history
        ds.drop_minors()
        return ds

    def _load_history(self, shop: str) -> list[dict]:
        """The store's loader: one definition of what the engine needs from brand_actions."""
        from app.services.intelligence.store import load_action_history
        try:
            return load_action_history(self.client, shop)
        except Exception as exc:
            if _missing_table(exc):
                return []
            raise


# ------------------------------------------------------------------------------- derivation

def _clean_line(l: dict) -> dict:
    l = dict(l)
    l["ordered_at"] = parse_ts(l.get("ordered_at"))
    l["returned_at"] = parse_ts(l.get("returned_at"))
    l["size_bought"] = norm_size(l.get("size_bought"))
    l["size_recommended"] = norm_size(l.get("size_recommended"))
    l["product_id"] = str(l.get("product_id") or "")
    l["quantity"] = int(l.get("quantity") or 1)
    l["returned_qty"] = int(l.get("returned_qty") or 0)
    l["unit_price"] = float(l.get("unit_price") or 0)
    l["unit_price_eur"] = float(l["unit_price_eur"]) if l.get("unit_price_eur") is not None else None
    rr = l.get("return_reason")
    l["return_reason"] = str(rr).upper() if rr else None
    return l


def _clean_body(b: dict) -> dict:
    b = dict(b)
    for k in ("height_cm", "weight_kg"):
        b[k] = float(b[k]) if b.get(k) is not None else None
    return b


_NON_PRODUCT = re.compile(r"shipping|verzend|gift ?card|cadeau|tip\b|insurance|retour", re.I)


def derive_lines_from_events(events: list[dict]) -> list[dict]:
    """order lines from purchase events' line_items; returns marked from 'return' events.
    Cancellations ("Order canceled" refunds) are not returns and are dropped as orders."""
    lines: list[dict] = []
    by_order: dict[str, list[dict]] = defaultdict(list)
    for e in events:
        if e.get("event_type") != "purchase":
            continue
        ed = e.get("event_data") or {}
        oid = str(ed.get("order_id") or "")
        if not oid or oid in by_order:
            continue
        tried = {str(i.get("product_id")) for i in (ed.get("items") or []) if isinstance(i, dict)}
        for idx, li in enumerate(ed.get("line_items") or []):
            title = li.get("title") or ""
            if _NON_PRODUCT.search(title):
                continue
            pid = str(li.get("product_id") or "")
            row = {
                "shop_domain": e.get("shop_domain"), "order_id": oid, "line_id": f"{oid}:{idx}",
                "ordered_at": parse_ts(e.get("created_at")), "product_id": pid,
                "variant_id": str(li.get("variant_id") or ""), "sku": li.get("sku"), "title": title,
                "size_bought": size_from_text(li.get("variant_title")) if li.get("variant_title") else None,
                "colour": None, "quantity": int(li.get("quantity") or 1),
                "unit_price": float(li.get("price") or 0), "currency": ed.get("currency"),
                "attribution": "line_property" if (e.get("session_id") and pid in tried) else "none",
                "attribution_confidence": 1.0 if (e.get("session_id") and pid in tried) else None,
                "session_id": e.get("session_id") if pid in tried else None,
                "visitor_id": ed.get("tryon_visitor_id"), "user_id": e.get("user_id"),
                "size_recommended": None, "is_bracketed": bool(ed.get("is_bracketed")),
                "country": e.get("country"), "device_class": device_from_ua(e.get("user_agent")),
                "returned_qty": 0, "return_reason": None, "returned_at": None,
            }
            by_order[oid].append(row)
            lines.append(row)
    cancelled: set[str] = set()
    for e in events:
        if e.get("event_type") != "return":
            continue
        ed = e.get("event_data") or {}
        oid = str(ed.get("order_id") or "")
        note = str(ed.get("reason") or "")
        if "cancel" in note.lower():
            cancelled.add(oid)
            continue
        for item in ed.get("items") or []:
            qty = int(item.get("quantity") or 0)
            vid, pid = str(item.get("variant_id") or ""), str(item.get("product_id") or "")
            for l in by_order.get(oid, []):
                if qty <= 0:
                    break
                if (vid and l["variant_id"] == vid) or (not vid and l["product_id"] == pid):
                    take = min(qty, l["quantity"] - l["returned_qty"])
                    if take > 0:
                        l["returned_qty"] += take
                        l["returned_at"] = parse_ts(e.get("created_at"))
                        l["return_reason_note"] = note or None
                        qty -= take
    return [l for l in lines if l["order_id"] not in cancelled and l["ordered_at"] is not None]


_SIZE_EVENTS = ("size_recommended", "size_finder_estimate_shown", "size_finder_completed")


def derive_sessions(events: list[dict], tryon_rows: list[dict]) -> list[dict]:
    """One record per widget session, from its events (+ tryon_sessions context columns)."""
    by_sid: dict[str, list[dict]] = defaultdict(list)
    for e in events:
        if e.get("session_id"):
            by_sid[str(e["session_id"])].append(e)
    ctx = {str(r["id"]): r for r in tryon_rows if r.get("id")}
    out = []
    for sid, evs in by_sid.items():
        evs.sort(key=lambda e: e.get("created_at") or "")
        types = [e["event_type"] for e in evs]
        if not any(t in types for t in ("widget_opened", "tryon_started", "size_finder_opened",
                                         "size_recommended", "size_finder_quiz_started")):
            continue
        t = ctx.get(sid, {})
        # Only consented sessions are joined to orders (compliance, 2026-12-05). The collection
        # layer enforces it at write time; a session explicitly marked not consented is skipped
        # here too, and nothing is ever matched to orders by time or IP.
        if t.get("consent_analytics") is False:
            continue
        rec = sel = sold_out = None
        source = t.get("source")
        ua = None
        country = None
        for e in evs:
            ed = e.get("event_data") or {}
            et = e["event_type"]
            if et in _SIZE_EVENTS and ed.get("size"):
                rec = norm_size(ed["size"])
                if ed.get("sold_out") is True:
                    sold_out = rec
            if et in ("size_selected", "add_to_cart", "size_finder_alt_size_picked") and ed.get("size"):
                sel = norm_size(ed["size"])
            if et == "size_viewed" and (ed.get("sold_out") is True or ed.get("available") is False):
                sold_out = norm_size(ed.get("size")) or sold_out
            if not source and ed.get("source"):
                source = "tryon" if ed["source"] == "tryon_onboarding" else ed["source"]
            ua = ua or e.get("user_agent")
            country = country or e.get("country")
        if not source:
            source = "tryon" if "tryon_started" in types else "size_finder"
        product = t.get("shopify_product_id") or next((e.get("product_id") for e in evs if e.get("product_id")), None)
        out.append({
            "session_id": sid,
            "product_id": str(product) if product else None,
            "product_handle": t.get("product_handle") or next((e.get("product_id") for e in evs if e.get("product_id")), None),
            "created_at": parse_ts(evs[0].get("created_at")),
            "device_class": t.get("device_class") or device_from_ua(ua),
            "os": t.get("os"), "browser": t.get("browser"),
            "source": source, "country": country,
            "visitor_id": t.get("visitor_id"), "user_id": t.get("user_id") or next((e.get("user_id") for e in evs if e.get("user_id")), None),
            "size_recommended": rec or norm_size(t.get("size_recommended")),
            "size_selected": sel or norm_size(t.get("size_selected")),
            "sold_out_size": sold_out,
            # Cart outcome: the store beacon is the single source (contract 0.4), stored as
            # analytics_events store_cart_ok / store_cart_fail carrying the session id.
            "added_to_cart": "add_to_cart" in types or "store_cart_ok" in types or "store_cart_fail" in types,
            "cart_ok": True if "store_cart_ok" in types else (False if "store_cart_fail" in types else None),
            "cart_fail": "store_cart_fail" in types and "store_cart_ok" not in types,
            "purchased": "purchase" in types or t.get("action") == "purchased",
        })
    return out


_COLOURS = ["black", "white", "grey", "gray", "blue", "navy", "red", "green", "yellow", "pink", "purple",
            "brown", "beige", "orange", "cream", "khaki"]
_COLOUR_FAMILY = {"gray": "grey", "navy": "blue", "cream": "beige", "khaki": "beige", "orange": "red"}


def colour_from_title(title: str) -> Optional[str]:
    t = (title or "").lower()
    hits = [c for c in _COLOURS if re.search(rf"\b{c}\b", t)]
    if not hits:
        return None
    fams = {_COLOUR_FAMILY.get(c, c) for c in hits}
    return fams.pop() if len(fams) == 1 else "multi"


def build_products(attrs: list[dict], lines: list[dict], sessions: list[dict]) -> dict[str, dict]:
    products: dict[str, dict] = {}
    for a in attrs:
        pid = str(a["product_id"])
        products[pid] = {
            "product_id": pid, "handle": a.get("handle"), "title": a.get("title"),
            "category": a.get("category"), "colour_family": a.get("colour_family"),
            "pattern": a.get("pattern"), "price": float(a["price"]) if a.get("price") else None,
            "currency": a.get("currency"),
            "sizes": ordered_sizes(a.get("sizes") or []),
            "stock_by_size": {norm_size(k): v for k, v in (a.get("stock_by_size") or {}).items()},
        }
    for l in lines:
        pid = l.get("product_id")
        if pid and pid not in products:
            products[pid] = {"product_id": pid, "title": l.get("title"), "price": l.get("unit_price"),
                             "currency": l.get("currency"),
                             "colour_family": colour_from_title(l.get("title") or ""),
                             "category": None, "pattern": None, "sizes": [], "stock_by_size": {}}
    for s in sessions:
        pid = s.get("product_id")
        if pid and pid not in products:
            products[pid] = {"product_id": pid, "title": s.get("product_handle") or pid, "price": None,
                             "colour_family": colour_from_title((s.get("product_handle") or "").replace("-", " ")),
                             "category": None, "pattern": None, "sizes": [], "stock_by_size": {}}
    return products
