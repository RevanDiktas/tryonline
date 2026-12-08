#!/usr/bin/env python3
"""
Verify that every migration-013 table and column the backend reads or writes exists.
Read-only. Run right after applying 013 (exit code 1 = something is missing):

    cd backend && .venv/bin/python scripts/check_schema.py

Two ways to look, the first one available wins:
  1. information_schema / pg_proc over a direct Postgres connection, when SUPABASE_DB_URL is
     set and psycopg (or psycopg2) is installed. Also checks purge_expired_pipeline_data().
  2. Otherwise PostgREST with the service key: `select <columns> limit 0` per table, which
     fails on a missing table or column and reads no rows. PostgREST does not expose
     information_schema, and the function cannot be checked without calling it.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Everything 013 adds that app/ and scripts/ use. Keep in step with the code.
REQUIRED: dict[str, tuple[str, ...]] = {
    "tryon_sessions": (
        "visitor_id", "product_handle", "shopify_product_id", "source", "device_class", "os", "browser",
        "viewport", "connection_type", "locale", "timezone", "local_hour", "local_weekday",
        "referrer_host", "utm", "is_returning", "consent_analytics", "is_minor",
    ),
    "analytics_events": ("visitor_id", "product_handle"),
    "order_lines": (
        "shop_domain", "brand_id", "order_id", "line_id", "ordered_at", "product_id", "variant_id", "sku",
        "title", "size_bought", "colour", "quantity", "unit_price", "currency", "attribution",
        "attribution_confidence", "session_id", "visitor_id", "user_id", "size_recommended",
        "recommendation_basis", "recommendation_score", "is_bracketed", "bracket_sizes", "country", "city",
        "device_class", "customer_email_hash", "returned_qty", "return_reason", "return_reason_note",
        "returned_at", "days_to_return", "refunded_amount", "updated_at", "customer_id", "source_name",
        "discount_amount", "unit_price_eur", "checkout_token", "return_status", "return_id",
    ),
    "session_body_inputs": (
        "session_id", "shop_domain", "visitor_id", "user_id", "gender", "height_cm", "weight_kg", "age_band",
        "shape", "fit_preference", "estimate", "source",
    ),
    "consent_log": ("shop_domain", "visitor_id", "analytics", "marketing", "preferences", "sale_of_data",
                    "region", "created_at"),
    "interaction_points": ("shop_domain", "session_id", "visitor_id", "product_id", "surface", "kind",
                           "element", "x", "y", "value", "t_ms"),
    "product_attributes": ("shop_domain", "product_id", "handle", "title", "category", "colour",
                           "colour_family", "pattern", "material", "fit", "price", "currency", "sizes",
                           "stock_by_size", "updated_at"),
    "shopper_brand_stats": ("shop_domain", "shopper_key"),
    "checkout_links": ("shop_domain", "checkout_token", "visitor_id", "session_ids", "created_at"),
    "compliance_requests": ("id", "shop_domain", "topic", "request_id", "customer_id", "export", "status",
                            "attempts", "last_error", "payload", "processed_at", "fetched_at",
                            "processing_until", "payload_hash", "created_at"),
    "pipeline_job_runs": ("job", "last_run_at"),
    "brand_actions": ("shop_domain",),
    "brand_signals": ("shop_domain",),
    "model_runs": ("shop_domain",),
}
FUNCTIONS = ("purge_expired_pipeline_data",)


def _missing_error(e: Exception) -> str:
    msg = str(e)
    if "PGRST205" in msg or "does not exist" in msg and "relation" in msg or "Could not find the table" in msg:
        return "table"
    if "PGRST204" in msg or "42703" in msg or "column" in msg.lower():
        return "column"
    return "other"


def missing(client) -> list[str]:
    """PostgREST probe. Returns 'table' or 'table.column' for everything not there."""
    out: list[str] = []
    for table, cols in REQUIRED.items():
        try:
            client.table(table).select(",".join(cols)).limit(0).execute()
            continue
        except Exception as e:
            kind = _missing_error(e)
            if kind == "table":
                out.append(table)
                continue
            if kind == "other":
                out.append(f"{table} (probe failed: {str(e)[:80]})")
                continue
        for col in cols:  # find which columns
            try:
                client.table(table).select(col).limit(0).execute()
            except Exception as e:
                out.append(f"{table}.{col}" if _missing_error(e) == "column" else f"{table}.{col} (?)")
    return out


def missing_via_information_schema(db_url: str) -> list[str]:
    try:
        import psycopg  # type: ignore
        conn = psycopg.connect(db_url)
    except ImportError:
        import psycopg2  # type: ignore
        conn = psycopg2.connect(db_url)
    out: list[str] = []
    with conn:
        cur = conn.cursor()
        cur.execute("SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'public'")
        have: dict[str, set] = {}
        for t, c in cur.fetchall():
            have.setdefault(t, set()).add(c)
        for table, cols in REQUIRED.items():
            if table not in have:
                out.append(table)
                continue
            out += [f"{table}.{c}" for c in cols if c not in have[table]]
        for fn in FUNCTIONS:
            cur.execute("SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                        "WHERE n.nspname = 'public' AND p.proname = %s", (fn,))
            if not cur.fetchone():
                out.append(f"function {fn}()")
    return out


def main() -> int:
    db_url = os.getenv("SUPABASE_DB_URL", "").strip()
    gone: list[str]
    if db_url:
        try:
            gone = missing_via_information_schema(db_url)
            how = "information_schema"
        except ImportError:
            db_url = ""
    if not db_url:
        from app.services.supabase import get_supabase_client
        gone = missing(get_supabase_client())
        how = "PostgREST probe (function not checked)"
    if gone:
        print(f"MISSING ({how}): " + ", ".join(gone))
        return 1
    print(f"schema OK ({how}): {sum(len(c) for c in REQUIRED.values())} columns in {len(REQUIRED)} tables")
    return 0


if __name__ == "__main__":
    sys.exit(main())
