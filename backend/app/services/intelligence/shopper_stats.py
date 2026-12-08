"""shopper_brand_stats rows: one shopper's history inside ONE brand (never across brands,
never used to price anything for the shopper)."""
from __future__ import annotations

from collections import Counter, defaultdict

from app.services.intelligence.data import Dataset, SIZE_REASONS
from app.services.intelligence.signals.base import returned


def shopper_key(line: dict) -> str | None:
    if line.get("visitor_id"):
        return str(line["visitor_id"])
    if line.get("user_id"):
        return f"u:{line['user_id']}"
    if line.get("customer_email_hash"):
        return f"e:{line['customer_email_hash']}"
    return None


def compute(ds: Dataset) -> list[dict]:
    by = defaultdict(list)
    for l in ds.web_lines:
        k = shopper_key(l)
        if k:
            by[k].append(l)
    rows = []
    for k, ls in by.items():
        orders = {l["order_id"] for l in ls}
        bracketed = {l["order_id"] for l in ls if l.get("is_bracketed")}
        aff = {}
        for attr in ("colour_family", "pattern", "category"):
            c = Counter((ds.products.get(l["product_id"]) or {}).get(attr) for l in ls)
            c.pop(None, None)
            tot = sum(c.values())
            if tot:
                aff[attr] = {v: round(n / tot, 3) for v, n in c.most_common(5)}
        times = [l["ordered_at"] for l in ls if l.get("ordered_at")]
        rows.append({
            "shop_domain": ds.shop, "shopper_key": k, "orders": len(orders), "lines": len(ls),
            "lines_returned": sum(returned(l) for l in ls),
            "size_returns": sum(1 for l in ls if returned(l) and l.get("return_reason") in SIZE_REASONS),
            "bracketed_orders": len(bracketed), "style_affinity": aff,
            "first_order_at": min(times).isoformat() if times else None,
            "last_order_at": max(times).isoformat() if times else None,
        })
    return rows
