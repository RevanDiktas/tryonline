"""
Analytics event tracking endpoints — Category A, plus the shopper data pipeline collection
API (contract docs/plans/2026-12-05_PIPELINE_CONTRACTS.md, sections 0 and 1).

Beacon endpoints (store-beacon, interactions, consent, checkout-pixel) arrive from the store's
own domain via navigator.sendBeacon / the Web Pixel as text/plain (no CORS preflight) and
always answer 204: a beacon's response is never read, and a store page must not see errors
from us. Only stores we know (brands.shopify_domain) are written.
"""
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from cachetools import TTLCache
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import ValidationError
from slowapi import Limiter
from app.api.rate_limit import client_key

from app.models.events import (
    ADULT_AGE_BANDS,
    AnalyticsEvent,
    AnalyticsEventResponse,
    BodyInputsRequest,
    SessionConsentRequest,
    CreateTryonSessionRequest,
    CreateTryonSessionResponse,
)
from app.services.collection import beacons
from app.services.collection.attribution import normalise_handle
from app.services.collection.ua import parse_request_headers
from app.services.supabase import supabase_service

router = APIRouter()
limiter = Limiter(key_func=client_key)

# Fast path only: sessions this process saw flagged as a minor's. The flag itself is
# persisted (tryon_sessions.is_minor, review #9) and read through _session_info.
_MINOR_SESSIONS: TTLCache = TTLCache(maxsize=50_000, ttl=24 * 3600)
# Short-lived cache of session shop / consent / minor flag, so /track does not cost a
# tryon_sessions query per event.
_SESSION_INFO: TTLCache = TTLCache(maxsize=20_000, ttl=60)
# Second pixel reports for a checkout that already has a link (first writer wins; N7).
_PIXEL_IGNORED = 0
# Known-shop answers, so an open beacon endpoint does not cost a brands query per hit.
_KNOWN_SHOPS: TTLCache = TTLCache(maxsize=2_000, ttl=300)

# 013 columns on tryon_sessions; dropped and retried when the migration is not applied yet.
SESSION_NEW_COLUMNS = (
    "visitor_id", "product_handle", "shopify_product_id", "source", "device_class", "os", "browser",
    "viewport", "connection_type", "locale", "timezone", "local_hour", "local_weekday",
    "referrer_host", "utm", "is_returning", "consent_analytics",
)


def _session_info(sid: Optional[str]) -> Optional[dict]:
    """{shop_domain, visitor_id, consent_analytics, is_minor} of a session, or None."""
    if not sid:
        return None
    sid = sid.strip().lower()
    if sid in _MINOR_SESSIONS:
        return {"id": sid, "is_minor": True}
    hit = _SESSION_INFO.get(sid)
    if hit is not None:
        return hit or None
    info = supabase_service.get_tryon_session_brief(sid) or {}
    if info.get("is_minor"):
        _MINOR_SESSIONS[sid] = True
    _SESSION_INFO[sid] = info
    return info or None


def _same_shop(info: Optional[dict], shop: Optional[str]) -> bool:
    return bool(info) and (str(info.get("shop_domain") or "").strip().lower() or None) == (shop or None)


def _consented(info: Optional[dict], shop: Optional[str]) -> bool:
    """Identifiers may be linked to this session: same shop, consent recorded as given,
    not a minor's (review #7, #9). The server decides; the client's word is not enough."""
    return _same_shop(info, shop) and info.get("consent_analytics") is True and not info.get("is_minor")


def _ids_allowed(info: Optional[dict], shop: Optional[str], visitor_id: Optional[str]) -> bool:
    """A visitor id may be stored with / attached to this session: consented, or consent
    unknown (null) and that visitor's latest consent_log row in this shop says analytics=true.
    Refused (false) or a minor's: never (review round 3, N1 and the #7 gap)."""
    if not _same_shop(info, shop) or info.get("is_minor") or info.get("consent_analytics") is False:
        return False
    if info.get("consent_analytics") is True:
        return True
    if not visitor_id:
        return False
    try:
        state = supabase_service.consent_states(shop, [visitor_id], datetime.now(timezone.utc).isoformat())
    except Exception as e:  # fail closed (R4-4)
        print(f"[events] consent lookup failed, visitor id not kept: {e}")
        return False
    return (state.get(visitor_id) or {}).get("analytics") is True


