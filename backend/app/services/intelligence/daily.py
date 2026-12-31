"""
Daily totals for the brand dashboard (migration 018, plan 2026-12-31_DASHBOARD_2S_DAILY_RETURNS_CO2).

build_day   reads one Amsterdam day of raw rows for one store and stores dashboard.day_payload()
            in dashboard_daily. Safe to run again: it replaces the day.
refresh     what the sweeper runs every 5 minutes per store: today; yesterday until it is final;
            every day whose order lines changed (returns, refunds) since the last pass.
overview    what /api/intelligence/dashboard returns: reads the stored days and merges them.
            Reads a few hundred small rows, never raw events.

A day is final once it was built more than SETTLE after it ended (sessions that run past midnight
and late webhooks have arrived). Raw rows are read with keyset paging, never deep OFFSETs.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from app.services.intelligence import dashboard as D
from app.services.intelligence.chat import TZ, Facts, _read_catalogue
from app.services.intelligence.data import (MINOR_BANDS, Dataset, _clean_line, derive_sessions, parse_ts)

logger = logging.getLogger(__name__)

PAGE = 1000
PAD = timedelta(hours=12)        # events read around the day, so a session keeps its later events
SETTLE = timedelta(hours=12)     # a day built this long after it ended is final
META_SECONDS = 600               # product fit/category + catalogue cache
_meta: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()

EVENT_COLS = "id,event_type,session_id,user_id,product_id,variant_id,user_agent,event_data,created_at,country,city"


def _client():
    from app.services.supabase import supabase_service
    return supabase_service.client


def _keyset(client, table: str, cols: str, apply, ts_col: str = "created_at") -> list[dict]:
    """All rows of a filtered query, paged on (ts_col, id) instead of OFFSET."""
    rows: list[dict] = []
    last: Optional[tuple[str, Any]] = None
    while True:
        q = apply(client.table(table).select(cols))
        if last:
            q = q.or_(f"{ts_col}.gt.{last[0]},and({ts_col}.eq.{last[0]},id.gt.{last[1]})")
        batch = q.order(ts_col).order("id").limit(PAGE).execute().data or []
        rows += batch
        if len(batch) < PAGE:
            return rows
        last = (batch[-1][ts_col], batch[-1]["id"])


def load_day(client, shop: str, day: date) -> tuple[Facts, datetime, datetime]:
    """The raw rows one day's counters need, as Facts (the same shape the dashboard used to load)."""
    ds_, de_ = D.day_bounds(day)
    ps, pe = (ds_ - PAD).isoformat(), (de_ + PAD).isoformat()
    events = _keyset(client, "analytics_events", EVENT_COLS,
                     lambda q: q.eq("shop_domain", shop).gte("created_at", ps).lt("created_at", pe).not_.is_("session_id", "null"))
    tryon = _keyset(client, "tryon_sessions", "*",
                    lambda q: q.eq("shop_domain", shop).gte("created_at", ps).lt("created_at", pe))
    lines = _keyset(client, "order_lines", "*",
                    lambda q: q.eq("shop_domain", shop).gte("ordered_at", ds_.isoformat()).lt("ordered_at", de_.isoformat()),
                    ts_col="ordered_at")
    returned = _keyset(client, "order_lines", "*",
                       lambda q: q.eq("shop_domain", shop).gt("returned_qty", 0)
                       .gte("returned_at", ds_.isoformat()).lt("returned_at", de_.isoformat()),
                       ts_col="returned_at")
    fit_rows = _keyset(client, "analytics_events", "id,created_at,preferred_fit,country",
                       lambda q: q.eq("shop_domain", shop).eq("event_type", "size_finder_completed")
                       .gte("created_at", ds_.isoformat()).lt("created_at", de_.isoformat()))
    # Minors are dropped from everything, also when their size check was on an earlier day.
    minors = (client.table("session_body_inputs").select("session_id,age_band").eq("shop_domain", shop)
              .in_("age_band", sorted(MINOR_BANDS)).execute().data or [])

    ds = Dataset(shop=shop, window_start=ds_, window_end=de_, source="supabase_day")
    seen = {l["id"] for l in lines}
    ds.order_lines = [_clean_line(l) for l in lines + [r for r in returned if r["id"] not in seen]]
    sessions = derive_sessions(events, tryon)
    # A session that came back after more than PAD started on an earlier day and is counted there.
    here = [x["session_id"] for x in sessions if x.get("created_at") and ds_ <= x["created_at"] < de_]
    older: set[str] = set()
    for i in range(0, len(here), 100):
        rows = (client.table("analytics_events").select("session_id").eq("shop_domain", shop)
                .in_("session_id", here[i:i + 100]).lt("created_at", ps).limit(1000).execute().data or [])
        older |= {str(r["session_id"]) for r in rows}
    ds.sessions = [x for x in sessions if x["session_id"] not in older]
    ds.body_inputs = {str(m["session_id"]): {"age_band": m["age_band"]} for m in minors}
    ds.drop_minors()
    places: dict[str, tuple] = {}
    for e in sorted(events, key=lambda e: (e.get("created_at") or "", e.get("id") or 0)):
        sid = str(e["session_id"])
        c, city = places.get(sid, (None, None))
        places[sid] = (c or e.get("country"), city or e.get("city"))
    answers = [{"created_at": parse_ts(r["created_at"]), "fit": (r.get("preferred_fit") or "").lower(),
                "country": r.get("country")} for r in fit_rows if r.get("preferred_fit")]
    return Facts(shop=shop, ds=ds, fit_answers=answers, session_place=places), ds_, de_


