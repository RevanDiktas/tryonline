"""
Parsing for the text/plain beacons (navigator.sendBeacon from the store page and the widget).
Pure: raw bytes in, a clean dict or None out. None means "drop it": the routes answer 204
either way, because a beacon's response is never read and a store page must never see our
errors. Short keys (sid, vid, shop) keep beacons small (contract amendment 5); the JSON-style
names (session_id, visitor_id, shop_domain) are accepted too.
"""
from __future__ import annotations

import json
import math
import re
from typing import Any, Optional

from app.services.collection.attribution import is_uuid, normalise_handle

VISITOR_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
SHOP_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{1,253}[a-z0-9]$")
ELEMENT_RE = re.compile(r"^[A-Za-z0-9_:.\-/]{1,64}$")
SIZE_RE = re.compile(r"^[\w ./+\-()]{1,24}$", re.U)
TOKEN_RE = re.compile(r"^[A-Za-z0-9_\-]{8,128}$")

STORE_BEACON_TYPES = {
    "visit": "store_visit",
    "used": "store_widget_used",
    # The single cart-outcome fact (contract amendment 4): the parent page's cart/add.js
    # answered. Named like the other store_* beacon events, not like the dropped track types.
    "cart_ok": "store_cart_ok",
    "cart_fail": "store_cart_fail",
}
STORE_BEACON_DEDUPED = {"store_visit", "store_widget_used"}
INTERACTION_KINDS = {"click", "tap", "hover", "scroll", "dwell", "rotate", "zoom", "open", "close", "size_chart_view"}
SURFACES = {"pdp", "size_finder", "viewer", "ar"}

MAX_STORE_BEACON = 2048
MAX_INTERACTIONS_BYTES = 32 * 1024
MAX_POINTS = 200
MAX_CONSENT_BYTES = 1024
MAX_PIXEL_BYTES = 4096


def _load(raw: bytes, limit: int) -> Optional[dict]:
    if not raw or len(raw) > limit:
        return None
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _first(data: dict, *keys: str) -> Any:
    for k in keys:
        if data.get(k) not in (None, ""):
            return data[k]
    return None


