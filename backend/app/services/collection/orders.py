"""
Order line writing: fetch what attribution needs, call the pure functions in attribution.py,
write order_lines. Used by orders/paid, refunds/create, returns/*, and the checkout pixel
(which can arrive before or after orders/paid; whichever comes second links the order).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from app.services.collection import attribution as attr
from app.services.collection.hashing import configured_pepper
from app.services.collection.ua import parse_user_agent
from app.services.supabase import supabase_service


def _now() -> datetime:
    return datetime.now(timezone.utc)


def attach_events(sessions: list[dict], events: list[dict]) -> dict[str, dict]:
    """{session id: session row + "events": its recommendation events}."""
    by_sid: dict[str, list] = {}
    for e in events or []:
        sid = str(e.get("session_id") or "").lower()
        if sid:
            by_sid.setdefault(sid, []).append(e)
    out: dict[str, dict] = {}
    for s in sessions or []:
        sid = str(s.get("id") or "").lower()
        if sid:
            out[sid] = dict(s) | {"events": by_sid.get(sid, [])}
    return out


def gather_inputs(shop: str, order: dict, link: Optional[dict]) -> tuple[dict, list, dict, set, set]:
    """sessions_by_id, visitor_sessions, products_by_id, withdrawn visitor ids for one order.
    Every lookup is scoped to the shop: session ids come from the browser."""
    ordered_at = attr.parse_ts(order.get("created_at")) or _now()
    sids = attr.order_session_ids(order, link)
    sessions = supabase_service.get_tryon_sessions(sids, shop) if sids else []
    vid = attr.cart_visitor_id(order) or str((link or {}).get("visitor_id") or "") or None
    vsessions: list = []
    if vid:
        vsessions = supabase_service.get_visitor_sessions(
            shop, vid,
            (ordered_at - attr.SESSION_WINDOW).isoformat(),
            (ordered_at + attr.CLOCK_SKEW).isoformat(),
        )
    all_ids = sorted({str(s.get("id")).lower() for s in sessions + vsessions if s.get("id")})
    events = supabase_service.get_recommendation_events(all_ids, shop) if all_ids else []
    sessions_by_id = attach_events(sessions, events)
    visitor_sessions = list(attach_events(vsessions, events).values())
    pids = sorted({str(li.get("product_id")) for li in order.get("line_items") or [] if li.get("product_id")})
    products = {
        str(p["product_id"]): {"handle": p.get("handle"), "sizes": p.get("sizes")}
        for p in supabase_service.get_product_lookup(shop, pids)
        if p.get("product_id")
    }
    # Withdrawal (review #8): a visitor whose latest consent row at or before the order says
    # analytics=false is not linked, whatever their cart or pixel carries.
    vids = {v for v in [vid] + [s.get("visitor_id") for s in sessions + vsessions] if v}
    states = supabase_service.consent_states(shop, sorted(vids), ordered_at.isoformat()) if vids else {}
    withdrawn = {v for v, row in states.items() if row.get("analytics") is False}
    # ... and one whose latest row says true makes their consent-unknown sessions eligible (N1).
    consented = {v for v, row in states.items() if row.get("analytics") is True}
    return sessions_by_id, visitor_sessions, products, withdrawn, consented


def refunds_for_order(shop: str, order_id: str) -> list[dict]:
    try:
        return [attr.refund_from_event(e) for e in supabase_service.list_return_events(shop, order_id)]
    except Exception as e:
        print(f"[order_lines] return events lookup failed shop={shop} order={order_id}: {e}")
        return []


def write_order_lines(shop: str, order: dict, brand_id: Optional[str] = None) -> list[dict]:
    """Build and upsert the order's lines. Idempotent: same order, same rows. Refunds that
    arrived before the order are folded in, so outcome columns are right either way."""
    order_id = str(order.get("id") or "")
    link = supabase_service.get_checkout_link(shop, str(order.get("checkout_token") or "") or None)
    sessions_by_id, visitor_sessions, products, withdrawn, consented = gather_inputs(shop, order, link)
    ua = (order.get("client_details") or {}).get("user_agent")
    rows = attr.build_order_lines(
        order, sessions_by_id, visitor_sessions, _now(),
        shop_domain=shop, brand_id=brand_id, products_by_id=products,
        pepper=configured_pepper(), device_class=parse_user_agent(ua)["device_class"],
        checkout_link=link, withdrawn_visitors=withdrawn, consented_visitors=consented,
    )
    outcomes = attr.apply_refunds(rows, refunds_for_order(shop, order_id))
    for r in rows:
        if r["line_id"] in outcomes:
            r.update(outcomes[r["line_id"]])
    supabase_service.upsert_order_lines(rows)
    if link is None and order.get("checkout_token"):
        # The pixel may have stored its link after the read above and found no rows to
        # upgrade then: look again now the rows exist (review 2026-12-08, C).
        late = supabase_service.get_checkout_link(shop, str(order.get("checkout_token")))
        if late:
            try:
                reattribute_from_link(shop, late)
            except Exception as e:
                print(f"[order_lines] late pixel link not applied shop={shop} order={order_id}: {e}")
    return rows


def update_refund_outcomes(shop: str, order_id: str) -> int:
    """Recompute returned_qty / refunded_amount / returned_at / days_to_return from every
    refund of the order. No rows yet (refund before orders/paid): nothing to do; orders/paid
    folds the refunds in when it comes."""
    rows = supabase_service.get_order_lines(shop, order_id=order_id)
    if not rows:
        return 0
    outcomes = attr.apply_refunds(rows, refunds_for_order(shop, order_id))
    for line_id, fields in outcomes.items():
        supabase_service.update_order_line(shop, order_id, line_id, fields)
    return len(outcomes)


def apply_return(shop: str, topic: str, payload: dict) -> int:
    """returns/*: reason, status and return id per line. Lines named in the payload are
    matched by line item id; close/decline payloads may name only the return, so those
    update every line already carrying that return_id."""
    ret = attr.parse_return_payload(payload, topic)
    if not ret["return_id"]:
        return 0
    updated = 0
    named = [ln for ln in ret["lines"] if ln.get("line_id")]
    if named and ret["order_id"]:
        for ln in named:
            fields: dict[str, Any] = {"return_id": ret["return_id"], "return_status": ret["status"]}
            if ln.get("reason"):
                fields["return_reason"] = ln["reason"]
            if ln.get("note"):
                fields["return_reason_note"] = ln["note"]
            supabase_service.update_order_line(shop, ret["order_id"], ln["line_id"], fields)
            updated += 1
    else:
        updated = supabase_service.update_order_lines_by_return(shop, ret["return_id"], {"return_status": ret["status"]})
    return updated


def reattribute_from_link(shop: str, link: dict) -> int:
    """The pixel arrived after orders/paid: upgrade the stored lines' attribution. The
    order is found ONLY by the paid order's own checkout_token (review #2)."""
    if not link.get("checkout_token"):
        return 0
    rows = supabase_service.get_order_lines(shop, checkout_token=link["checkout_token"])
    if not rows:
        return 0
    pseudo = {
        "created_at": rows[0].get("ordered_at"),
        "line_items": [{"product_id": r.get("product_id")} for r in rows],
    }
    sessions_by_id, visitor_sessions, products, withdrawn, consented = gather_inputs(shop, pseudo, link)
    changes = attr.reattribute_lines(rows, link, sessions_by_id, visitor_sessions, _now(), products_by_id=products,
                                     withdrawn_visitors=withdrawn, consented_visitors=consented)
    order_id = str(rows[0].get("order_id"))
    for line_id, fields in changes.items():
        supabase_service.update_order_line(shop, order_id, line_id, fields)
    return len(changes)
