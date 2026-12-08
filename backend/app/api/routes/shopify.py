"""
Shopify OAuth and embedded app session.
- GET /api/shopify/auth?shop=... → redirect to Shopify authorize
- GET /api/shopify/auth/callback → exchange code, upsert brand, redirect to frontend /app
- GET /api/shopify/session?shop=... → 200 if we have a token for shop, 401 otherwise
"""
import hashlib
import hmac as hmacc
import secrets
import re
from urllib.parse import urlencode, parse_qsl

from pydantic import BaseModel
from fastapi import APIRouter, Query, Request, Response, HTTPException
from fastapi.responses import RedirectResponse, JSONResponse

from app.config import get_settings
from app.services.supabase import SupabaseService

router = APIRouter()
settings = get_settings()
supabase = SupabaseService()

# Shop hostname: xxx.myshopify.com
SHOP_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9\-]*\.myshopify\.com$")
SHOPIFY_AUTH_SCOPE = "read_orders"  # Match shopify.app.toml
STATE_COOKIE = "shopify_oauth_state"


def _pilot_shop_domains() -> set[str]:
    raw = (settings.shopify_pilot_shops or "").strip()
    return {s.strip().lower() for s in raw.split(",") if s.strip()}


def _lafam_shop_domains() -> set[str]:
    raw = (settings.shopify_lafam_shops or "").strip()
    return {s.strip().lower() for s in raw.split(",") if s.strip()}


def _oauth_creds_for_shop(shop: str) -> tuple[str, str] | None:
    """
    Return (client_id, client_secret) for OAuth authorize, token exchange, and callback HMAC.
    la fam shops use SHOPIFY_CLIENT_ID_LAFAM / SECRET; pilot-listed shops use
    SHOPIFY_CLIENT_ID_PILOT / SECRET; all others use primary.
    """
    shop = shop.strip().lower()
    if shop in _lafam_shop_domains():
        cid = (settings.shopify_client_id_lafam or "").strip()
        csec = (settings.shopify_client_secret_lafam or "").strip()
        if cid and csec:
            return cid, csec
        return None
    if shop in _pilot_shop_domains():
        cid = (settings.shopify_client_id_pilot or "").strip()
        csec = (settings.shopify_client_secret_pilot or "").strip()
        if cid and csec:
            return cid, csec
        return None
    cid = (settings.shopify_client_id or "").strip()
    csec = (settings.shopify_client_secret or "").strip()
    if cid and csec:
        return cid, csec
    return None


def _frontend_app_url_for_shop(shop: str | None) -> str:
    """
    Return the frontend domain to redirect to after OAuth. la fam shops and pilot shops both land
    on the pilot frontend (tryon.global); all others land on the App Store submission frontend
    (app.tryon.global). Falls back to primary if the relevant override is unset.
    """
    s = (shop or "").strip().lower()
    if s and s in _lafam_shop_domains():
        lafam = (settings.frontend_app_url_lafam or settings.frontend_app_url_pilot or "").strip()
        if lafam:
            return lafam.rstrip("/")
    if s and s in _pilot_shop_domains():
        pilot = (settings.frontend_app_url_pilot or "").strip()
        if pilot:
            return pilot.rstrip("/")
    return settings.frontend_app_url.rstrip("/")


def _verify_hmac(params: dict, secret: str, received_hmac: str) -> bool:
    """Verify Shopify HMAC: params (without hmac) sorted, joined, HMAC-SHA256 with secret."""
    if not secret or not received_hmac:
        return False
    filtered = {k: v for k, v in params.items() if k != "hmac"}
    message = "&".join(f"{k}={v}" for k, v in sorted(filtered.items()))
    expected = hmacc.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()
    return hmacc.compare_digest(expected, received_hmac)


@router.get("")
async def shopify_router_ping():
    """Confirm Shopify router is mounted (GET /api/shopify)."""
    return {"status": "ok", "message": "Shopify OAuth routes are available. Use GET /api/shopify/auth?shop=xxx.myshopify.com to start install."}


@router.get("/auth")
async def shopify_auth(
    request: Request,
    response: Response,
    shop: str = Query(..., description="Shop myshopify domain"),
):
    """Redirect to Shopify OAuth authorize. Call this when embedded app has no session."""
    shop = shop.strip().lower()
    if not SHOP_PATTERN.match(shop):
        return {"error": "Invalid shop hostname"}
    creds = _oauth_creds_for_shop(shop)
    if not creds:
        return {"error": "Shopify OAuth not configured for this shop"}
    client_id, _client_secret = creds
    state = secrets.token_urlsafe(32)
    base = (settings.backend_public_url or str(request.base_url)).rstrip("/")
    redirect_uri = f"{base}/api/shopify/auth/callback"
    params = {
        "client_id": client_id,
        "scope": SHOPIFY_AUTH_SCOPE,
        "redirect_uri": redirect_uri,
        "state": state,
    }
    auth_url = f"https://{shop}/admin/oauth/authorize?{urlencode(params)}"
    resp = RedirectResponse(url=auth_url, status_code=302)
    # SameSite=None; Secure so the cookie is sent when Shopify redirects back (cross-site)
    resp.set_cookie(
        STATE_COOKIE,
        state,
        max_age=600,
        httponly=True,
        samesite="none",
        secure=True,
    )
    return resp


