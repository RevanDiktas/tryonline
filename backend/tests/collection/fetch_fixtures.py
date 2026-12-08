#!/usr/bin/env python3
"""
Fetch real La Fam orders (read-only) and save them as test fixtures with every piece of
personal data removed.

    cd backend && SSL_CERT_FILE=/etc/ssl/cert.pem .venv/bin/python tests/collection/fetch_fixtures.py

Reads the shop's Admin token from brands (service role, from backend/.env). Writes nothing to
Supabase or Shopify. Each fixture is checked after sanitising: no email, name, phone, address
line, zip or IP from the original order may appear anywhere in the saved JSON.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent.parent
FIXTURES = HERE / "fixtures"
SHOP = "la-fam-ams.myshopify.com"
API = "2024-10"
ORDERS = {
    "18714998866250": "linked: line property _tryon_session_id",
    "18501729419594": "linked: line property _tryon_session_id",
    "18723776725322": "unlinked: widget line not the one bought",
    "18701940949322": "unlinked",
}

# Whole sub-objects that carry a person or a secret.
DROP_KEYS = {
    "customer", "billing_address", "shipping_address", "email", "contact_email", "phone",
    "browser_ip", "token", "cart_token", "checkout_token", "order_status_url", "device_id",
    "note", "fulfillments", "company", "user_id", "buyer_accepts_marketing", "landing_site",
    "landing_site_ref", "referring_site", "source_url", "source_identifier", "reference",
    "payment_terms", "location_id", "confirmation_number", "user_id", "destination",
    "origin_location", "receipt", "payment_details", "authorization",
}
FAKE_EMAIL = "shopper{n}@example.test"


def _env() -> dict[str, str]:
    out: dict[str, str] = {}
    for line in (BACKEND / ".env").read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def _get(url: str, headers: dict[str, str]) -> dict | list:
    return json.load(urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30))


def _pii_strings(order: dict) -> set[str]:
    """Strings from the original order that must not survive sanitising."""
    found: set[str] = set()
    for k in ("email", "contact_email", "phone", "browser_ip"):
        if order.get(k):
            found.add(str(order[k]))
    cust = order.get("customer") or {}
    for k in ("email", "phone", "first_name", "last_name"):
        if cust.get(k):
            found.add(str(cust[k]))
    for addr in (order.get("billing_address"), order.get("shipping_address"), cust.get("default_address")):
        for k in ("first_name", "last_name", "name", "address1", "address2", "phone", "zip", "company"):
            v = (addr or {}).get(k)
            if v and len(str(v)) >= 3:
                found.add(str(v))
    ip = (order.get("client_details") or {}).get("browser_ip")
    if ip:
        found.add(str(ip))
    return found


def _scrub(obj, n: int):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in DROP_KEYS:
                continue
            out[k] = _scrub(v, n)
        return out
    if isinstance(obj, list):
        return [_scrub(v, n) for v in obj]
    return obj


def _props(props: list, keep_prefix=("_tryon", "tryon_")) -> list:
    """Keep our own properties; other apps' values (e.g. La Fam's _mr) may carry anything."""
    out = []
    for p in props or []:
        name = str(p.get("name") or "")
        if name.startswith(keep_prefix) or name.lower() in ("size", "maat"):
            out.append({"name": name, "value": p.get("value")})
        else:
            out.append({"name": name, "value": "redacted"})
    return out


def sanitise_order(order: dict, n: int) -> dict:
    pii = _pii_strings(order)
    country = ((order.get("shipping_address") or order.get("billing_address") or {}).get("country"))
    country_code = ((order.get("shipping_address") or order.get("billing_address") or {}).get("country_code"))
    clean = _scrub(order, n)
    for li in clean.get("line_items") or []:
        li["properties"] = _props(li.get("properties") or [])
    clean["note_attributes"] = _props(clean.get("note_attributes") or [])
    cd = clean.get("client_details") or {}
    clean["client_details"] = {"user_agent": cd.get("user_agent"), "accept_language": cd.get("accept_language")}
    # Fake person, real shape: the webhook hashes email and redact matches customer id.
    clean["email"] = FAKE_EMAIL.format(n=n)
    clean["contact_email"] = FAKE_EMAIL.format(n=n)
    clean["customer"] = {"id": 7000000000000 + n, "email": FAKE_EMAIL.format(n=n)}
    clean["shipping_address"] = {"country": country, "country_code": country_code, "city": "Testcity"}
    text = json.dumps(clean)
    leaked = [s for s in pii if s and s in text]
    if leaked:
        raise SystemExit(f"PII survived sanitising order {order.get('id')}: {len(leaked)} strings")
    if re.search(r"[A-Za-z0-9._%+-]+@(?!example\.test)[A-Za-z0-9.-]+\.[a-z]{2,}", text):
        raise SystemExit(f"an email address survived sanitising order {order.get('id')}")
    return clean


def sanitise_session(row: dict) -> dict:
    keep = ("id", "shop_domain", "product_id", "product_name", "variant_id", "size_recommended",
            "size_selected", "action", "created_at")
    return {k: row.get(k) for k in keep}


def main() -> None:
    env = _env()
    url, key = env["SUPABASE_URL"], env["SUPABASE_SERVICE_KEY"]
    sh = {"apikey": key, "Authorization": f"Bearer {key}"}
    brand = _get(f"{url}/rest/v1/brands?select=shopify_access_token&shopify_domain=eq.{SHOP}", sh)
    token = brand[0]["shopify_access_token"]
    ah = {"X-Shopify-Access-Token": token}
    base = f"https://{SHOP}/admin/api/{API}"
    FIXTURES.mkdir(parents=True, exist_ok=True)

    n = 0
    session_ids: set[str] = set()
    for oid, why in ORDERS.items():
        n += 1
        order = _get(f"{base}/orders/{oid}.json", ah)["order"]
        clean = sanitise_order(order, n)
        clean["_fixture_note"] = why
        (FIXTURES / f"order_{oid}.json").write_text(json.dumps(clean, indent=1, sort_keys=True))
        for li in order.get("line_items") or []:
            for p in li.get("properties") or []:
                if p.get("name") == "_tryon_session_id" and p.get("value"):
                    session_ids.add(str(p["value"]))
        print(f"order {oid}: {len(order.get('line_items') or [])} lines ({why})")

    # One refunded order and its refund (the refunds/create payload is the refund object).
    q = urllib.parse.urlencode({"status": "any", "financial_status": "partially_refunded,refunded", "limit": 10})
    refunded = _get(f"{base}/orders.json?{q}", ah).get("orders") or []
    for order in refunded:
        refunds = order.get("refunds") or []
        rli = [r for r in refunds if r.get("refund_line_items")]
        if not rli:
            continue
        n += 1
        clean = sanitise_order(order, n)
        clean["_fixture_note"] = "real refunded order"
        refund = _scrub(rli[0], n)
        refund_text = json.dumps(refund)
        if any(s in refund_text for s in _pii_strings(order)):
            raise SystemExit("PII in refund")
        (FIXTURES / "order_refunded.json").write_text(json.dumps(clean, indent=1, sort_keys=True))
        (FIXTURES / "refund_real.json").write_text(json.dumps(refund, indent=1, sort_keys=True))
        print(f"refunded order {order['id']}: refund {refund.get('id')} with {len(refund['refund_line_items'])} lines")
        break

    # A real bracketed order (same product, two or more variants), if one exists recently.
    q = urllib.parse.urlencode({"status": "any", "limit": 250, "fields": "id,line_items"})
    recent = _get(f"{base}/orders.json?{q}", ah).get("orders") or []
    for o in recent:
        variants_by_product: dict = {}
        for li in o.get("line_items") or []:
            variants_by_product.setdefault(li.get("product_id"), set()).add(li.get("variant_id"))
        if any(pid and len(v) > 1 for pid, v in variants_by_product.items()):
            order = _get(f"{base}/orders/{o['id']}.json", ah)["order"]
            n += 1
            clean = sanitise_order(order, n)
            clean["_fixture_note"] = "real bracketed order"
            (FIXTURES / "order_bracketed.json").write_text(json.dumps(clean, indent=1, sort_keys=True))
            print(f"bracketed order {o['id']}")
            break
    else:
        print("no bracketed order in the last 250")

    # The sessions the linked orders point at, and their recommendation events.
    sessions = {}
    for sid in sorted(session_ids):
        rows = _get(f"{url}/rest/v1/tryon_sessions?id=eq.{sid}&select=*", sh)
        if not rows:
            continue
        ev = _get(
            f"{url}/rest/v1/analytics_events?session_id=eq.{sid}"
            "&event_type=in.(size_recommended,size_finder_estimate_shown,size_finder_completed)"
            "&select=event_type,event_data,created_at&order=created_at.asc",
            sh,
        )
        sessions[sid] = {"session": sanitise_session(rows[0]), "events": ev}
    (FIXTURES / "sessions_linked.json").write_text(json.dumps(sessions, indent=1, sort_keys=True))
    print(f"sessions: {len(sessions)}")


if __name__ == "__main__":
    sys.exit(main())
