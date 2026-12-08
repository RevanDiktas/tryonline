#!/usr/bin/env python3
"""
Historical Shopify orders -> order_lines, so the return-risk and size-demand models have
labels from before the orders/paid webhook wrote them.

    cd backend && SSL_CERT_FILE=/etc/ssl/cert.pem .venv/bin/python scripts/backfill_order_lines.py \
        --shop la-fam-ams.myshopify.com --days 60          # DRY RUN (default): report only
        ... --write                                          # upsert into order_lines

Per order: the same exact ladder as the webhook (line property, cart attributes, visitor),
then, for lines with no exact link, an INFERRED match to a widget session that added the bought
size of this product (numeric id, handle or title) to the cart within 7 days (attribution 'inferred', with a confidence;
see attribution.infer_attribution). Inferred labels are never mixed with exact ones: a line
the webhook already wrote with an exact label is left alone. Refunds embedded in the order
fill the outcome columns. Orders older than 60 days need the read_all_orders scope.

Consent (review 2026-12-08): the same three-state rule as the webhook. Withdrawals and
refusals always win. A consent-unknown session links only with a consent_log yes, EXCEPT for
orders placed before --legacy-until: the old extension (la-fam-11) wrote the session id on
every cart line without asking, and Revan decided on 2026-12-08 that history before the
consent-aware extension is linked anyway. Pass the time the new extension went live:

        ... --legacy-until 2026-12-10T14:00:00+00:00 --write

Without --legacy-until no unmarked line property and no consent-unknown inference links.
"""
from __future__ import annotations

import argparse
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.collection import attribution as A  # noqa: E402
from app.services.collection.ua import parse_user_agent  # noqa: E402

PAID = {"paid", "partially_paid", "partially_refunded", "refunded"}
EXACT = {"line_property", "cart_session", "visitor"}


def load_sessions(sb, shop: str, since: datetime) -> list[dict]:
    """Every widget session of the shop since `since`, with the sizes it touched."""
    cols = "id,shop_domain,user_id,product_id,product_name,variant_id,size_recommended,size_selected,action,created_at"
    try:
        sb.table("tryon_sessions").select("visitor_id,product_handle,shopify_product_id,consent_analytics,is_minor").limit(1).execute()
        cols += ",visitor_id,product_handle,shopify_product_id,consent_analytics,is_minor"
    except Exception:
        pass  # 013 not applied: legacy columns only
    out: list[dict] = []
    start = 0
    while True:
        r = (sb.table("tryon_sessions").select(cols).eq("shop_domain", shop)
             .gte("created_at", since.isoformat()).order("created_at").range(start, start + 999).execute())
        out.extend(r.data or [])
        if len(r.data or []) < 1000:
            break
        start += 1000
    cart_sizes: dict[str, set] = defaultdict(set)
    start = 0
    while True:
        r = (sb.table("analytics_events").select("session_id,event_data").eq("shop_domain", shop)
             .eq("event_type", "add_to_cart").gte("created_at", since.isoformat())
             .order("created_at").range(start, start + 999).execute())
        for e in r.data or []:
            if e.get("session_id") and (e.get("event_data") or {}).get("size"):
                cart_sizes[str(e["session_id"])].add(str(e["event_data"]["size"]))
        if len(r.data or []) < 1000:
            break
        start += 1000
    for s in out:
        sizes = {x for x in (s.get("size_selected"), s.get("size_recommended")) if x} | cart_sizes.get(str(s["id"]), set())
        s["sizes"] = sorted(sizes)
        s["added_to_cart"] = s.get("action") in ("added_to_cart", "purchased") or bool(cart_sizes.get(str(s["id"])))
    return out


def attach_events(sb, sessions: list[dict]) -> None:
    ids = [s["id"] for s in sessions if not s.get("events")]
    for i in range(0, len(ids), 100):
        r = (sb.table("analytics_events").select("session_id,event_type,event_data,created_at")
             .in_("session_id", ids[i:i + 100])
             .in_("event_type", list(A.SCORE_EVENTS)).execute())
        by = defaultdict(list)
        for e in r.data or []:
            by[str(e["session_id"])].append(e)
        for s in sessions:
            if str(s["id"]) in by:
                s["events"] = by[str(s["id"])]


def product_lookup(sb, shop: str) -> dict:
    try:
        r = sb.table("product_attributes").select("product_id,handle,sizes").eq("shop_domain", shop).execute()
        return {str(p["product_id"]): p for p in r.data or []}
    except Exception:
        return {}


