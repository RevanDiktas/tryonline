"""
Shopify webhooks — orders/paid for purchase attribution, refunds/create for return
tracking, bracketing detection; GDPR compliance webhooks.
"""
import asyncio
import base64
import hmac
import hashlib
import json
from fastapi import APIRouter, BackgroundTasks, Request, HTTPException, Response
from typing import Any

from app.services.supabase import supabase_service
from app.services.collection import compliance
from app.services.collection import orders as order_lines
from app.services.collection.attribution import gid_tail
from app.services.collection.hashing import configured_pepper, hash_email
from app.config import get_settings

router = APIRouter()
settings = get_settings()

# Cart line property carrying the try-on session. The leading underscore hides
# it from the shopper in cart and checkout; the bare name is what blocks
# deployed before 2026-10-04 write, so carts made on those still attribute.
TRYON_SESSION_ATTR = "_tryon_session_id"
TRYON_SESSION_ATTRS = (TRYON_SESSION_ATTR, "tryon_session_id")
# Cart attribute the store block sets once the widget has shown this shopper a size, so an
# order placed with the store's own button still counts as a widget order.
TRYON_VISITOR_ATTR = "_tryon_visitor_id"

# Compliance webhook topics (Shopify mandatory for App Store)
COMPLIANCE_TOPICS = {"customers/data_request", "customers/redact", "shop/redact"}
# Same URI may receive app/uninstalled if configured in shopify.app.toml
ALLOWED_WEBHOOK_TOPICS = COMPLIANCE_TOPICS | {"app/uninstalled"}
RETURN_TOPICS = {"returns/request", "returns/approve", "returns/close", "returns/decline"}


def _shop_of(request: Request, payload: dict) -> str | None:
    shop = (
        request.headers.get("X-Shopify-Shop-Domain")
        or payload.get("shop_domain")
        or payload.get("myshopify_domain")
        or payload.get("domain")
    )
    return str(shop).strip().lower() or None if shop else None


def _verify_shopify_hmac(body: bytes, hmac_header: str | None) -> bool:
    """Verify Shopify webhook HMAC using the shared dependency."""
    from app.api.deps import verify_shopify_webhook
    return verify_shopify_webhook(body, hmac_header)


def _get_session_id_from_order(order: dict[str, Any]) -> str | None:
    """Extract tryon_session_id from order note_attributes or line_item properties."""
    # Cart attributes → order.note_attributes
    attrs = order.get("note_attributes") or []
    for a in attrs:
        if isinstance(a, dict) and a.get("name") in TRYON_SESSION_ATTRS:
            v = a.get("value")
            return str(v) if v else None
    # Fallback: line item properties (if theme put it there)
    for item in order.get("line_items") or []:
        props = item.get("properties") or []
        for p in props:
            if isinstance(p, dict) and p.get("name") in TRYON_SESSION_ATTRS:
                v = p.get("value")
                return str(v) if v else None
    return None


def _get_visitor_id_from_order(order: dict[str, Any]) -> str | None:
    for a in order.get("note_attributes") or []:
        if isinstance(a, dict) and a.get("name") == TRYON_VISITOR_ATTR and a.get("value"):
            return str(a["value"])[:64]
    return None


def _tryon_variant_id(order: dict[str, Any]) -> str | None:
    """Variant of the line the widget added (the one carrying the session)."""
    for li in order.get("line_items") or []:
        for p in li.get("properties") or []:
            if isinstance(p, dict) and p.get("name") in TRYON_SESSION_ATTRS and p.get("value"):
                return str(li.get("variant_id") or "") or None
    return None


def _order_client_context(order: dict[str, Any]) -> dict[str, str | None]:
    """Device and location Shopify recorded for the order. Country is the full
    name (e.g. "Netherlands"), matching what widget events store."""
    cd = order.get("client_details") or {}
    addr = (
        order.get("shipping_address")
        or order.get("billing_address")
        or (order.get("customer") or {}).get("default_address")
        or {}
    )
    return {
        "user_agent": cd.get("user_agent") or None,
        "ip_address": cd.get("browser_ip") or None,
        "country": addr.get("country") or None,
        "city": addr.get("city") or None,
    }


def _detect_bracketing(order: dict[str, Any]) -> tuple[bool, int]:
    """Detect if an order contains bracketed items (same product, multiple sizes).
    Returns (is_bracketed, bracket_item_count)."""
    from collections import Counter
    product_ids = Counter()
    for li in order.get("line_items") or []:
        pid = li.get("product_id")
        if pid:
            product_ids[pid] += 1
    bracket_count = sum(c for c in product_ids.values() if c > 1)
    return (bracket_count > 0, bracket_count)