def _known_shop(shop: Optional[str]) -> bool:
    if not shop:
        return False
    hit = _KNOWN_SHOPS.get(shop)
    if hit is not None:
        return hit
    known = bool(supabase_service.get_brand_by_shopify_domain(shop))
    _KNOWN_SHOPS[shop] = known
    return known


def _is_numeric(v: Any) -> bool:
    s = str(v or "").strip()
    return s.isdigit() and len(s) <= 20


@router.post("/track", response_model=AnalyticsEventResponse)
@limiter.limit("60/minute")
async def track_event(request: Request, event: AnalyticsEvent):
    """
    Track an analytics event (Category A).
    Events: widget_opened, tryon_started, size_recommended, size_selected, add_to_cart, purchase, etc.

    Join keys (contract section 1): a non-numeric product_id is the URL handle; it goes to
    product_handle, and product_id becomes metadata.shopify_product_id when the widget sent
    it. Without a numeric id the handle stays in product_id too, so the dashboard's
    per-product views keep counting widgets that do not send the numeric id yet.

    Open endpoint, so (review #4, #7, round 3): every stored event belongs to a known shop,
    named in the body or taken from its session; with neither it is not stored (first-party
    pages without a store, e.g. /demo, carry no brand value). A body brand_id is ignored:
    the brand comes from the shop. A session_id must be that shop's (else it is dropped).
    visitor_id only on a session with consent true (null keeps the session_id, no visitor);
    user_id only when proven (widget token or tryon.global session); metadata capped in the
    model. No raw user agent or IP is stored: the device family goes into event_data.
    """
    shop = beacons.clean_shop(event.shop_domain) if event.shop_domain else None
    if event.shop_domain and (not shop or not _known_shop(shop)):
        return AnalyticsEventResponse(success=False, event_id=None, message="Unknown shop: not stored")
    session_id = event.session_id.strip().lower() if event.session_id else None
    info = _session_info(session_id)
    if info and info.get("is_minor"):
        return AnalyticsEventResponse(success=True, event_id=None, message="Not stored")
    if shop is None and info:
        derived = beacons.clean_shop(info.get("shop_domain"))
        if derived and _known_shop(derived):
            shop = derived
    if shop is None:
        return AnalyticsEventResponse(success=False, event_id=None, message="No known shop: not stored")
    if session_id and not _same_shop(info, shop):
        session_id = None
    visitor_id = event.visitor_id if session_id and _consented(info, shop) else None
    product_id = event.product_id
    product_handle = event.product_handle
    if product_id and not _is_numeric(product_id):
        product_handle = product_handle or normalise_handle(product_id)
        numeric = (event.metadata or {}).get("shopify_product_id")
        if _is_numeric(numeric):
            product_id = str(numeric).strip()
    event_data = dict(event.metadata or {})
    for k, v in parse_request_headers(request.headers).items():
        if v and k not in event_data:
            event_data[k] = v
    event_id = await supabase_service.track_event(
        event_type=event.event_type.value,
        user_id=_proven_user_id(request, event.user_id),
        session_id=session_id,
        brand_id=None,  # resolved from the shop; a body brand_id is not trusted
        shop_domain=shop or None,
        product_id=product_id,
        variant_id=event.variant_id,
        country=event.country,
        city=event.city,
        preferred_fit=event.preferred_fit,
        event_data=event_data,
        visitor_id=visitor_id,
        product_handle=product_handle,
    )
    if not event_id:
        raise HTTPException(status_code=500, detail="Failed to track event")
    return AnalyticsEventResponse(success=True, event_id=event_id, message="Event tracked successfully")


