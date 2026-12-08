"""
Per-client rate limiting.

Which address is the client (review 2026-12-05, #6). The FIRST X-Forwarded-For hop is
whatever the caller wrote: keying on it let anyone dodge every limit by sending a new value
per request. Trusted sources only, in this order:

1. X-TryOn-Client-IP, only when X-TryOn-Proxy-Secret equals the TRYON_PROXY_SECRET env var.
   For our own Vercel rewrite (tryon.global/api/* -> Railway): add both headers there (e.g.
   in Vercel middleware, from the request's real client IP) so shoppers behind the rewrite get
   their own buckets. Unset = ignored.
2. X-Real-IP. Railway's public edge sets it to the connecting address, and Railway staff state
   the edge overwrites any copy the client sent (docs.railway.com, Public Networking >
   Specs & Limits; Railway Station answers, 2025). Calls arriving through the Vercel rewrite
   therefore carry Vercel's egress address here, not the shopper's: until (1) is set up,
   those share a bucket per Vercel egress IP.
3. The LAST X-Forwarded-For hop: appended by the proxy in front of us, never client-written.
   (Railway's forum answers disagree on whether the edge appends or overwrites; the last hop
   is right in both cases.)
4. The socket peer, for direct/local calls.

Requests from *.railway.internal skip the edge, so these headers are not trustworthy there;
nothing internal calls the public endpoints.

We deliberately do NOT key on the bearer token's user id: the limiter runs before auth,
so the id would be unverified and a caller could mint a fresh one per request to dodge it.
"""
import hmac
import os

from fastapi import HTTPException, Request
from limits import parse
from limits.storage import MemoryStorage
from limits.strategies import MovingWindowRateLimiter
from slowapi.util import get_remote_address

# One dashboard range click fires 18 analytics calls; 300/min leaves room for ~16 clicks a
# minute per client (several staff behind one office IP included) while still capping abuse.
ANALYTICS_LIMIT = parse("300/minute")

# In-memory, like the existing slowapi limiters: correct for the single Railway instance.
_storage = MemoryStorage()
_limiter = MovingWindowRateLimiter(_storage)


def _proxy_secret() -> str:
    """TRYON_PROXY_SECRET from settings (.env or environment), else the raw environment."""
    try:
        from app.config import get_settings
        v = (get_settings().tryon_proxy_secret or "").strip()
        if v:
            return v
    except Exception:
        pass
    return os.getenv("TRYON_PROXY_SECRET", "").strip()


def client_key(request: Request) -> str:
    h = request.headers
    secret = _proxy_secret()
    if secret and hmac.compare_digest(h.get("x-tryon-proxy-secret") or "", secret):
        ip = (h.get("x-tryon-client-ip") or "").strip()
        if ip:
            return ip
    real = (h.get("x-real-ip") or "").strip()
    if real:
        return real
    hops = [x.strip() for x in (h.get("x-forwarded-for") or "").split(",") if x.strip()]
    if hops:
        return hops[-1]
    return get_remote_address(request)


def analytics_rate_limit(request: Request) -> None:
    """Router-level dependency for /api/analytics/*: 429 past ANALYTICS_LIMIT per client."""
    if not _limiter.hit(ANALYTICS_LIMIT, "analytics", client_key(request)):
        raise HTTPException(status_code=429, detail="Too many requests. Please slow down.")
