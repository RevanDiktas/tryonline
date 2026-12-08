"""
Activate the TryOn checkout Web Pixel (shopify_app/extensions/tryon-pixel) on a store.

A web pixel extension does nothing until the app creates it on the shop with webPixelCreate;
its settings carry the shop domain the pixel reports with. Needs the write_pixels and
read_customer_events scopes. Called after install (best effort: install never fails on it)
and by scripts/activate_pixel.py for stores that installed before the pixel existed.

Shopify gates the pixel itself on the shopper's analytics consent (customer_privacy in the
extension toml), so activating it collects nothing from shoppers who refused.
"""
from __future__ import annotations

import json
from typing import Any, Dict

import httpx

API_VERSION = "2026-01"

_QUERY = "query { webPixel { id settings } }"
_CREATE = """mutation($s: JSON!) { webPixelCreate(webPixel: {settings: $s}) {
  webPixel { id settings } userErrors { field message code } } }"""
_UPDATE = """mutation($id: ID!, $s: JSON!) { webPixelUpdate(id: $id, webPixel: {settings: $s}) {
  webPixel { id settings } userErrors { field message code } } }"""


async def _gql(client: httpx.AsyncClient, shop: str, token: str, query: str, variables: dict | None = None) -> dict:
    r = await client.post(
        f"https://{shop}/admin/api/{API_VERSION}/graphql.json",
        headers={"X-Shopify-Access-Token": token, "Content-Type": "application/json"},
        json={"query": query, "variables": variables or {}},
    )
    r.raise_for_status()
    return r.json()


async def ensure_pixel(shop: str, token: str) -> Dict[str, Any]:
    """Create the pixel, or update its settings when it already exists. Returns
    {"ok": bool, "action": "created"|"updated"|"unchanged"|"failed", "detail": ...}.
    Never raises."""
    settings = json.dumps({"shop": shop})
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            existing = await _gql(client, shop, token, _QUERY)
            pixel = (existing.get("data") or {}).get("webPixel")
            if pixel and pixel.get("id"):
                current = pixel.get("settings")
                if isinstance(current, str):
                    try:
                        current = json.loads(current)
                    except ValueError:
                        current = None
                if current == {"shop": shop}:
                    return {"ok": True, "action": "unchanged", "detail": pixel["id"]}
                res = await _gql(client, shop, token, _UPDATE, {"id": pixel["id"], "s": settings})
                out = (res.get("data") or {}).get("webPixelUpdate") or {}
                action = "updated"
            else:
                res = await _gql(client, shop, token, _CREATE, {"s": settings})
                out = (res.get("data") or {}).get("webPixelCreate") or {}
                action = "created"
            errors = out.get("userErrors") or res.get("errors")
            if errors:
                # Usually missing write_pixels / read_customer_events: the merchant has not
                # re-approved the app's new scopes yet.
                return {"ok": False, "action": "failed", "detail": errors}
            return {"ok": True, "action": action, "detail": (out.get("webPixel") or {}).get("id")}
    except Exception as e:
        return {"ok": False, "action": "failed", "detail": str(e)[:300]}