def build_day(shop: str, day: date, client=None) -> dict:
    client = client or _client()
    f, s, e = load_day(client, shop, day)
    p = D.day_payload(f, s, e)
    client.table("dashboard_daily").upsert({
        "shop_domain": shop, "day": day.isoformat(), "payload": p, "version": D.PAYLOAD_VERSION,
        "orders": p["t"]["orders"], "items": p["t"]["items"], "revenue_eur": p["t"]["revenue_eur"],
        "first_order_at": p["first_order_at"], "built_at": datetime.now(timezone.utc).isoformat(),
    }, on_conflict="shop_domain,day").execute()
    return p


# ------------------------------------------------------------------------------- refresh

def shops(client=None) -> list[str]:
    client = client or _client()
    rows = client.table("brands").select("shopify_domain").not_.is_("shopify_domain", "null").execute().data or []
    return sorted({r["shopify_domain"] for r in rows if r.get("shopify_domain")})


def refresh(shop: str, now: Optional[datetime] = None, client=None) -> list[date]:
    """Rebuild today, yesterday until final, and days whose order lines changed. Returns the days built."""
    client = client or _client()
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(TZ).date()
    todo = {today}
    y = today - timedelta(days=1)
    row = (client.table("dashboard_daily").select("built_at").eq("shop_domain", shop).eq("day", y.isoformat())
           .limit(1).execute().data or [])
    if not row or parse_ts(row[0]["built_at"]) < D.day_bounds(y)[1] + SETTLE:
        todo.add(y)

    state = (client.table("dashboard_daily_state").select("lines_seen_until").eq("shop_domain", shop)
             .limit(1).execute().data or [])
    scan_to = now - timedelta(seconds=5)     # leave a moment for writes in flight
    if state:
        since = state[0]["lines_seen_until"]
        changed = _keyset(client, "order_lines", "id,ordered_at,returned_at,updated_at",
                          lambda q: q.eq("shop_domain", shop).gt("updated_at", since).lte("updated_at", scan_to.isoformat()),
                          ts_col="updated_at")
        # a refund changes the order's day (size-button comparison) and the day the return came in
        todo |= {parse_ts(r[k]).astimezone(TZ).date() for r in changed for k in ("ordered_at", "returned_at") if r.get(k)}
    built = []
    for d in sorted(todo):
        build_day(shop, d, client)
        built.append(d)
    client.table("dashboard_daily_state").upsert({"shop_domain": shop, "lines_seen_until": scan_to.isoformat(),
                                                  "updated_at": now.isoformat()}, on_conflict="shop_domain").execute()
    return built


def backfill(shop: str, first: date, last: date, client=None) -> int:
    """Build every day in [first, last]. Sets the change mark first, so returns during the run are caught."""
    client = client or _client()
    client.table("dashboard_daily_state").upsert({"shop_domain": shop,
                                                  "lines_seen_until": datetime.now(timezone.utc).isoformat()},
                                                 on_conflict="shop_domain").execute()
    n, d = 0, first
    while d <= last:
        build_day(shop, d, client)
        n += 1
        d += timedelta(days=1)
    return n


# ------------------------------------------------------------------------------- read

_has: dict[str, float] = {}


def warm(shop: str, client=None) -> None:
    """Keep this process's caches hot for a store (the sweeper calls it every 5 minutes), so a brand
    opening the dashboard never pays the product/catalogue reads."""
    client = client or _client()
    _store_meta(client, shop, force=True)
    _has[shop] = time.time()


def has_days(shop: str, client=None) -> bool:
    """True once the store has stored days (cached for 10 minutes when true; the sweeper renews it)."""
    if time.time() - _has.get(shop, 0) < META_SECONDS:
        return True
    client = client or _client()
    ok = bool(client.table("dashboard_daily").select("day").eq("shop_domain", shop).limit(1).execute().data)
    if ok:
        _has[shop] = time.time()
    return ok