def clean_shop(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    s = value.strip().lower()
    return s if SHOP_RE.match(s) else None


def clean_visitor(value: Any) -> Optional[str]:
    """Strings only: a number that happens to look like an id is not one the storefront wrote."""
    return value if isinstance(value, str) and VISITOR_ID_RE.match(value) else None


def clean_sid(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    s = value.strip().lower()
    return s if is_uuid(s) else None


def clean_digits(value: Any, max_len: int = 20) -> Optional[str]:
    s = str(value or "").strip()
    return s if s.isdigit() and len(s) <= max_len else None


def clean_product_ref(value: Any) -> tuple[Optional[str], Optional[str]]:
    """(numeric product id, handle) from whatever the page sent as product_id."""
    s = str(value or "").strip()
    if not s:
        return None, None
    if s.isdigit() and len(s) <= 20:
        return s, None
    return None, normalise_handle(s)


def _bool(value: Any) -> Optional[bool]:
    return value if isinstance(value, bool) else None


def _num(value: Any, lo: float, hi: float) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    v = float(value)
    if not math.isfinite(v) or v < lo or v > hi:
        return None
    return v


# ---------------------------------------------------------------------------- store beacon

def parse_store_beacon(raw: bytes) -> Optional[dict]:
    data = _load(raw, MAX_STORE_BEACON)
    if data is None:
        return None
    event_type = STORE_BEACON_TYPES.get(str(data.get("t") or ""))
    shop = clean_shop(_first(data, "shop", "shop_domain"))
    vid = clean_visitor(_first(data, "vid", "visitor_id"))
    if not event_type or not shop or not vid:
        return None
    pid, handle = clean_product_ref(data.get("product_id"))
    size = str(data.get("size") or "").strip()
    return {
        "event_type": event_type,
        "shop": shop,
        "visitor_id": vid,
        "session_id": clean_sid(_first(data, "sid", "session_id")),
        "product_id": pid,
        "product_handle": handle,
        "variant_id": clean_digits(data.get("variant_id")),
        "size": size if SIZE_RE.match(size) else None,
    }


# ---------------------------------------------------------------------------- ID-free counts

# Before (or without) analytics consent the store page may only send aggregate counts that
# carry no identifier at all: no visitor id, no session id, nothing stored on the device
# (compliance study 2026-12-05: WP194 / AP "geen of geringe gevolgen" / CNIL). They give the
# conversion denominator for shoppers who refused. The route stores no IP and no raw UA.
COUNT_KINDS = {"pdp_view", "widget_shown", "widget_opened", "size_shown", "cart_ok", "cart_fail"}


def parse_count_beacon(raw: bytes) -> Optional[dict]:
    data = _load(raw, MAX_STORE_BEACON)
    if data is None or str(data.get("t") or "") != "n":
        return None
    shop = clean_shop(_first(data, "shop", "shop_domain"))
    kind = str(data.get("k") or "")
    if not shop or kind not in COUNT_KINDS:
        return None
    pid, handle = clean_product_ref(data.get("product_id"))
    # Identifiers are refused, not stripped: a count that carries one is a client bug.
    if any(data.get(k) for k in ("vid", "visitor_id", "sid", "session_id")):
        return None
    return {"event_type": f"store_count_{kind}", "shop": shop, "product_id": pid, "product_handle": handle}


# ---------------------------------------------------------------------------- interactions

def parse_interactions(raw: bytes) -> Optional[dict]:
    """{shop, session_id, visitor_id, product_id, surface, points: [...]}; bad points are
    dropped one by one, a bad envelope drops the batch."""
    data = _load(raw, MAX_INTERACTIONS_BYTES)
    if data is None:
        return None
    shop = clean_shop(_first(data, "shop", "shop_domain"))
    surface = str(data.get("surface") or "")
    points = data.get("points")
    if not shop or surface not in SURFACES or not isinstance(points, list) or not points:
        return None
    if len(points) > MAX_POINTS:
        return None
    pid, handle = clean_product_ref(data.get("product_id"))
    clean: list[dict] = []
    for p in points:
        if not isinstance(p, dict):
            continue
        kind = p.get("k")
        if kind not in INTERACTION_KINDS:
            continue
        el = p.get("el")
        if el is not None and not (isinstance(el, str) and ELEMENT_RE.match(el)):
            continue
        x = _num(p.get("x"), 0.0, 1.0) if p.get("x") is not None else None
        y = _num(p.get("y"), 0.0, 1.0) if p.get("y") is not None else None
        if (p.get("x") is not None and x is None) or (p.get("y") is not None and y is None):
            continue
        v = _num(p.get("v"), -1e7, 1e7) if p.get("v") is not None else None
        if p.get("v") is not None and v is None:
            continue
        t = _num(p.get("t"), 0, 86_400_000) if p.get("t") is not None else None
        clean.append({"kind": kind, "element": el, "x": x, "y": y, "value": v,
                      "t_ms": int(t) if t is not None else None})
    if not clean:
        return None
    return {
        "shop": shop,
        "session_id": clean_sid(_first(data, "sid", "session_id")),
        "visitor_id": clean_visitor(_first(data, "vid", "visitor_id")),
        "product_id": pid or handle,
        "surface": surface,
        "points": clean,
    }


# ---------------------------------------------------------------------------- consent

def parse_consent(raw: bytes) -> Optional[dict]:
    data = _load(raw, MAX_CONSENT_BYTES)
    if data is None:
        return None
    shop = clean_shop(_first(data, "shop", "shop_domain"))
    vid = clean_visitor(_first(data, "vid", "visitor_id"))
    analytics = _bool(data.get("analytics"))
    if not shop or not vid or analytics is None:
        return None
    region = str(data.get("region") or "").strip()[:16] or None
    if region and not re.match(r"^[A-Za-z0-9_\-]{1,16}$", region):
        region = None
    return {
        "shop_domain": shop,
        "visitor_id": vid,
        "analytics": analytics,
        "marketing": _bool(data.get("marketing")),
        "preferences": _bool(data.get("preferences")),
        "sale_of_data": _bool(data.get("sale_of_data")),
        "region": region,
    }


CONSENT_FIELDS = ("analytics", "marketing", "preferences", "sale_of_data", "region")


def consent_changed(new: dict, last: Optional[dict]) -> bool:
    if not last:
        return True
    return any(new.get(k) != last.get(k) for k in CONSENT_FIELDS)


# ---------------------------------------------------------------------------- checkout pixel

CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")


def clean_client_id(v: Any) -> Optional[str]:
    """Shopify's web pixel event.clientId, or None."""
    s = str(v or "").strip()
    return s if CLIENT_ID_RE.match(s) else None


def parse_client_link(raw: bytes) -> Optional[dict]:
    """{shop, vid, cid} from the pixel's page_viewed: our visitor id next to Shopify's."""
    data = _load(raw, MAX_PIXEL_BYTES)
    if data is None:
        return None
    shop = clean_shop(_first(data, "shop", "shop_domain"))
    vid = clean_visitor(_first(data, "vid", "visitor_id"))
    cid = clean_client_id(_first(data, "cid", "client_id"))
    if not shop or not vid or not cid:
        return None
    return {"shop_domain": shop, "visitor_id": vid, "client_id": cid}


def parse_checkout_pixel(raw: bytes) -> Optional[dict]:
    """{shop, vid?, cid?, sids?, checkout_token, order_id?} from the TryOn Web Pixel."""
    data = _load(raw, MAX_PIXEL_BYTES)
    if data is None:
        return None
    shop = clean_shop(_first(data, "shop", "shop_domain"))
    vid = clean_visitor(_first(data, "vid", "visitor_id"))
    token = str(data.get("checkout_token") or "").strip()
    # vid is optional (review round 3, N7): a pixel without the visitor id still carries the
    # session ids; the endpoint drops a report that has neither.
    if not shop or not TOKEN_RE.match(token):
        return None
    sids_raw = _first(data, "sids", "session_ids")
    if isinstance(sids_raw, str):
        sids_raw = sids_raw.split(",")
    sids: list[str] = []
    for s in (sids_raw if isinstance(sids_raw, list) else [])[:20]:
        sid = clean_sid(s)
        if sid and sid not in sids:
            sids.append(sid)
    order_id = clean_digits(str(data.get("order_id") or "").rsplit("/", 1)[-1])
    return {
        "shop_domain": shop,
        "visitor_id": vid,
        "client_id": clean_client_id(_first(data, "cid", "client_id")),
        "session_ids": sids[-10:],  # newest last, as the cart attribute
        "checkout_token": token,
        "order_id": order_id,
    }