def existing_exact(sb, shop: str, order_ids: list[str]) -> set:
    keys: set = set()
    try:
        for i in range(0, len(order_ids), 100):
            r = (sb.table("order_lines").select("order_id,line_id,attribution").eq("shop_domain", shop)
                 .in_("order_id", order_ids[i:i + 100]).execute())
            keys |= {(x["order_id"], x["line_id"]) for x in r.data or [] if x.get("attribution") in EXACT}
    except Exception as e:
        print(f"(order_lines not readable, treating as empty: {str(e)[:80]})")
    return keys


def load_consent_rows(sb, shop: str) -> list[dict]:
    """Every consent_log row of the shop. Raises on failure: running without them would read
    as "nobody withdrew" (R4-4). Before 013 there is no table and nobody has answered."""
    out: list[dict] = []
    start = 0
    while True:
        try:
            r = (sb.table("consent_log").select("visitor_id,analytics,created_at").eq("shop_domain", shop)
                 .order("created_at").range(start, start + 999).execute())
        except Exception as e:
            if "consent_log" in str(e) and ("does not exist" in str(e) or "42P01" in str(e) or "PGRST205" in str(e)):
                return []
            raise
        out.extend(r.data or [])
        if len(r.data or []) < 1000:
            return out
        start += 1000


def consent_sets(rows: list[dict], at: datetime) -> tuple[set, set]:
    """(consented, withdrawn) visitor ids by their latest consent_log row at or before `at`."""
    latest: dict[str, tuple[datetime, dict]] = {}
    for row in rows or []:
        ts = A.parse_ts(row.get("created_at"))
        vid = row.get("visitor_id")
        if not vid or ts is None or ts > at:
            continue
        if vid not in latest or ts >= latest[vid][0]:
            latest[vid] = (ts, row)
    yes = {v for v, (_, r) in latest.items() if r.get("analytics") is True}
    no = {v for v, (_, r) in latest.items() if r.get("analytics") is False}
    return yes, no