@router.get("/auth/callback")
async def shopify_auth_callback(
    request: Request,
    response: Response,
    code: str = Query(None),
    shop: str = Query(None),
    hmac: str = Query(None),
    state: str = Query(None),
):
    """Exchange code for access token, upsert brand, redirect to frontend /app."""
    print(f"[Shopify callback] hit: shop={shop!r} code={'yes' if code else 'no'} state_cookie={'yes' if request.cookies.get(STATE_COOKIE) else 'no'}")
    if not code or not shop or not hmac or not state:
        return RedirectResponse(
            url=f"{_frontend_app_url_for_shop(shop)}/app?error=missing_params",
            status_code=302,
        )
    shop = shop.strip().lower()
    if not SHOP_PATTERN.match(shop):
        return RedirectResponse(
            url=f"{_frontend_app_url_for_shop(shop)}/app?error=invalid_shop",
            status_code=302,
        )
    # State cookie is set when WE redirect to OAuth (embedded app flow). When the user
    # uses the custom INSTALL LINK, they never hit /auth, so we never set the cookie.
    # In that case we rely on HMAC (proves Shopify sent the request). If cookie is
    # present, verify it; if missing (install link flow), skip state check.
    state_cookie = request.cookies.get(STATE_COOKIE)
    if state_cookie and not secrets.compare_digest(state_cookie, state):
        return RedirectResponse(
            url=f"{_frontend_app_url_for_shop(shop)}/app?error=invalid_state",
            status_code=302,
        )
    # Build param map for HMAC (all query params)
    q = dict(parse_qsl(str(request.url.query)))
    creds = _oauth_creds_for_shop(shop)
    if not creds:
        return RedirectResponse(
            url=f"{_frontend_app_url_for_shop(shop)}/app?error=oauth_not_configured",
            status_code=302,
        )
    _cid, client_secret = creds
    if not _verify_hmac(q, client_secret, hmac):
        return RedirectResponse(
            url=f"{_frontend_app_url_for_shop(shop)}/app?error=hmac_failed",
            status_code=302,
        )
    import httpx
    token_url = f"https://{shop}/admin/oauth/access_token"
    payload = {
        "client_id": creds[0],
        "client_secret": client_secret,
        "code": code,
    }
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            r = await client.post(token_url, data=payload)
    except Exception as e:
        print(f"[Shopify callback] token exchange network error: {e}")
        return RedirectResponse(
            url=f"{_frontend_app_url_for_shop(shop)}/app?error=token_exchange",
            status_code=302,
        )
    if r.status_code != 200:
        print(f"[Shopify callback] token exchange HTTP {r.status_code}: {r.text[:800]}")
        return RedirectResponse(
            url=f"{_frontend_app_url_for_shop(shop)}/app?error=token_exchange",
            status_code=302,
        )
    data = r.json()
    access_token = data.get("access_token")
    if not access_token:
        return RedirectResponse(
            url=f"{_frontend_app_url_for_shop(shop)}/app?error=no_token",
            status_code=302,
        )
    brand_id = supabase.upsert_brand_for_shop(shop, access_token)
    if not brand_id:
        print(f"[Shopify callback] db_failed: shop={shop!r}")
        return RedirectResponse(
            url=f"{_frontend_app_url_for_shop(shop)}/app?error=db_failed",
            status_code=302,
        )
    print(f"[Shopify callback] brand created: shop={shop!r} brand_id={brand_id}")
    await _activate_pixel(shop, access_token)
    app_url = f"{_frontend_app_url_for_shop(shop)}/app?shop={shop}"
    resp = RedirectResponse(url=app_url, status_code=302)
    resp.delete_cookie(STATE_COOKIE, samesite="none", secure=True)
    return resp


async def _activate_pixel(shop: str, access_token: str) -> None:
    """Turn on the checkout pixel (attribution for buy-it-now / Shop Pay). Best effort: an
    install never fails on it; scripts/activate_pixel.py retries later."""
    from app.services.collection.pixel import ensure_pixel
    result = await ensure_pixel(shop, access_token)
    print(f"[Shopify install] checkout pixel shop={shop!r} {result['action']}: {str(result['detail'])[:200]}")