@router.post("/tryon-session", response_model=CreateTryonSessionResponse)
@limiter.limit("30/minute")
async def create_tryon_session(request: Request, body: CreateTryonSessionRequest):
    """
    Create a try-on session when widget opens. Returns session_id for attribution.
    Frontend uses session_id in all subsequent track_event calls and in cart attributes.

    Product keys are stored whatever the consent (they describe the product, not the person).
    Visitor id and device/visit context only when context.consent_analytics is true.
    A named shop must be one we know (403 otherwise); a user_id is kept only when proven
    (review #5). Rate limited per client.
    """
    shop = beacons.clean_shop(body.shop_domain) if body.shop_domain else None
    if body.shop_domain and (not shop or not _known_shop(shop)):
        raise HTTPException(status_code=403, detail="Unknown shop")
    product_handle = body.product_handle
    if body.product_id and not _is_numeric(body.product_id) and not product_handle:
        product_handle = normalise_handle(body.product_id)
    shopify_product_id = body.shopify_product_id or (
        str(body.product_id).strip() if _is_numeric(body.product_id) else None)

    ctx = body.context
    # Tri-state (review round 3, N1): true = consented, false = refused, null = not known
    # yet (sent as null or omitted; later settled by /session-consent or the consent_log).
    consent_state: Optional[bool] = ctx.consent_analytics if ctx else None
    consent = consent_state is True
    row: dict[str, Any] = {
        "session_token": str(uuid.uuid4()),
        "user_id": _proven_user_id(request, body.user_id),
        "shop_domain": shop,
        "product_id": body.product_id,
        "product_name": body.product_name,
        "variant_id": body.variant_id,
        "action": "opened",
        "product_handle": product_handle,
        "shopify_product_id": shopify_product_id,
        "source": body.source,
        "consent_analytics": consent_state,
    }
    if consent:
        parsed = parse_request_headers(request.headers)
        row.update({
            "visitor_id": body.visitor_id,
            "device_class": ctx.device_class or parsed["device_class"],
            "os": ctx.os or parsed["os"],
            "browser": ctx.browser or parsed["browser"],
            "viewport": ctx.viewport,
            "connection_type": ctx.connection_type,
            "locale": ctx.locale,
            "timezone": ctx.timezone,
            "local_hour": ctx.local_hour,
            "local_weekday": ctx.local_weekday,
            "referrer_host": ctx.referrer_host,
            "utm": ctx.utm,
            "is_returning": ctx.is_returning,
        })
    # Legacy columns keep their old behaviour (None sent as before); empty new ones are dropped.
    row = {k: v for k, v in row.items() if v is not None or k not in SESSION_NEW_COLUMNS}
    result = supabase_service.insert_tryon_session_row(row, SESSION_NEW_COLUMNS)
    if not result:
        raise HTTPException(status_code=500, detail="Failed to create try-on session")
    return CreateTryonSessionResponse(session_id=result["session_id"], session_token=result["session_token"])


@router.post("/session-consent", status_code=204)
@limiter.limit("30/minute")
async def session_consent(request: Request, body: SessionConsentRequest):
    """The page told the widget the shopper's analytics choice after the session started
    (review round 3, N1). Moves consent_analytics null -> true|false, and true -> false on an
    explicit refusal; never false -> true. The session's shop must match; a minor's session
    is never upgraded. On -> true the visitor id may be attached (same shop, only if the
    session has none yet). 204 whatever the outcome; 422 for a malformed body."""
    done = Response(status_code=204)
    sid = body.session_id.strip().lower()
    shop = beacons.clean_shop(body.shop_domain)
    if not shop or not _known_shop(shop):
        return done
    _SESSION_INFO.pop(sid, None)
    info = _session_info(sid)
    if not _same_shop(info, shop) or info.get("is_minor"):
        return done
    try:
        changed = supabase_service.set_session_consent(sid, body.analytics, info.get("consent_analytics"))
        if changed and body.analytics is True and body.visitor_id:
            supabase_service.attach_visitor_to_session(sid, body.visitor_id)
    except Exception as e:
        print(f"[session-consent] not stored: {e}")
    _SESSION_INFO.pop(sid, None)
    return done


def _proven_user_id(request: Request, user_id: Optional[str]) -> Optional[str]:
    """Link body answers to an account only when the caller proved it is that shopper (a
    widget token or a tryon.global session for them). Otherwise stay pseudonymous."""
    if not user_id:
        return None
    try:
        from app.services import widget_token as wt
        token = request.headers.get("x-widget-token")
        if token and wt.verify(token) == user_id:
            return user_id
        auth = request.headers.get("authorization") or ""
        if auth.lower().startswith("bearer "):
            from fastapi.security import HTTPAuthorizationCredentials
            from app.api.deps import get_current_user_id
            creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials=auth[7:].strip())
            if get_current_user_id(creds) == user_id:
                return user_id
    except Exception:
        pass
    return None