def backfill_order(order: dict, shop: str, sessions_by_id: dict, all_sessions: list[dict],
                   products: dict, now: datetime, pepper, claimed: set, *,
                   legacy_until: datetime | None = None, consent_rows: list[dict] | None = None) -> list[dict]:
    """Exact ladder, then inference for lines left at 'none', then refund outcomes. Pure
    apart from `claimed` (sessions already explaining a line), which it extends."""
    ordered_at = A.parse_ts(order.get("created_at")) or A.parse_ts(order.get("processed_at")) or now
    legacy = bool(legacy_until and ordered_at < legacy_until)
    consented, withdrawn = consent_sets(consent_rows or [], ordered_at)
    vid = A.cart_visitor_id(order)
    visitor_sessions = [s for s in all_sessions if vid and s.get("visitor_id") == vid]
    rows = A.build_order_lines(
        order, sessions_by_id, visitor_sessions, now, shop_domain=shop, products_by_id=products,
        pepper=pepper, device_class=parse_user_agent((order.get("client_details") or {}).get("user_agent"))["device_class"],
        withdrawn_visitors=withdrawn, consented_visitors=consented, legacy_line_property=legacy,
    )
    claimed |= {r["session_id"] for r in rows if r["attribution"] in ("line_property", "cart_session") and r["session_id"]}
    if A.is_web_order(order) and not (vid and vid in withdrawn):
        for r in rows:
            if r["attribution"] == "none":
                inferred = A.infer_attribution(r, all_sessions, products, claimed,
                                               consented_visitors=consented, withdrawn_visitors=withdrawn,
                                               allow_unknown_consent=legacy)
                if inferred:
                    r.update(inferred)
    refunds = [A.refund_from_payload(rf) for rf in order.get("refunds") or []]
    outcomes = A.apply_refunds(rows, refunds)
    for r in rows:
        r.update(outcomes.get(r["line_id"], {}))
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--shop", default="la-fam-ams.myshopify.com")
    ap.add_argument("--days", type=int, default=60)
    ap.add_argument("--write", action="store_true", help="upsert into order_lines (default: dry run, report only)")
    ap.add_argument("--dry-run", action="store_true", help="explicit dry run (the default)")
    ap.add_argument("--show", type=int, default=15)
    ap.add_argument("--legacy-until", default=None,
                    help="ISO time the consent-aware extension went live: older orders link by unmarked "
                         "line property / consent-unknown inference (Revan, 2026-12-08)")
    args = ap.parse_args()
    if args.write and args.dry_run:
        ap.error("--write and --dry-run together")
    legacy_until = A.parse_ts(args.legacy_until) if args.legacy_until else None
    if args.legacy_until and legacy_until is None:
        ap.error(f"--legacy-until: not a time: {args.legacy_until!r}")
    if legacy_until and legacy_until > datetime.now(timezone.utc):
        ap.error("--legacy-until is in the future: pass the time the consent-aware extension went live")

    from app.services.supabase import get_supabase_client
    from app.services.collection.hashing import configured_pepper
    from app.services.collection.shopify_admin import AdminClient, brand_token

    sb = get_supabase_client()
    token = brand_token(sb, args.shop)
    if not token:
        print(f"no Admin token for {args.shop}")
        return 1
    admin = AdminClient(args.shop, token)
    scopes = admin.scopes()
    if args.days > 60 and "read_all_orders" not in scopes:
        print(f"note: no read_all_orders scope; Shopify returns only the last 60 days")
    now = datetime.now(timezone.utc)
    since = now - timedelta(days=args.days)
    orders = [o for o in admin.paginate("orders.json", "orders", status="any", limit=250,
                                        created_at_min=since.isoformat())
              if (o.get("financial_status") or "") in PAID and not o.get("test")]
    sessions = load_sessions(sb, args.shop, since - A.INFER_WINDOW)
    by_id = {str(s["id"]).lower(): s for s in sessions}
    products = product_lookup(sb, args.shop)
    attach_events(sb, sessions)
    pepper = configured_pepper()
    consent_rows = load_consent_rows(sb, args.shop)

    all_rows: list[dict] = []
    # Exact links first, across all orders, so inference never takes a session an exact
    # label already owns; then oldest order first, so the earliest purchase claims a session.
    orders.sort(key=lambda o: o.get("created_at") or "")
    claimed: set = {sid for o in orders for sid in A.order_session_ids(o)}
    for o in orders:
        needed = A.order_session_ids(o)
        missing = [sid for sid in needed if sid not in by_id]
        if missing:
            # shop-scoped: a session id in a cart is the browser's claim (review #1)
            extra = sb.table("tryon_sessions").select("*").in_("id", missing).ilike(
                "shop_domain", args.shop).execute().data or []
            attach_events(sb, extra)
            for s in extra:
                by_id[str(s["id"]).lower()] = s
        all_rows.extend(backfill_order(o, args.shop, by_id, sessions, products, now, pepper, claimed,
                                       legacy_until=legacy_until, consent_rows=consent_rows))

    keep = existing_exact(sb, args.shop, sorted({r["order_id"] for r in all_rows}))
    rows = [r for r in all_rows if (r["order_id"], r["line_id"]) not in keep]

    c = Counter(r["attribution"] for r in all_rows)
    web = [r for r in all_rows if (r.get("source_name") or "web") == "web"]
    print(f"{args.shop}: {len(orders)} paid orders, {len(all_rows)} lines ({len(web)} web) since {since.date()}; "
          f"{len(sessions)} widget sessions; product_attributes {len(products)}; pepper {'set' if pepper else 'unset'}; "
          f"consent rows {len(consent_rows)}; legacy until {legacy_until.isoformat() if legacy_until else 'off'}")
    print("  attribution: " + ", ".join(f"{k} {v}" for k, v in c.most_common()))
    inf = [r for r in all_rows if r["attribution"] == "inferred"]
    if inf:
        bands = Counter(f"{r['attribution_confidence']:.2f}" for r in inf)
        print("  inferred confidence: " + ", ".join(f"{k}: {v}" for k, v in sorted(bands.items(), reverse=True)))
    labelled = [r for r in all_rows if r["attribution"] in EXACT | {"inferred"} and r.get("size_recommended") and r.get("size_bought")]
    if labelled:
        same = sum(1 for r in labelled if r["size_recommended"] == r["size_bought"])
        print(f"  bought the recommended size: {same}/{len(labelled)}")
    returned = [r for r in all_rows if r.get("returned_qty")]
    print(f"  lines returned: {len(returned)} ({sum(1 for r in returned if r['attribution'] != 'none')} attributed); "
          f"bracketed lines: {sum(1 for r in all_rows if r['is_bracketed'])}")
    print(f"  already exact in order_lines (left alone): {len(keep)}; would write: {len(rows)}")
    for r in [r for r in all_rows if r["attribution"] != "none"][: args.show]:
        print(f"  - {r['order_id']}/{r['line_id']} {r['attribution']}({r['attribution_confidence']}) "
              f"{(r['title'] or '')[:36]!r} bought={r['size_bought']} rec={r['size_recommended']} "
              f"returned={r.get('returned_qty', 0)}")
    if not args.write:
        print("dry run: nothing written (use --write)")
        return 0
    from app.services.supabase import supabase_service
    supabase_service.client = sb
    supabase_service.upsert_order_lines(rows)  # grouped by columns (see there)
    print(f"upserted {len(rows)} rows into order_lines")
    return 0


if __name__ == "__main__":
    sys.exit(main())