def _store_meta(client, shop: str, force: bool = False) -> dict:
    with _lock:
        hit = _meta.get(shop)
        if hit and not force and time.time() - hit[0] < META_SECONDS:
            return hit[1]
    attrs, offset = [], 0
    while True:
        batch = (client.table("product_attributes").select("product_id,fit,category").eq("shop_domain", shop)
                 .order("product_id").range(offset, offset + PAGE - 1).execute().data or [])
        attrs += batch
        offset += len(batch)
        if len(batch) < PAGE:
            break
    try:
        catalogue = _read_catalogue(client, shop)
    except Exception as exc:
        logger.warning("dashboard: catalogue read failed: %s", exc)
        catalogue = None
    meta = {"fit": {str(a["product_id"]): (a.get("fit") or "").lower() for a in attrs if a.get("fit")},
            "category": {str(a["product_id"]): a.get("category") for a in attrs},
            "without_fit": sum(1 for a in attrs if not (a.get("fit") or "").strip()),
            "catalogue": catalogue}
    with _lock:
        _meta[shop] = (time.time(), meta)
    return meta


def _rows(client, shop: str, first: date, last: date, cols: str) -> list[dict]:
    out, offset = [], 0
    while True:
        batch = (client.table("dashboard_daily").select(cols).eq("shop_domain", shop)
                 .gte("day", first.isoformat()).lte("day", last.isoformat()).order("day")
                 .range(offset, offset + PAGE - 1).execute().data or [])
        out += batch
        offset += len(batch)
        if len(batch) < PAGE:
            return out


def overview(shop: str, start: datetime, end: datetime, now: Optional[datetime] = None, client=None) -> dict:
    """The dashboard JSON for [start, end) from stored days: same fields as dashboard.build()."""
    client = client or _client()
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(TZ).date()
    prev_start = D.previous_start(start, end)
    first_day = min(prev_start.astimezone(TZ).date(), today - timedelta(days=365))
    last_day = max((end - timedelta(microseconds=1)).astimezone(TZ).date(), today)
    light = _rows(client, shop, first_day, last_day, "day,orders,items,revenue_eur,first_order_at")
    rng = D.days_between(start, end)
    full_from, full_to = min(rng[0], today - timedelta(days=1)), max(rng[-1], today)
    full = {date.fromisoformat(r["day"]): r["payload"] for r in _rows(client, shop, full_from, full_to, "day,payload")}
    c0, c1 = D.cohort_window(start, end, now)
    m = timedelta(days=D.MATURITY_DAYS)
    tc_day, yc_day = today - m, today - m - timedelta(days=1)
    coh = {date.fromisoformat(r["day"]): {"products": r.get("products") or {}}
           for r in _rows(client, shop, min(c0, yc_day), max(c1, tc_day), "day,products:payload->products")}
    prev_days = set(D.days_between(prev_start, start))
    prev_t = {k: 0 for k in D.T_KEYS}
    for r in light:
        if date.fromisoformat(r["day"]) in prev_days:
            prev_t["orders"] += r["orders"]; prev_t["items"] += r["items"]; prev_t["revenue_eur"] += float(r["revenue_eur"])
    # items returned and size-button uses of the previous period need the payload's t
    if prev_days:
        for r in _rows(client, shop, min(prev_days), max(prev_days), "day,t:payload->t"):
            t = r.get("t") or {}
            prev_t["items_returned"] += t.get("items_returned", 0); prev_t["size_button_uses"] += t.get("size_button_uses", 0)
    year = [r for r in light if date.fromisoformat(r["day"]) > today - timedelta(days=366)]
    items = sum(r["items"] for r in year)
    avg_item = sum(float(r["revenue_eur"]) for r in year) / max(1, items)
    firsts = [parse_ts(r["first_order_at"]) for r in light if r.get("first_order_at")]
    meta = _store_meta(client, shop)
    return D.merge([(d, full[d]) for d in rng if d in full], start, end, prev_t=prev_t, avg_item=avg_item,
                   first_order=min(firsts) if firsts else None, product_fit=meta["fit"],
                   product_category=meta["category"], products_without_fit=meta["without_fit"],
                   catalogue=meta["catalogue"], loaded_at=now,
                   today=(today, full.get(today)), yesterday=(today - timedelta(days=1), full.get(today - timedelta(days=1))),
                   cohort=(c0, c1, [p for d, p in coh.items() if c0 <= d <= c1]),
                   today_cohort=(tc_day, coh.get(tc_day)), yesterday_cohort=(yc_day, coh.get(yc_day)))
