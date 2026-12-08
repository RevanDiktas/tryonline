"""
Read-only Shopify Admin REST access for the pipeline scripts (sync_product_attributes,
backfill_order_lines). GET only; paginates with the Link header. The brand's token comes from
brands.shopify_access_token. Each script checks the token's scopes first and degrades instead
of failing when one is missing (contract amendment 12).
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Iterator, Optional

API_VERSION = "2024-10"
_LINK_NEXT = re.compile(r'<([^>]+)>;\s*rel="next"')


class AdminClient:
    def __init__(self, shop: str, token: str, api_version: str = API_VERSION):
        self.shop = shop
        self.token = token
        self.base = f"https://{shop}/admin/api/{api_version}"

    def _get(self, url: str) -> tuple[dict, Optional[str]]:
        for attempt in range(5):
            req = urllib.request.Request(url, headers={"X-Shopify-Access-Token": self.token, "Accept": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    body = json.load(resp)
                    m = _LINK_NEXT.search(resp.headers.get("Link") or "")
                    return body, (m.group(1) if m else None)
            except urllib.error.HTTPError as e:
                if e.code == 429 or e.code >= 500:
                    time.sleep(float(e.headers.get("Retry-After") or 2) * (attempt + 1))
                    continue
                raise
        raise RuntimeError(f"Shopify kept refusing {url}")

    def get(self, path: str, **params) -> dict:
        q = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        return self._get(f"{self.base}/{path}" + (f"?{q}" if q else ""))[0]

    def paginate(self, path: str, key: str, **params) -> Iterator[dict]:
        q = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        url: Optional[str] = f"{self.base}/{path}" + (f"?{q}" if q else "")
        while url:
            body, url = self._get(url)
            yield from body.get(key) or []

    def scopes(self) -> set[str]:
        url = f"https://{self.shop}/admin/oauth/access_scopes.json"
        body, _ = self._get(url)
        return {s.get("handle") for s in body.get("access_scopes") or []}


def _storefront_page(url: str, tries: int = 6) -> list:
    """One /products.json page. httpx, not urllib: Shopify's storefront answers urllib's
    requests with 429 even when unthrottled (seen 2026-12-08 on La Fam; httpx and curl get
    200). Real 429s are waited out (Retry-After)."""
    import httpx
    for attempt in range(tries):
        try:
            r = httpx.get(url, headers={"Accept": "application/json", "User-Agent": "tryon-pipeline-sync"},
                          timeout=60, follow_redirects=True)
        except httpx.TransportError as e:  # connection reset / timeout: retry
            if attempt == tries - 1:
                raise
            print(f"storefront connection error ({e}), retrying")
            time.sleep(min(30, 2 * 2 ** attempt))
            continue
        if r.status_code == 429 and attempt < tries - 1:
            wait = float(r.headers.get("Retry-After") or 0) or min(60, 5 * 2 ** attempt)
            print(f"storefront rate limited, waiting {wait:.0f}s")
            time.sleep(wait)
            continue
        r.raise_for_status()
        return (r.json() or {}).get("products") or []
    return []


def storefront_products(shop: str, max_pages: int = 40) -> Iterator[dict]:
    """The online store's public /products.json (no token, no inventory counts). Used when
    the app has no read_products scope."""
    for page in range(1, max_pages + 1):
        url = f"https://{shop}/products.json?limit=250&page={page}"
        products = _storefront_page(url)
        if not products:
            return
        yield from products


def brand_token(supabase_client, shop: str) -> Optional[str]:
    r = supabase_client.table("brands").select("shopify_access_token").eq("shopify_domain", shop).limit(1).execute()
    return (r.data[0].get("shopify_access_token") if r.data else None) or None