def _get_line_items_with_tryon(order: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract line items with tryon attribution. Returns [{ session_id, size, quantity, price }, ...]"""
    TRYON_SIZE_ATTR = "_tryon_size"
    order_session = _get_session_id_from_order(order)
    items: list[dict[str, Any]] = []
    for li in order.get("line_items") or []:
        sid: str | None = None
        size: str | None = None
        for p in li.get("properties") or []:
            if isinstance(p, dict):
                n = p.get("name") or ""
                v = p.get("value")
                if n in TRYON_SESSION_ATTRS and v:
                    sid = str(v)
                elif n == TRYON_SIZE_ATTR and v:
                    size = str(v).strip() or None
        if not sid and order_session and size:
            sid = order_session
        if sid:
            qty = int(li.get("quantity", 1) or 1)
            price = float(li.get("price", 0) or 0) * qty
            items.append({
                "session_id": sid,
                "size": size or (str(li.get("variant_title") or "").strip()) or None,
                "quantity": qty,
                "price": price,
                "product_id": str(li.get("product_id") or ""),
                "variant_id": str(li.get("variant_id") or ""),
            })
    return items


# Seconds before each attempt to write order_lines after orders/paid has been answered.
ORDER_LINES_RETRY_DELAYS = (0, 5, 30)


async def _write_order_lines_later(shop: str, order: dict, order_id: str) -> None:
    """After the 200 (Shopify allows 5 s; this is ~8 blocking Supabase calls), in a worker
    thread so the event loop keeps serving, with retries. What still fails is recovered by
    scripts/backfill_order_lines.py (review 2026-12-08, R4-6)."""
    last = None
    for delay in ORDER_LINES_RETRY_DELAYS:
        if delay:
            await asyncio.sleep(delay)
        try:
            def run():
                return order_lines.write_order_lines(
                    shop, order, brand_id=supabase_service._resolve_brand_id(shop))
            rows = await asyncio.to_thread(run)
            print(f"[order_lines] order={order_id} lines={len(rows)} "
                  f"attribution={[r['attribution'] for r in rows]}")
            return
        except Exception as e:
            last = e
            print(f"[order_lines] attempt failed shop={shop} order={order_id}: {e}")
    print(f"[order_lines] !!! not written after {len(ORDER_LINES_RETRY_DELAYS)} attempts "
          f"shop={shop} order={order_id}: {last} (backfill_order_lines.py recovers it)")


@router.post("/shopify/orders-paid")
async def shopify_orders_paid(request: Request, background: BackgroundTasks):
    """
    Handle Shopify orders/paid webhook.
    Extracts session_id from cart attributes, writes purchase event.
    Idempotent by order_id.
    """
    body = await request.body()
    hmac_header = request.headers.get("X-Shopify-Hmac-Sha256")
    if not _verify_shopify_hmac(body, hmac_header):
        raise HTTPException(status_code=401, detail="Invalid HMAC")

    try:
        order = json.loads(body)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON")

    order_id = str(order.get("id") or "")
    if not order_id:
        raise HTTPException(status_code=400, detail="Missing order id")

    session_id = _get_session_id_from_order(order)
    shop_domain = (
        request.headers.get("X-Shopify-Shop-Domain")
        or order.get("shop_domain")
        or (order.get("shop", {}).get("myshopify_domain") if isinstance(order.get("shop"), dict) else None)
    )

    total_price = float(order.get("total_price", 0) or 0)
    currency = str(order.get("currency", "USD") or "USD")

    tryon_items = _get_line_items_with_tryon(order)
    is_bracketed, bracket_count = _detect_bracketing(order)
    event_data: dict[str, Any] = {
        "order_id": order_id,
        "amount": total_price,
        "currency": currency,
        "is_bracketed": is_bracketed,
        "bracket_items": bracket_count,
    }
    if tryon_items:
        event_data["items"] = tryon_items
    visitor_id = _get_visitor_id_from_order(order)
    if visitor_id:
        event_data["tryon_visitor_id"] = visitor_id

    # Include raw line_items for closet population + per-SKU purchase analytics
    # (product_id, title, price, variant_id, sku)
    raw_line_items = order.get("line_items") or []
    if raw_line_items:
        event_data["line_items"] = [
            {
                "product_id": str(li.get("product_id") or ""),
                "variant_id": str(li.get("variant_id") or ""),
                "sku": str(li.get("sku") or ""),
                "title": li.get("title") or li.get("name") or "",
                "price": str(li.get("price", "0")),
                "quantity": li.get("quantity", 1),
            }
            for li in raw_line_items
        ]

    client = _order_client_context(order)
    # The purchase event is what the dashboard reads; it stays exactly as it was.
    event_id = await supabase_service.track_purchase(
        order_id=order_id,
        session_id=session_id,
        shop_domain=shop_domain,
        amount=total_price,
        currency=currency,
        event_data=event_data,
        variant_id=_tryon_variant_id(order),
        **client,
    )

    # order_lines (data pipeline): one row per line with attribution and, later, its outcome.
    # Written after the response, never failing the webhook: a 500 would make Shopify retry
    # and, before migration 013 is applied, eventually drop the subscription.
    if shop_domain:
        background.add_task(_write_order_lines_later, str(shop_domain).strip().lower(), order, str(order_id))

    if event_id is None and session_id:
        # Idempotent: already exists
        return Response(status_code=200, content="OK")
    if event_id is None:
        return Response(status_code=200, content="OK")  # No session_id, skip
    return Response(status_code=200, content="OK")


# --- Mandatory compliance webhooks (GDPR/CCPA; required for App Store) ---
# Shopify sends all three topics to the same URI; identify by X-Shopify-Topic header.


@router.post("/shopify/compliance")
async def shopify_compliance_webhook(request: Request, background: BackgroundTasks):
    """
    Single endpoint for mandatory compliance webhooks: customers/data_request,
    customers/redact, shop/redact. Verify HMAC, acknowledge with 200. Actual
    data deletion/export can be implemented or queued here.
    """
    body = await request.body()
    hmac_header = request.headers.get("X-Shopify-Hmac-Sha256")
    if not _verify_shopify_hmac(body, hmac_header):
        raise HTTPException(status_code=401, detail="Invalid HMAC")

    try:
        payload = json.loads(body) if body else {}
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON")

    topic = (request.headers.get("X-Shopify-Topic") or "").strip()
    if topic not in ALLOWED_WEBHOOK_TOPICS:
        raise HTTPException(status_code=400, detail="Unknown compliance topic")

    # Shopify requires 200 within 5s; these touch a handful of indexed rows.
    # Until 2026-12-05 the three compliance topics were acknowledged and did nothing. They now
    # act on the data pipeline tables (migration 013). analytics_events and tryon_sessions
    # rows are still not exported or erased here: that gap remains.
    if topic in COMPLIANCE_TOPICS:
        shop = _shop_of(request, payload)
        if not shop:
            print(f"[compliance] !!! {topic}: no shop domain, nothing recorded")
        else:
            # Recorded before the 200 (a failure here is a 5xx, so Shopify redelivers), then
            # processed with retries after it (review #14).
            try:
                row_id = compliance.record(topic, shop, payload)
            except Exception as e:
                print(f"[compliance] !!! {topic} shop={shop}: could not record the request: {e}")
                raise HTTPException(status_code=503, detail="Could not record the request")
            background.add_task(compliance.process_with_retries, row_id)
    elif topic == "app/uninstalled":
        # Null the access token so has_shopify_session() returns false. Brand row is
        # retained; shop/redact handles data deletion 48h later if no reinstall.
        shop_domain = (
            request.headers.get("X-Shopify-Shop-Domain")
            or payload.get("myshopify_domain")
            or payload.get("domain")
        )
        if shop_domain:
            try:
                supabase_service.clear_shopify_tokens_matching_shop_domain(shop_domain)
                print(f"[Shopify uninstall] cleared token shop={shop_domain!r}")
            except Exception as e:
                print(f"[Shopify uninstall] clear token error shop={shop_domain!r}: {e}")

    return Response(status_code=200, content="OK", media_type="text/plain")


def _handle_compliance(topic: str, payload: dict, shop: str | None):
    """For the legacy per-topic GDPR URLs in shopify.py: the same path as the main webhook
    (review round 3, N5). Records the pending request and returns a Starlette BackgroundTask
    that processes it with retries after the response, so nothing blocks the event loop.
    The caller attaches it to its response (JSONResponse(..., background=task)). Raises when
    the request cannot even be recorded, so the caller answers 5xx and Shopify retries."""
    from starlette.background import BackgroundTask
    if not shop:
        print(f"[compliance] !!! {topic}: no shop domain, nothing recorded")
        return None
    row_id = compliance.record(topic, shop, payload)
    return BackgroundTask(compliance.process_with_retries, row_id)


@router.post("/shopify/refunds-created")
async def shopify_refunds_created(request: Request):
    """
    Handle Shopify refunds/create webhook.
    Tracks return events for return-rate analytics and revenue-lost calculations.
    Idempotent by refund_id.
    """
    body = await request.body()
    hmac_header = request.headers.get("X-Shopify-Hmac-Sha256")
    if not _verify_shopify_hmac(body, hmac_header):
        raise HTTPException(status_code=401, detail="Invalid HMAC")

    try:
        refund = json.loads(body)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON")

    refund_id = str(refund.get("id") or "")
    order_id = str(refund.get("order_id") or "")
    if not refund_id:
        raise HTTPException(status_code=400, detail="Missing refund id")

    shop_domain = (
        request.headers.get("X-Shopify-Shop-Domain")
        or refund.get("shop_domain")
    )

    refund_line_items = refund.get("refund_line_items") or []
    total_refunded = 0.0
    returned_products: list[dict[str, Any]] = []
    for rli in refund_line_items:
        qty = int(rli.get("quantity", 0) or 0)
        subtotal = float(rli.get("subtotal", 0) or 0)
        total_refunded += subtotal
        li = rli.get("line_item") or {}
        returned_products.append({
            "product_id": str(li.get("product_id") or ""),
            "variant_id": str(li.get("variant_id") or ""),
            "sku": str(li.get("sku") or ""),
            "title": li.get("title") or li.get("name") or "",
            "quantity": qty,
            "subtotal": subtotal,
            # For order_lines: which line, and whether it came back or was cancelled unshipped.
            "line_item_id": str(rli.get("line_item_id") or li.get("id") or ""),
            "restock_type": rli.get("restock_type"),
        })

    reason = refund.get("note") or ""
    for tr in refund.get("transactions") or []:
        if tr.get("kind") == "refund":
            total_refunded = max(total_refunded, float(tr.get("amount", 0) or 0))

    if supabase_service.return_exists(shop_domain, refund_id):
        _update_order_line_outcomes(shop_domain, order_id)  # idempotent recompute
        return Response(status_code=200, content="OK")  # Shopify retry

    # A return belongs to whoever made the order: copy the purchase's session,
    # shopper, product, device and location so return rates join to try-ons.
    purchase: dict[str, Any] = {}
    if order_id:
        try:
            purchase = supabase_service.find_purchase_for_order(shop_domain, order_id) or {}
        except Exception as e:
            print(f"[refunds] purchase lookup failed shop={shop_domain} order={order_id}: {e}")

    event_data: dict[str, Any] = {
        "refund_id": refund_id,
        "order_id": order_id,
        "amount_refunded": total_refunded,
        "reason": reason,
        "items": returned_products,
        "refund_created_at": refund.get("created_at") or refund.get("processed_at"),
    }

    try:
        await supabase_service.track_event(
            event_type="return",
            user_id=purchase.get("user_id"),
            session_id=purchase.get("session_id"),
            shop_domain=shop_domain,
            product_id=purchase.get("product_id"),
            variant_id=purchase.get("variant_id"),
            country=purchase.get("country"),
            city=purchase.get("city"),
            user_agent=purchase.get("user_agent"),
            ip_address=purchase.get("ip_address"),
            event_data=event_data,
        )
    except Exception as e:
        if "duplicate" in str(e).lower() or "unique" in str(e).lower():
            _update_order_line_outcomes(shop_domain, order_id)
            return Response(status_code=200, content="OK")  # lost a retry race
        raise

    _update_order_line_outcomes(shop_domain, order_id)
    return Response(status_code=200, content="OK")


def _update_order_line_outcomes(shop_domain: str | None, order_id: str) -> None:
    """Recompute the order's line outcomes from all its refunds. When orders/paid has not
    written the lines yet, it folds these refunds in itself when it does."""
    if not shop_domain or not order_id:
        return
    try:
        n = order_lines.update_refund_outcomes(str(shop_domain).strip().lower(), order_id)
        print(f"[order_lines] refund outcomes order={order_id} lines_updated={n}")
    except Exception as e:
        print(f"[order_lines] refund outcomes failed shop={shop_domain} order={order_id}: {e}")


@router.post("/shopify/returns")
async def shopify_returns(request: Request):
    """
    returns/request | returns/approve | returns/close | returns/decline (read_returns scope).
    Line-level return reason (Shopify's enum, e.g. SIZE_TOO_SMALL), status and return id on
    order_lines. A return for an order whose lines are not written yet is logged and skipped.
    """
    body = await request.body()
    if not _verify_shopify_hmac(body, request.headers.get("X-Shopify-Hmac-Sha256")):
        raise HTTPException(status_code=401, detail="Invalid HMAC")
    try:
        payload = json.loads(body) if body else {}
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid JSON")
    topic = (request.headers.get("X-Shopify-Topic") or "").strip().lower()
    if topic not in RETURN_TOPICS:
        return Response(status_code=200, content="OK")  # acknowledged, not ours to handle
    shop_domain = _shop_of(request, payload)
    if shop_domain:
        try:
            n = order_lines.apply_return(shop_domain, topic, payload)
            print(f"[order_lines] {topic} return={gid_tail(payload.get('id'))} lines_updated={n}")
        except Exception as e:
            print(f"[order_lines] {topic} failed shop={shop_domain}: {e}")
    return Response(status_code=200, content="OK")