MAX_BODY_INPUTS_BYTES = 4096


def _reject_constant(name: str):
    raise ValueError(f"{name} is not allowed")


def _parse_body_inputs(raw: bytes) -> BodyInputsRequest:
    """Parsed here rather than by FastAPI: NaN / Infinity are refused at parse time, and the
    422 never echoes the input (FastAPI's default 422 echoes it, and a NaN in it cannot be
    rendered as JSON, which turned a bad request into a 500)."""
    if len(raw) > MAX_BODY_INPUTS_BYTES:
        raise HTTPException(status_code=413, detail="Body too large")
    try:
        data = json.loads(raw or b"null", parse_constant=_reject_constant)
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=422, detail="Invalid JSON")
    if not isinstance(data, dict):
        raise HTTPException(status_code=422, detail="Expected a JSON object")
    try:
        return BodyInputsRequest.model_validate(data)
    except ValidationError as e:
        raise HTTPException(status_code=422, detail=e.errors(include_input=False, include_url=False, include_context=False))


@router.post("/body-inputs", status_code=204)
@limiter.limit("30/minute")
async def body_inputs(request: Request):
    """What the shopper told the size quiz, pseudonymous, keyed by session. 204 in every
    accepted case, stored or not: without analytics consent, for an unknown shop, for a
    session that is not this shop's, and for anyone who may be under 18 (then everything
    already linked to the session is removed too). JSON body: BodyInputsRequest."""
    body = _parse_body_inputs(await request.body())
    done = Response(status_code=204)
    sid = body.session_id.lower()
    if body.is_minor():
        # Only the session's own shop may flag it (review round 3, N6): otherwise anyone could
        # wipe another store's session by naming its id.
        info = _session_info(sid)
        if not _same_shop(info, beacons.clean_shop(body.shop_domain)):
            return done
        _MINOR_SESSIONS[sid] = True
        _SESSION_INFO.pop(sid, None)
        try:
            supabase_service.forget_session_data(sid)
        except Exception as e:
            print(f"[body-inputs] forget failed: {e}")
        return done
    if body.consent_analytics is not True or sid in _MINOR_SESSIONS:
        return done
    shop = beacons.clean_shop(body.shop_domain)
    if not shop or not _known_shop(shop):
        return done
    session = _session_info(sid)
    if not session or session.get("is_minor") or not _same_shop(session, shop):
        return done
    shape = body.shape.model_dump(exclude_none=True) if body.shape else {}
    estimate = body.estimate.model_dump(exclude_none=True) if body.estimate else {}
    row = {
        "session_id": sid,
        "shop_domain": shop,
        "visitor_id": body.visitor_id or session.get("visitor_id"),
        "user_id": _proven_user_id(request, body.user_id),
        "gender": body.gender,
        "height_cm": body.height_cm,
        "weight_kg": body.weight_kg,
        "age_band": body.age_band if body.age_band in ADULT_AGE_BANDS else None,
        "shape": shape or None,
        "fit_preference": body.fit_preference,
        "estimate": estimate or None,
        "source": body.source,
    }
    try:
        supabase_service.upsert_session_body_inputs(row)
    except Exception as e:
        print(f"[body-inputs] not stored: {e}")
    return done


# ---------------------------------------------------------------------------
# Store traffic, for the conversion comparison.
#
# The store block (assets/tryon-size.js) sends one "visit" per visitor per day when a
# product page with our button loads, and one "used" per visitor per day when the widget
# shows that shopper a size. "cart_ok" / "cart_fail" report the parent page's cart/add.js
# result after a widget add-to-cart and are not deduped. With paid orders (orders/paid
# webhook) that gives a conversion rate for shoppers who used the widget and for those
# who did not. The visitor id is a random id kept in the store's localStorage: no account,
# no cookie, nothing personal.
# ---------------------------------------------------------------------------

