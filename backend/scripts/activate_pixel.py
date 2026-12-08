"""Activate the TryOn checkout pixel on stores that installed before it existed.

    python scripts/activate_pixel.py --shop la-fam-ams.myshopify.com [--write]

Dry run by default: shows the token's scopes and whether the pixel exists. --write creates
or updates it. Needs write_pixels + read_customer_events, i.e. the merchant re-approved the
app after those scopes were added (2026-12-05).
"""
import argparse
import asyncio
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.collection.pixel import API_VERSION, ensure_pixel  # noqa: E402
from app.services.supabase import supabase_service  # noqa: E402


def scopes(shop: str, token: str) -> list[str]:
    req = urllib.request.Request(f"https://{shop}/admin/oauth/access_scopes.json",
                                 headers={"X-Shopify-Access-Token": token})
    with urllib.request.urlopen(req, timeout=30) as r:
        return sorted(s["handle"] for s in json.load(r)["access_scopes"])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--shop", required=True)
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    brand = supabase_service.get_brand_by_shopify_domain(a.shop)
    token = (brand or {}).get("shopify_access_token")
    if not token:
        sys.exit(f"no access token for {a.shop}")
    have = scopes(a.shop, token)
    missing = [s for s in ("write_pixels", "read_customer_events") if s not in have]
    print(f"shop={a.shop} api={API_VERSION} scopes={have}")
    if missing:
        sys.exit(f"missing scopes {missing}: the merchant must re-approve the app first")
    if not a.write:
        print("dry run: pass --write to create/update the pixel")
        return
    print(asyncio.run(ensure_pixel(a.shop, token)))


if __name__ == "__main__":
    main()
