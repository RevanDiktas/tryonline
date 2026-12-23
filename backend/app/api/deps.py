"""
Shared authentication and verification dependencies for FastAPI routes.
"""
import base64
import hashlib
import hmac
import logging

from dataclasses import dataclass

import jwt
from cachetools import TTLCache
from fastapi import Depends, HTTPException, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import get_settings

logger = logging.getLogger(__name__)

_bearer = HTTPBearer(auto_error=False)


def get_current_user_id(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> str:
    """
    Verify the Supabase access token and return the authenticated user_id.
    Strategy: fast local JWT check first, then Supabase Auth API fallback
    so auth works even if the JWT secret is misconfigured.
    """
    if not credentials or not credentials.credentials:
        raise HTTPException(status_code=401, detail="Authorization required")

    token = credentials.credentials
    settings = get_settings()

    # --- Fast path: local HS256 verification ---
    if settings.supabase_jwt_secret:
        try:
            payload = jwt.decode(
                token,
                settings.supabase_jwt_secret,
                audience="authenticated",
                algorithms=["HS256"],
            )
            user_id = payload.get("sub")
            if user_id:
                return user_id
        except jwt.ExpiredSignatureError:
            logger.debug("Local JWT: token expired, trying Supabase Auth API")
        except jwt.PyJWTError as exc:
            logger.warning("Local JWT verification failed (%s), trying Supabase Auth API", exc)
    else:
        logger.warning("SUPABASE_JWT_SECRET not set — using Supabase Auth API for verification")

    # --- Fallback: verify via Supabase Auth REST API ---
    try:
        from app.services.supabase import supabase_service
        resp = supabase_service.client.auth.get_user(token)
        if resp and resp.user and resp.user.id:
            logger.info("Token verified via Supabase Auth API (user=%s)", resp.user.id)
            return str(resp.user.id)
    except Exception as exc:
        logger.warning("Supabase Auth API verification also failed: %s", exc)

    raise HTTPException(status_code=401, detail="Invalid or expired token")



def get_optional_user_id(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> str | None:
    """The signed-in user, or None when the request carries no bearer token. A token that
    is present but invalid is still a 401: a caller who tried to prove who they are and
    failed must not be treated as anonymous."""
    if not credentials or not credentials.credentials:
        return None
    return get_current_user_id(credentials)


def authorize_user_access(
    user_id: str,
    bearer_user_id: str | None,
    widget_token: str | None,
    what: str,
) -> None:
    """Allow a request that names `user_id` only when the caller has shown they are that
    shopper: a tryon.global session for them, or a widget token issued for them.

    - a widget token for a DIFFERENT user          -> 403, always
    - no proof, WIDGET_AUTH_REQUIRED on            -> 401
    - no proof, WIDGET_AUTH_REQUIRED off (default) -> allowed and logged, so widgets
      deployed before the token existed keep working during the rollout
    - a tryon.global session for a DIFFERENT user  -> 403 once the flag is on. While it is
      off this is allowed and logged like "no proof": pages on tryon.global send the
      browser's session with every call, including ones that name the user_id from the
      URL (/embed?user_id=...), and those must not start failing mid-rollout.
    """
    from app.services import widget_token as wt

    required = get_settings().widget_auth_required
    if bearer_user_id is not None:
        if bearer_user_id == user_id:
            return
        if required:
            raise HTTPException(status_code=403, detail="Access denied")
        logger.warning(
            "Session for another user accepted for %s (user=%s, session=%s); WIDGET_AUTH_REQUIRED is off",
            what, user_id[:8], bearer_user_id[:8],
        )
        return
    if widget_token:
        token_user = wt.verify(widget_token)
        if token_user is None:
            raise HTTPException(status_code=401, detail="Invalid or expired widget token")
        if token_user != user_id:
            raise HTTPException(status_code=403, detail="Access denied")
        return
    if required:
        raise HTTPException(status_code=401, detail="Authorization required")
    logger.warning("Unproven user_id accepted for %s (user=%s); WIDGET_AUTH_REQUIRED is off", what, user_id[:8])


class UserAccess:
    """Dependency for routes with a `user_id` in the path or query:

        @router.get("/{user_id}")
        async def get_avatar(user_id: str, _: None = Depends(UserAccess("avatar"))): ...
    """

    def __init__(self, what: str):
        self.what = what

    def __call__(
        self,
        request: Request,
        bearer_user_id: str | None = Depends(get_optional_user_id),
    ) -> None:
        user_id = request.path_params.get("user_id") or request.query_params.get("user_id")
        if not user_id:
            return
        authorize_user_access(user_id, bearer_user_id, request.headers.get("x-widget-token"), self.what)


# ---------------------------------------------------------------------------
# Brand scoping: which Shopify store(s) the signed-in caller may read.
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class BrandScope:
    shop: str       # canonical "<slug>.myshopify.com"
    brand_id: str
    role: str = "owner"   # "owner" (brands.user_id) or "viewer" (a brand_members row)


# user_id -> tuple of (canonical shop, brand_id, role). A dashboard load fires ~18 analytics
# calls, so cache briefly instead of hitting `brands` 18 times. Failed lookups are not cached.
_brand_scope_cache: TTLCache = TTLCache(maxsize=1024, ttl=60)


def normalize_shop_domain(raw: str | None) -> str:
    """Lowercase, strip scheme/path/trailing slash, and expand a bare slug to slug.myshopify.com.
    Matches how brands.shopify_domain and analytics_events.shop_domain are stored."""
    from app.services.supabase import _canonical_shopify_domain

    s = (raw or "").strip().lower()
    for prefix in ("https://", "http://"):
        if s.startswith(prefix):
            s = s[len(prefix):]
    s = s.split("/", 1)[0].strip()
    return _canonical_shopify_domain(s) if s else ""


def _member_brand_rows(client, user_id: str) -> list[dict]:
    """Brands this login may view without owning them (brand_members, migration 017).
    Returns [] while the table does not exist yet, so owners keep working before the migration."""
    try:
        members = client.table("brand_members").select("brand_id,role").eq("user_id", user_id).execute().data or []
    except Exception as exc:
        msg = str(exc).lower()
        if "brand_members" in msg and ("does not exist" in msg or "pgrst205" in msg or "schema cache" in msg):
            return []
        raise
    if not members:
        return []
    roles = {str(m["brand_id"]): (m.get("role") or "viewer") for m in members}
    brands = client.table("brands").select("id,name,shopify_domain").in_("id", list(roles)).execute().data or []
    return [{**b, "role": roles[str(b["id"])]} for b in brands]


def brand_rows_for_user(user_id: str) -> list[dict]:
    """Every store this login may read: its own brands first (role owner), then member brands.
    Each row: id, name, shopify_domain, role. Raises like the Supabase client on failure."""
    from app.services.supabase import supabase_service

    client = supabase_service.client
    owned = client.table("brands").select("id,name,shopify_domain").eq("user_id", user_id).execute().data or []
    rows = [{**b, "role": "owner"} for b in owned]
    seen = {str(b["id"]) for b in owned}
    rows += [b for b in _member_brand_rows(client, user_id) if str(b["id"]) not in seen]
    return rows


def _brand_scopes_for_user(user_id: str) -> tuple[tuple[str, str, str], ...]:
    cached = _brand_scope_cache.get(user_id)
    if cached is not None:
        return cached
    try:
        rows = brand_rows_for_user(user_id)
    except Exception as exc:
        logger.error("Brand lookup failed for user=%s: %s", user_id[:8], exc)
        raise HTTPException(status_code=503, detail="Could not load your brand. Try again.")
    if not rows:
        raise HTTPException(status_code=403, detail="No brand account for this user")
    scopes = tuple(
        (normalize_shop_domain(row.get("shopify_domain")), str(row["id"]), row["role"])
        for row in rows
        if normalize_shop_domain(row.get("shopify_domain"))
    )
    _brand_scope_cache[user_id] = scopes
    return scopes


def get_brand_scope(
    user_id: str = Depends(get_current_user_id),
    shop: str | None = Query(None, description="Shopify domain; must be one of the caller's stores"),
) -> BrandScope:
    """
    Resolve the store the caller may read. 401 (no/invalid token) comes from get_current_user_id.
    - `shop` given and not one of the caller's stores -> 403
    - `shop` missing/empty -> the caller's only store (400 if they have several)
    - caller's brand has no shopify_domain -> 403
    Stores come from ownership (brands.user_id) and from brand_members (view only).
    """
    scopes = _brand_scopes_for_user(user_id)
    if not scopes:
        raise HTTPException(status_code=403, detail="No Shopify store linked")
    requested = normalize_shop_domain(shop)
    if requested:
        for domain, brand_id, role in scopes:
            if domain == requested:
                return BrandScope(shop=domain, brand_id=brand_id, role=role)
        raise HTTPException(status_code=403, detail="Not your store")
    if len(scopes) > 1:
        raise HTTPException(status_code=400, detail="Several stores linked; pass ?shop=")
    domain, brand_id, role = scopes[0]
    return BrandScope(shop=domain, brand_id=brand_id, role=role)


def get_brand_shop(scope: BrandScope = Depends(get_brand_scope)) -> str:
    """Canonical shop_domain the caller may read (see get_brand_scope)."""
    return scope.shop


def get_brand_owner_shop(scope: BrandScope = Depends(get_brand_scope)) -> str:
    """Like get_brand_shop, for routes that change a store or expose shopper data: owners only."""
    if scope.role != "owner":
        raise HTTPException(status_code=403, detail="View-only access to this store")
    return scope.shop

def _webhook_hmac_secrets() -> list[str]:
    """Secrets Shopify may use to sign webhooks (primary app, optional pilot app, optional la fam app, optional explicit webhook secret)."""
    settings = get_settings()
    seen: set[str] = set()
    out: list[str] = []
    for s in (
        settings.shopify_webhook_secret,
        settings.shopify_client_secret,
        settings.shopify_client_secret_pilot,
        settings.shopify_client_secret_lafam,
    ):
        t = (s or "").strip()
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def verify_shopify_webhook(body: bytes, hmac_header: str | None) -> bool:
    """
    Verify Shopify webhook HMAC-SHA256 signature.
    Tries each configured secret (webhook override, primary client secret, pilot client secret)
    so both the public app and a custom-distribution pilot can post to the same URLs.
    In debug mode, allows requests when no secret is configured.
    In production, rejects all requests without a valid secret + signature.
    """
    settings = get_settings()
    secrets_list = _webhook_hmac_secrets()
    if not secrets_list:
        if settings.debug:
            return True
        return False
    if not hmac_header:
        return False
    for secret in secrets_list:
        digest = hmac.new(secret.encode(), body, hashlib.sha256).digest()
        computed = base64.b64encode(digest).decode("ascii")
        if hmac.compare_digest(computed, hmac_header):
            return True
    return False
