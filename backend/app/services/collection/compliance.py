"""
Shopify compliance webhooks (customers/redact, customers/data_request, shop/redact), made
durable (review 2026-12-05, #14 and #15).

The webhook records the request first (compliance_requests, status 'pending', the payload
with the raw email replaced by its hash and our account's user_id), answers 200 inside
Shopify's 5 s, then processes it in a background task with retries. Every attempt is
counted; a failure is stored in last_error and logged loudly, and
scripts/process_compliance.py retries pending / failed rows until MAX_ATTEMPTS.

Exports (data_request) hold pseudonymous rows only: IP addresses, user agents and any raw
email are stripped before storing. The merchant collects them from
GET /api/brand/compliance-exports; the retention function clears an export once fetched or
after 30 days.
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from app.services.collection.hashing import configured_pepper, hash_email
from app.services.supabase import supabase_service

MAX_ATTEMPTS = 8
RETRY_DELAYS = (0, 2, 10)  # seconds before each in-process attempt (3 attempts)
# After the in-process attempts the sweeper retries, waiting this long after attempt n
# (n = 3..7), so an outage of up to about a day is ridden out (review 2026-12-08, R4-7).
SWEEP_BACKOFF = {3: timedelta(minutes=15), 4: timedelta(hours=1), 5: timedelta(hours=3),
                 6: timedelta(hours=6), 7: timedelta(hours=12)}
LEASE = timedelta(minutes=10)  # a claimed row is the claimant's until then (N3)
DEDUPE_WINDOW = timedelta(hours=24)
ALERT_TAG = "[COMPLIANCE-ALERT]"
log = logging.getLogger("tryon.compliance")
TOPICS = ("customers/redact", "customers/data_request", "shop/redact")
# Never in an export: network identifiers and raw contact details.
STRIP_KEYS = {"ip_address", "user_agent", "browser_ip", "email", "contact_email", "phone"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sanitise_payload(payload: dict, pepper: Optional[str]) -> dict:
    """The webhook body as stored: email -> email_hash, phone dropped, plus our own
    account id for that email (resolved now, because the email is not kept)."""
    clean = copy.deepcopy(payload) if isinstance(payload, dict) else {}
    customer = clean.get("customer") if isinstance(clean.get("customer"), dict) else {}
    email = customer.pop("email", None)
    customer.pop("phone", None)
    if email:
        customer["email_hash"] = hash_email(email, pepper)
        customer["user_id"] = supabase_service.find_user_id_by_email(email)
    if customer:
        clean["customer"] = customer
    return strip_personal(clean)


def strip_personal(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: strip_personal(v) for k, v in obj.items() if k not in STRIP_KEYS}
    if isinstance(obj, list):
        return [strip_personal(v) for v in obj]
    return obj


def payload_hash(clean: dict) -> str:
    return hashlib.sha256(json.dumps(clean, sort_keys=True, default=str).encode()).hexdigest()


def record(topic: str, shop: str, payload: dict) -> Optional[int]:
    """Insert the pending request, or return the row already recorded for the same webhook
    (Shopify redelivers): same data_request id (unique index), or the same payload within
    24 h. Raises when it cannot be recorded, so the webhook answers 5xx and Shopify retries
    the delivery instead of us losing it."""
    clean = sanitise_payload(payload, configured_pepper())
    customer = clean.get("customer") or {}
    request_id = str((payload.get("data_request") or {}).get("id") or "") or None
    digest = payload_hash(clean)
    since = (datetime.now(timezone.utc) - DEDUPE_WINDOW).isoformat()
    dup = supabase_service.find_compliance_duplicate(shop, topic, request_id, digest, since)
    if dup is not None:
        print(f"[compliance] {topic} shop={shop}: redelivery of request {dup}, not recorded again")
        return dup
    try:
        return supabase_service.insert_compliance_request({
            "shop_domain": shop,
            "topic": topic,
            "customer_id": str(customer.get("id") or "") or None,
            "request_id": request_id,
            "payload": clean,
            "payload_hash": digest,
            "status": "pending",
            "attempts": 0,
        })
    except Exception as e:
        if request_id and ("duplicate" in str(e).lower() or "unique" in str(e).lower()):
            dup = supabase_service.find_compliance_duplicate(shop, topic, request_id, digest, since)
            if dup is not None:
                return dup  # lost a race with a concurrent delivery
        raise


def _keys(payload: dict) -> tuple[Optional[str], list[str], Optional[str], Optional[str]]:
    customer = payload.get("customer") or {}
    customer_id = str(customer.get("id") or "").strip() or None
    raw = payload.get("orders_to_redact") or payload.get("orders_requested") or []
    order_ids = [str(o) for o in raw if str(o).strip().isdigit()]
    return customer_id, order_ids, customer.get("email_hash"), customer.get("user_id")


def _execute(row: dict) -> dict:
    """Do the work of one request; returns the columns to store on success."""
    shop, topic, payload = row["shop_domain"], row["topic"], row.get("payload") or {}
    if topic == "shop/redact":
        return {"export": supabase_service.redact_shop(shop)}
    customer_id, order_ids, email_hash, user_id = _keys(payload)
    if topic == "customers/redact":
        return {"export": supabase_service.redact_customer(shop, customer_id, order_ids, email_hash, user_id)}
    if topic == "customers/data_request":
        found = supabase_service.collect_customer_data(shop, customer_id, order_ids, email_hash, user_id)
        return {"export": strip_personal(json.loads(json.dumps(found, default=str)))}
    raise ValueError(f"unknown compliance topic {topic!r}")


def _scrubbed_payload(payload: Optional[dict]) -> dict:
    """After processing, keep only what proves the request was handled: no email hash, no
    user id, no customer id (N4). Counts live in `export` for redacts."""
    p = payload or {}
    out: dict = {}
    for k in ("orders_to_redact", "orders_requested"):
        if isinstance(p.get(k), list):
            out[f"{k}_count"] = len(p[k])
    return out


def process_once(row_id) -> bool:
    """One attempt, under a lease so the background task and the sweeper never run the
    same request at once. True when the request is done (now or before)."""
    row = supabase_service.get_compliance_request(row_id)
    if not row:
        print(f"[compliance] request {row_id} not found")
        return False
    if row.get("status") == "done":
        return True
    now = datetime.now(timezone.utc)
    if not supabase_service.claim_compliance_request(row_id, (now + LEASE).isoformat(), now.isoformat()):
        print(f"[compliance] request {row_id} is being processed elsewhere (leased)")
        return False
    attempts = int(row.get("attempts") or 0) + 1
    try:
        result = _execute(row)
    except Exception as e:
        gave_up = attempts >= MAX_ATTEMPTS
        retry_at = None if gave_up else (now + SWEEP_BACKOFF.get(attempts, timedelta(0))).isoformat()
        supabase_service.update_compliance_request(row_id, {
            "status": "gave_up" if gave_up else "failed", "attempts": attempts, "processing_until": retry_at,
            "last_error": f"{type(e).__name__}: {e}"[:1000]})
        level = "GAVE UP" if gave_up else "failed"
        log.error("%s %s %s shop=%s request=%s attempt %s/%s: %s", ALERT_TAG, level, row["topic"],
                  row["shop_domain"], row_id, attempts, MAX_ATTEMPTS, e)
        print(f"[compliance] !!! {level} {row['topic']} shop={row['shop_domain']} request={row_id} "
              f"attempt {attempts}/{MAX_ATTEMPTS}: {e}")
        return False
    # A data_request export keeps its Shopify customer id until the merchant fetches it (or the
    # 30-day purge), so they know whose export it is; redact records drop it now (#9).
    keep_customer = row.get("topic") == "customers/data_request"
    supabase_service.update_compliance_request(row_id, {
        "status": "done", "attempts": attempts, "last_error": None, "processed_at": _now(),
        "processing_until": None, "payload": _scrubbed_payload(row.get("payload")),
        **({} if keep_customer else {"customer_id": None}),
        **result})
    print(f"[compliance] {row['topic']} shop={row['shop_domain']} request={row_id} done (attempt {attempts})")
    return True


def run_open(limit: int = 50) -> dict:
    """Retry pending / failed rows (and expired leases) below MAX_ATTEMPTS; used by the
    in-process sweeper and scripts/process_compliance.py."""
    out = {"done": 0, "failed": 0}
    rows = supabase_service.list_open_compliance_requests(limit)
    for row in rows:
        if int(row.get("attempts") or 0) >= MAX_ATTEMPTS:
            log.error("%s GAVE UP earlier: request %s %s shop=%s: %s", ALERT_TAG, row["id"], row["topic"],
                      row["shop_domain"], row.get("last_error"))
            out["failed"] += 1
            continue
        out["done" if process_once(row["id"]) else "failed"] += 1
    return out


async def process_with_retries(row_id) -> None:
    """Background task after the webhook's 200: up to len(RETRY_DELAYS) attempts here; what is
    still failed is picked up by scripts/process_compliance.py."""
    for delay in RETRY_DELAYS:
        if delay:
            await asyncio.sleep(delay)
        try:
            if await asyncio.to_thread(process_once, row_id):
                return
        except Exception as e:  # the status update itself failed
            print(f"[compliance] !!! request {row_id}: could not record the attempt: {e}")
