"""
What the intelligence layer needs from the database (migration 013), for scripts/check_schema.py
and for degrading cleanly when a part of 013 is missing.

REQUIRED_COLUMNS   every column the engine reads or writes, per table. check_schema.py should
                   fail the deploy when one is missing.
OPTIONAL_COLUMNS   round-2 columns of 013; the store falls back without them (snooze in the
                   payload, verdict / low bound in the outcome notes).
REQUIRED_UNIQUE    on_conflict targets used by upserts; without action_outcomes (action_id, metric)
                   the store replaces the row by delete + insert instead.
"""
from __future__ import annotations

import threading

REQUIRED_COLUMNS: dict[str, list[str]] = {
    "order_lines": [
        "shop_domain", "order_id", "line_id", "ordered_at", "product_id", "variant_id", "title", "size_bought",
        "quantity", "unit_price", "unit_price_eur", "currency", "source_name", "attribution",
        "attribution_confidence", "session_id", "visitor_id", "user_id", "size_recommended", "is_bracketed",
        "bracket_sizes", "country", "device_class", "customer_email_hash", "returned_qty", "return_reason",
        "returned_at", "days_to_return"],
    "session_body_inputs": ["session_id", "shop_domain", "visitor_id", "gender", "height_cm", "weight_kg",
                            "age_band", "shape", "fit_preference", "source", "created_at"],
    "product_attributes": ["shop_domain", "product_id", "handle", "title", "category", "colour_family", "pattern",
                           "price", "currency", "sizes", "stock_by_size"],
    "interaction_points": ["shop_domain", "session_id", "product_id", "surface", "kind", "element", "value",
                           "created_at"],
    "tryon_sessions": ["id", "shop_domain", "created_at", "visitor_id", "product_handle", "shopify_product_id",
                       "source", "device_class", "os", "browser", "size_recommended", "size_selected", "action",
                       "consent_analytics"],
    "analytics_events": ["id", "event_type", "session_id", "user_id", "product_id", "variant_id", "user_agent",
                         "event_data", "created_at", "country", "city", "shop_domain"],
    "shopper_brand_stats": ["shop_domain", "shopper_key", "orders", "lines", "lines_returned", "size_returns",
                            "bracketed_orders", "style_affinity", "first_order_at", "last_order_at"],
    "brand_signals": ["id", "shop_domain", "run_id", "kind", "subject_type", "subject_id", "metrics", "evidence_n",
                      "confidence", "window_start", "window_end", "created_at"],
    "brand_actions": ["id", "shop_domain", "signal_id", "dedupe_key", "action_type", "title", "rationale", "payload",
                      "impact_eur", "impact_basis", "confidence", "priority", "autonomy_level", "status", "decided_by",
                      "decided_at", "dismiss_reason", "executed_at", "created_at", "updated_at", "snoozed_until"],
    "action_outcomes": ["id", "action_id", "measured_at", "metric", "baseline", "observed", "delta", "realised_eur",
                        "n", "notes", "verdict", "realised_eur_low"],
    "model_runs": ["id", "shop_domain", "model", "trained_at", "n_train", "n_valid", "metrics", "beats_baseline",
                   "promoted", "params", "feature_names"],
    "brands": ["id", "shopify_domain"],
    "brand_size_charts": ["id", "brand_id", "category", "size_chart", "is_active"],
}

OPTIONAL_COLUMNS: dict[str, list[str]] = {
    "brand_actions": ["snoozed_until"],
    "action_outcomes": ["verdict", "realised_eur_low"],
}

REQUIRED_UNIQUE: dict[str, list[str]] = {
    "brand_actions": ["shop_domain,dedupe_key"],
    "action_outcomes": ["action_id,metric"],
    "shopper_brand_stats": ["shop_domain,shopper_key"],
}

_cache: dict = {}
_lock = threading.Lock()


def _missing_column(exc: Exception) -> bool:
    s = str(exc)
    return "42703" in s or "PGRST204" in s or ("column" in s and "does not exist" in s)


def _client_cache(client) -> dict:
    """The probe cache lives ON the client object (keyed by id() it could outlive a client and
    answer for a new one that reused its id)."""
    c = getattr(client, "_tryon_column_cache", None)
    if c is None:
        c = {}
        try:
            setattr(client, "_tryon_column_cache", c)
        except Exception:
            c = _cache.setdefault(id(client), {})
    return c


def has_column(client, table: str, column: str) -> bool:
    """Does `table.column` exist? Probed once per client and cached. A missing TABLE is not
    answered here (the caller's own query reports it)."""
    cache = _client_cache(client)
    key = (table, column)
    with _lock:
        if key in cache:
            return cache[key]
    try:
        client.table(table).select(column).limit(1).execute()
        ok = True
    except Exception as exc:
        if not _missing_column(exc):
            raise
        ok = False
    with _lock:
        cache[key] = ok
    return ok


def present(client, table: str, columns: list[str]) -> list[str]:
    """`columns` minus the OPTIONAL ones this database does not have."""
    opt = set(OPTIONAL_COLUMNS.get(table, []))
    return [c for c in columns if c not in opt or has_column(client, table, c)]