class CompleteInstallBody(BaseModel):
    code: str
    shop: str
    hmac: str
    state: str


@router.post("/complete-install")
async def shopify_complete_install(body: CompleteInstallBody):
    """
    Fallback when redirect to callback is blocked: frontend lands on /app?code=... and calls this
    with the OAuth params. We exchange code and create brand, return { ok: true } or { error }.
    """
    import httpx
    shop = body.shop.strip().lower()
    if not SHOP_PATTERN.match(shop):
        return JSONResponse(content={"ok": False, "error": "invalid_shop"}, status_code=400)
    creds = _oauth_creds_for_shop(shop)
    if not creds:
        return JSONResponse(content={"ok": False, "error": "oauth_not_configured"}, status_code=400)
    client_id, client_secret = creds
    params = {"code": body.code, "shop": body.shop, "hmac": body.hmac, "state": body.state}
    if not _verify_hmac(params, client_secret, body.hmac):
        return JSONResponse(content={"ok": False, "error": "hmac_failed"}, status_code=400)
    token_url = f"https://{shop}/admin/oauth/access_token"
    payload = {
        "client_id": client_id,
        "client_secret": client_secret,
        "code": body.code,
    }
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            r = await client.post(token_url, data=payload)
    except Exception as e:
        print(f"[Shopify complete-install] network error: {e}")
        return JSONResponse(content={"ok": False, "error": "token_exchange"}, status_code=400)
    if r.status_code != 200:
        print(f"[Shopify complete-install] token exchange failed: {r.status_code} {r.text[:800]}")
        return JSONResponse(content={"ok": False, "error": "token_exchange"}, status_code=400)
    data = r.json()
    access_token = data.get("access_token")
    if not access_token:
        return JSONResponse(content={"ok": False, "error": "no_token"}, status_code=400)
    brand_id = supabase.upsert_brand_for_shop(shop, access_token)
    if not brand_id:
        print(f"[Shopify complete-install] db_failed: shop={shop!r}")
        return JSONResponse(content={"ok": False, "error": "db_failed"}, status_code=500)
    print(f"[Shopify complete-install] brand created: shop={shop!r} brand_id={brand_id}")
    await _activate_pixel(shop, access_token)
    return {"ok": True, "shop": shop}


@router.get("/session")
async def shopify_session(shop: str = Query(..., description="Shop myshopify domain")):
    """Return 200 if we have a stored session (access token) for this shop, 401 otherwise."""
    if not shop or not shop.strip():
        return JSONResponse(content={"ok": False, "reason": "missing_shop"}, status_code=401)
    try:
        if supabase.has_shopify_session(shop.strip()):
            return {"ok": True}
    except Exception as e:
        print(f"[shopify/session] error checking session: {e}")
        return JSONResponse(content={"ok": False, "reason": "internal_error"}, status_code=500)
    return JSONResponse(content={"ok": False, "reason": "no_session"}, status_code=401)


# ============================================
# GDPR Mandatory Webhooks
# Shopify requires these for App Store submission.
# ============================================

# Older per-topic URLs. No app subscribes to them any more (every toml points compliance
# topics at /api/webhooks/shopify/compliance), but they stay reachable, so they run the same
# handler: the full cascade, a compliance record, and never a raw email in the logs.
# (Until 2026-12-05 they printed the customer's email and deleted by a column that does not
# exist, metadata->>customer_email.)

async def _legacy_compliance(request: Request, topic: str):
    import json
    from app.api.deps import verify_shopify_webhook
    from app.api.routes.webhooks import _handle_compliance, _shop_of
    body_bytes = await request.body()
    if not verify_shopify_webhook(body_bytes, request.headers.get("X-Shopify-Hmac-Sha256")):
        raise HTTPException(status_code=401, detail="Invalid HMAC")
    try:
        payload = json.loads(body_bytes) if body_bytes else {}
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON")
    shop = _shop_of(request, payload)
    task = _handle_compliance(topic, payload, shop)  # recorded now, processed after the response
    if topic == "shop/redact" and shop:
        try:
            supabase.clear_shopify_tokens_matching_shop_domain(shop)
        except Exception as e:
            print(f"[GDPR] shop/redact token clear error shop={shop}: {e}")
    return JSONResponse({"ok": True}, background=task)


@router.post("/webhooks/customers/data_request")
async def gdpr_customers_data_request(request: Request):
    return await _legacy_compliance(request, "customers/data_request")


@router.post("/webhooks/customers/redact")
async def gdpr_customers_redact(request: Request):
    return await _legacy_compliance(request, "customers/redact")


@router.post("/webhooks/shop/redact")
async def gdpr_shop_redact(request: Request):
    return await _legacy_compliance(request, "shop/redact")
