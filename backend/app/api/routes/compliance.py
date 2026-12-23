"""
Merchant access to Shopify customers/data_request exports (review 2026-12-05, #15).

GET /api/brand/compliance-exports returns the caller's store's finished exports that have not
been fetched yet and marks them fetched; the retention function clears an export once
fetched or after 30 days. Exports hold pseudonymous pipeline rows only (no IP, user agent or
raw email). Brand-scoped, owners only (get_brand_owner_shop).
"""
from fastapi import APIRouter, Depends

from app.api.deps import get_brand_owner_shop
from app.services.supabase import supabase_service

router = APIRouter()


@router.get("/compliance-exports")
async def compliance_exports(shop: str = Depends(get_brand_owner_shop)):
    rows = supabase_service.take_compliance_exports(shop)
    return {"exports": [
        {"id": r["id"], "request_id": r.get("request_id"), "customer_id": r.get("customer_id"),
         "requested_at": r.get("created_at"), "processed_at": r.get("processed_at"), "data": r.get("export")}
        for r in rows
    ]}


health_router = APIRouter()


@health_router.get("/health/compliance")
async def compliance_health():
    """Open / failed compliance requests (counts only). 'degraded' while any is failed: the
    [COMPLIANCE-ALERT] log lines say which."""
    try:
        counts = supabase_service.compliance_counts()
    except Exception as e:
        return {"status": "unknown", "error": str(e)[:200]}
    return {"status": "degraded" if counts.get("failed") or counts.get("gave_up") else "ok", **counts}
