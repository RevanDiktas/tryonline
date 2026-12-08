#!/usr/bin/env python3
"""
Shopify products -> product_attributes (category, colour family, pattern, material, fit,
sizes, stock per size, price), so behaviour and returns can be read as style, and order lines
(which carry only the numeric product id) join to widget sessions keyed by handle.

    cd backend && SSL_CERT_FILE=/etc/ssl/cert.pem .venv/bin/python scripts/sync_product_attributes.py \
        --shop la-fam-ams.myshopify.com            # dry run: prints the report, writes nothing
        ... --write                                 # upsert into product_attributes

Source: the Admin API when the app has read_products (with inventory counts), else the online
store's public /products.json (same products, no stock counts). Keyword rules below, English
and Dutch/French/German/Spanish/Italian words; anything unmatched stays NULL rather than
guessed.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from typing import Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.collection.attribution import (  # noqa: E402
    canonical_size, colour_family, is_colour_option_name, is_size_option_name, is_size_token,
)

# First match wins, so the specific families come before the broad ones.
CATEGORY_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("footwear", ("shoe", "shoes", "sneaker", "sneakers", "boot", "boots", "sandal", "sandals", "slipper", "loafer",
                  "schoen", "schoenen", "laars", "chaussure", "schuh")),
    ("accessories", ("cap", "hat", "beanie", "bag", "tote", "scarf", "socks", "sock", "belt", "sunglasses", "wallet",
                     "bucket hat", "muts", "pet", "tas", "sjaal", "sokken", "riem", "keychain", "jewelry", "necklace", "totebag", "ring", "bracelet",
                     "carabiner", "earring", "earrings", "armband", "ketting")),
    ("dresses", ("dress", "dresses", "jurk", "robe", "kleid", "vestido", "jumpsuit", "playsuit")),
    ("outerwear", ("jacket", "coat", "parka", "puffer", "blazer", "gilet", "windbreaker", "bomber", "trench",
                   "jas", "jasje", "veste", "manteau", "jacke", "mantel", "chaqueta", "giacca", "body warmer",
                   "bodywarmer")),
    ("knitwear", ("knitwear", "sweater", "jumper", "cardigan", "pullover", "trui", "spencer", "pull", "strick",
                  "maglione")),
    ("bottoms", ("jeans", "pants", "trousers", "shorts", "skirt", "joggers", "jogger", "sweatpants",
                 "leggings", "chino", "chinos", "broek", "rok", "pantalon", "hose", "falda", "gonna", "denim")),
    ("tops", ("t-shirt", "tshirt", "tee", "shirt", "top", "longsleeve", "long sleeve", "polo", "blouse", "tank",
              "hoodie", "sweatshirt", "crewneck", "crew", "overhemd", "shirtje", "chemise", "hemd", "camiseta",
              "jersey", "zipper", "zip hoodie")),
    # "knit" describes how, not what: knit joggers are bottoms, a knit hoodie a top, so the
    # bare adjective only decides when no garment noun did.
    ("knitwear", ("knit", "knitted", "gebreid", "tricot")),
]
PATTERN_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("stripe", ("striped", "stripe", "stripes", "gestreept", "streep", "rayé", "raye", "gestreift", "rayas", "righe")),
    ("check", ("check", "checked", "plaid", "tartan", "gingham", "houndstooth", "geruit", "ruit", "carreaux", "kariert")),
    ("dot", ("dot", "dots", "polka", "stip", "stippen", "pois", "punkte", "lunares")),
    ("logo", ("logo", "monogram")),
    ("print", ("print", "printed", "graphic", "floral", "camo", "leopard", "tie-dye", "tie dye", "paisley", "bloemen")),
    ("solid", ("solid", "plain", "effen", "uni", "basic")),
]
MATERIAL_WORDS = {
    "cotton": "cotton", "katoen": "cotton", "coton": "cotton", "baumwolle": "cotton", "algodón": "cotton",
    "wool": "wool", "wol": "wool", "laine": "wool", "wolle": "wool", "merino": "wool", "cashmere": "cashmere",
    "linen": "linen", "linnen": "linen", "lin": "linen", "leinen": "linen",
    "denim": "denim", "leather": "leather", "leer": "leather", "cuir": "leather", "leder": "leather",
    "polyester": "polyester", "nylon": "nylon", "polyamide": "nylon", "silk": "silk", "zijde": "silk", "soie": "silk",
    "viscose": "viscose", "rayon": "viscose", "modal": "viscose", "fleece": "fleece", "elastane": "elastane",
    "spandex": "elastane", "acrylic": "acrylic", "acryl": "acrylic", "corduroy": "corduroy", "ribcord": "corduroy",
}
FIT_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("oversized", ("oversized", "oversize", "boxy")),
    ("relaxed", ("relaxed", "loose", "wide", "baggy", "wijd", "ruim")),
    ("slim", ("slim", "skinny", "fitted", "tight", "nauwsluitend")),
    ("regular", ("regular", "straight", "classic fit")),
]


def _text(p: dict) -> str:
    tags = p.get("tags")
    tags = ", ".join(tags) if isinstance(tags, list) else str(tags or "")
    body = re.sub(r"<[^>]+>", " ", str(p.get("body_html") or ""))
    return " ".join([str(p.get("title") or ""), str(p.get("product_type") or ""), tags, body]).lower()


def _match(rules, *texts: str) -> Optional[str]:
    for text in texts:
        for value, words in rules:
            for w in words:
                # whole word, plural allowed ("caps", "hoodies", "longsleeves")
                if re.search(r"(?<![\w])" + re.escape(w) + r"s?(?![\w])", text):
                    return value
    return None


def classify(p: dict) -> dict:
    """One product (Admin or storefront JSON) -> product_attributes columns (minus shop)."""
    title = str(p.get("title") or "").lower()
    ptype = str(p.get("product_type") or "").lower()
    text = _text(p)
    options = p.get("options") or []
    size_pos = colour_pos = None
    for o in options:
        name = o.get("name") if isinstance(o, dict) else None
        pos = (o.get("position") if isinstance(o, dict) else None) or (options.index(o) + 1)
        if size_pos is None and is_size_option_name(name):
            size_pos = pos
        elif colour_pos is None and is_colour_option_name(name):
            colour_pos = pos
    variants = p.get("variants") or []
    if size_pos is None:
        for i in (1, 2, 3):
            vals = [v.get(f"option{i}") for v in variants if v.get(f"option{i}")]
            if vals and all(is_size_token(x) for x in vals):
                size_pos = i
                break
    sizes: list[str] = []
    stock: dict[str, int] = {}
    has_stock = any("inventory_quantity" in v for v in variants)
    for v in variants:
        s = canonical_size(v.get(f"option{size_pos}")) if size_pos else None
        if s and s not in sizes:
            sizes.append(s)
        if s and has_stock:
            stock[s.lower()] = stock.get(s.lower(), 0) + max(int(v.get("inventory_quantity") or 0), 0)
    colours = sorted({str(v.get(f"option{colour_pos}")).strip() for v in variants if colour_pos and v.get(f"option{colour_pos}")})
    colour = colours[0] if len(colours) == 1 else None
    fam = colour_family(colour) if colour else (None if len(colours) > 1 else colour_family(title))
    prices = [float(v["price"]) for v in variants if v.get("price") not in (None, "")]
    found_materials = sorted({m for w, m in MATERIAL_WORDS.items() if re.search(r"(?<![\w])" + re.escape(w) + r"(?![\w])", text)})
    return {
        "product_id": str(p.get("id")),
        "handle": p.get("handle"),
        "title": p.get("title"),
        "category": _match(CATEGORY_RULES, ptype, title, text),
        "colour": colour,
        "colour_family": fam,
        "pattern": _match(PATTERN_RULES, title, text),
        "material": ",".join(found_materials) or None,
        "fit": _match(FIT_RULES, title, text),
        "price": min(prices) if prices else None,
        "sizes": sizes or None,
        "stock_by_size": stock or None,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--shop", default="la-fam-ams.myshopify.com")
    ap.add_argument("--write", action="store_true", help="upsert into product_attributes (default: dry run)")
    ap.add_argument("--show", type=int, default=10, help="sample rows to print")
    args = ap.parse_args()

    from app.services.supabase import get_supabase_client
    from app.services.collection.shopify_admin import AdminClient, brand_token, storefront_products

    sb = get_supabase_client()
    token = brand_token(sb, args.shop)
    currency = None
    source = "storefront"
    products: list[dict] = []
    if token:
        admin = AdminClient(args.shop, token)
        scopes = admin.scopes()
        try:
            currency = (admin.get("shop.json").get("shop") or {}).get("currency")
        except Exception:
            pass
        if "read_products" in scopes or "write_products" in scopes:
            products = list(admin.paginate("products.json", "products", limit=250))
            source = "admin"
        else:
            print(f"token scopes {sorted(scopes)}: no read_products, using the public storefront (no stock counts)")
    if not products:
        products = list(storefront_products(args.shop))

    now = datetime.now(timezone.utc).isoformat()
    rows = [classify(p) | {"shop_domain": args.shop, "currency": currency, "updated_at": now} for p in products]
    print(f"{args.shop}: {len(rows)} products from {source}")
    for col in ("category", "colour_family", "pattern", "material", "fit"):
        c = Counter(r[col] or "(none)" for r in rows)
        print(f"  {col:14s} " + ", ".join(f"{k} {v}" for k, v in c.most_common(12)))
    print(f"  sizes known    {sum(1 for r in rows if r['sizes'])}/{len(rows)}; stock known {sum(1 for r in rows if r['stock_by_size'])}")
    for r in rows[: args.show]:
        print(f"  - {r['product_id']} {r['handle']}: {r['category']} / {r['colour_family']} / {r['pattern']} / "
              f"{r['material']} / {r['fit']} sizes={r['sizes']}")
    if not args.write:
        print("dry run: nothing written (use --write)")
        return 0
    for i in range(0, len(rows), 200):
        sb.table("product_attributes").upsert(rows[i:i + 200], on_conflict="shop_domain,product_id").execute()
    print(f"upserted {len(rows)} rows into product_attributes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