@router.post("/store-beacon")
@limiter.limit("30/minute")
async def store_beacon(request: Request):
    done = Response(status_code=204)
    try:
        raw = await request.body()
        n = beacons.parse_count_beacon(raw)
        if n is not None:
            if _known_shop(n["shop"]):
                # (module-level import: a local import here made the name local to the whole
                # function and every non-count beacon below failed with UnboundLocalError)
                device = parse_request_headers(request.headers).get("device_class")
                await supabase_service.track_event(
                    event_type=n["event_type"], shop_domain=n["shop"],
                    product_id=n["product_id"] or n["product_handle"], product_handle=n["product_handle"],
                    event_data={"device_class": device} if device else {},
                )
            return done
        b = beacons.parse_store_beacon(raw)
        if b is None or not _known_shop(b["shop"]):
            return done
        info = _session_info(b["session_id"])
        if b["session_id"] and (not _same_shop(info, b["shop"]) or info.get("is_minor")):
            b["session_id"] = None  # another shop's, unknown, or a minor's session
        # Visitor id (review round 3, #7 gap): with a session, only when that session is
        # consented, or consent-unknown with a consent_log "true" for this visitor; refused or
        # unknown otherwise means the beacon counts without the id. Without a session (a
        # plain "visit") the vid is kept: tryon-traffic.js creates and sends it only after
        # Shopify's analyticsProcessingAllowed() is true, and there is no session whose
        # consent the server could check instead. Withdrawal is honoured at order time
        # (consent_log), and the id is random, per store, and in no other table.
        ids_ok = not b["session_id"] or _ids_allowed(info, b["shop"], b["visitor_id"])
        vid = b["visitor_id"] if ids_ok else None
        event_type = b["event_type"]
        if event_type in beacons.STORE_BEACON_DEDUPED:
            day_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
            if supabase_service.store_beacon_seen_since(event_type, b["shop"], b["visitor_id"], day_start.isoformat()):
                return done
        event_data: dict[str, Any] = {"visitor_id": vid} if vid else {}
        if b["size"]:
            event_data["size"] = b["size"]
        if b["session_id"]:
            event_data["session_id"] = b["session_id"]
        # Device family only; the raw user agent and IP are not stored (review #7).
        for k, v in parse_request_headers(request.headers).items():
            if v:
                event_data[k] = v
        kwargs = dict(
            event_type=event_type,
            shop_domain=b["shop"],
            product_id=b["product_id"] or b["product_handle"],
            product_handle=b["product_handle"],
            variant_id=b["variant_id"],
            event_data=event_data,
            visitor_id=vid,
        )
        try:
            await supabase_service.track_event(session_id=b["session_id"], **kwargs)
        except Exception:
            if not b["session_id"]:
                raise
            # analytics_events.session_id references tryon_sessions: an unknown sid must not
            # lose the beacon. It stays in event_data.
            await supabase_service.track_event(session_id=None, **kwargs)
        if b["session_id"] and vid:
            supabase_service.attach_visitor_to_session(b["session_id"], vid)
    except Exception as e:
        print(f"[store-beacon] dropped: {e}")
    return done


@router.post("/interactions")
@limiter.limit("60/minute")
async def interactions(request: Request):
    """Batched clicks, taps, scrolls, dwell... (≤200 points, ≤32 KB). Always 204."""
    done = Response(status_code=204)
    try:
        b = beacons.parse_interactions(await request.body())
        if b is None or not _known_shop(b["shop"]):
            return done
        # Ids only with a consented session of this shop; otherwise the points are kept
        # without any id (anonymous counts, like a page without consent) — review #7.
        if not (b["session_id"] and _ids_allowed(_session_info(b["session_id"]), b["shop"], b["visitor_id"])):
            b["session_id"] = b["visitor_id"] = None
        rows = [
            {"shop_domain": b["shop"], "session_id": b["session_id"], "visitor_id": b["visitor_id"],
             "product_id": b["product_id"], "surface": b["surface"], **p}
            for p in b["points"]
        ]
        supabase_service.insert_interaction_points(rows)
    except Exception as e:
        print(f"[interactions] dropped: {e}")
    return done


@router.post("/consent")
@limiter.limit("30/minute")
async def consent(request: Request):
    """The store banner's state for a visitor; a row only when it changed. Always 204."""
    done = Response(status_code=204)
    try:
        c = beacons.parse_consent(await request.body())
        if c is None or not _known_shop(c["shop_domain"]):
            return done
        last = supabase_service.last_consent(c["shop_domain"], c["visitor_id"])
        if beacons.consent_changed(c, last):
            supabase_service.insert_consent({k: v for k, v in c.items() if v is not None})
    except Exception as e:
        print(f"[consent] dropped: {e}")
    return done


def _visitor_consented(shop: str, visitor_id: Optional[str]) -> bool:
    """The visitor's latest consent_log row in this shop says analytics=true. Fails closed."""
    if not visitor_id:
        return False
    try:
        state = supabase_service.consent_states(shop, [visitor_id], datetime.now(timezone.utc).isoformat())
    except Exception as e:
        print(f"[events] consent lookup failed: {e}")
        return False
    return (state.get(visitor_id) or {}).get("analytics") is True


@router.post("/client-link", status_code=204)
@limiter.limit("30/minute")
async def client_link(request: Request):
    """TryOn Web Pixel, page_viewed (migration 016): Shopify's client id seen with our visitor
    id. Kept only for a known shop and a visitor whose latest consent answer is yes (the
    pixel itself only runs with consent). Always 204."""
    done = Response(status_code=204)
    try:
        pair = beacons.parse_client_link(await request.body())
        if pair is None or not _known_shop(pair["shop_domain"]):
            return done
        if not _visitor_consented(pair["shop_domain"], pair["visitor_id"]):
            return done
        supabase_service.upsert_client_link(pair["shop_domain"], pair["client_id"], pair["visitor_id"])
    except Exception as e:
        print(f"[client-link] dropped: {e}")
    return done


@router.post("/checkout-pixel")
@limiter.limit("30/minute")
async def checkout_pixel(request: Request):
    global _PIXEL_IGNORED
    """TryOn Web Pixel, checkout_completed (amendment 7): links the checkout to the widget
    visitor and their recent sessions. If orders/paid already wrote the lines, they are
    re-attributed now; otherwise orders/paid finds this link. Always 204."""
    done = Response(status_code=204)
    try:
        link = beacons.parse_checkout_pixel(await request.body())
        if link is None or not _known_shop(link["shop_domain"]):
            return done
        shop = link["shop_domain"]
        # Session ids are the browser's claim: keep only this shop's, consented, non-minor
        # sessions (review #2). Whether each started before the order is checked when the
        # order is attributed, since the order may not exist yet.
        claimed = link["session_ids"]
        found = {str(x["id"]).lower(): x for x in supabase_service.get_tryon_sessions(claimed, shop)} if claimed else {}
        link["session_ids"] = [sid for sid in claimed if sid in found and not found[sid].get("is_minor")
                               and found[sid].get("consent_analytics") is not False and sid not in _MINOR_SESSIONS]
        link.pop("order_id", None)  # never a join key: the paid order's checkout_token is
        # The browser lost tryon_vid (Safari clears it after 7 days): Shopify's client id finds
        # the widget visitor it was last seen with, if that visitor still consents.
        if not link.get("visitor_id") and link.get("client_id"):
            found_vid = supabase_service.visitor_for_client(shop, link["client_id"])
            if found_vid and _visitor_consented(shop, found_vid):
                link["visitor_id"] = found_vid
        if not link.get("visitor_id") and not link["session_ids"]:
            return done  # nothing that could link the order
        existing = supabase_service.get_checkout_link(shop, link["checkout_token"])
        if existing:
            _PIXEL_IGNORED += 1
            differs = (existing.get("visitor_id"), list(existing.get("session_ids") or [])) != \
                (link.get("visitor_id"), link["session_ids"])
            print(f"[checkout-pixel] second report for an existing checkout ignored shop={shop} "
                  f"differs={differs} ignored_second_reports={_PIXEL_IGNORED}")
            return done
        row = {k: v for k, v in link.items() if v is not None}
        if not row.get("session_ids"):
            row.pop("session_ids", None)
        try:
            supabase_service.insert_checkout_link(row)
        except Exception as e:
            if "duplicate" in str(e).lower() or "unique" in str(e).lower():
                _PIXEL_IGNORED += 1
                print(f"[checkout-pixel] lost an insert race, first report kept shop={shop} "
                      f"ignored_second_reports={_PIXEL_IGNORED}")
                return done
            raise
        from app.services.collection.orders import reattribute_from_link
        n = reattribute_from_link(link["shop_domain"], link)
        if n:
            print(f"[checkout-pixel] re-attributed {n} lines shop={link['shop_domain']} order={link.get('order_id')}")
    except Exception as e:
        print(f"[checkout-pixel] dropped: {e}")
    return done
