"""
Analytics event models — Category A schema aligned
"""
import json
import math
import re

from pydantic import BaseModel, Field, field_validator, model_validator
from typing import Optional, Dict, Any, Literal
from datetime import datetime
from enum import Enum

VISITOR_ID_PATTERN = r"^[A-Za-z0-9_-]{8,64}$"
UUID_PATTERN = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"


class EventType(str, Enum):
    # Avatar events
    avatar_created = "avatar_created"
    avatar_viewed = "avatar_viewed"
    avatar_started = "avatar_started"
    avatar_failed = "avatar_failed"

    # Widget events
    widget_opened = "widget_opened"
    widget_closed = "widget_closed"

    # Try-on events
    tryon_started = "tryon_started"
    tryon_ended = "tryon_ended"
    tryon_size_changed = "tryon_size_changed"

    # Size finder (size from the fit passport, no avatar on screen): opened, account,
    # the photo build it starts on RunPod, and the shopper got a size.
    # Its recommendation, size picks and add-to-cart reuse the events below with
    # metadata.source = "size_finder". It never sends tryon_started, so its sessions
    # stay out of the try-on cohort.
    size_finder_opened = "size_finder_opened"
    size_finder_account_created = "size_finder_account_created"
    size_finder_signin_clicked = "size_finder_signin_clicked"
    size_finder_signed_in = "size_finder_signed_in"
    size_finder_measure_clicked = "size_finder_measure_clicked"
    size_finder_build_started = "size_finder_build_started"
    size_finder_build_completed = "size_finder_build_completed"
    size_finder_build_failed = "size_finder_build_failed"
    size_finder_completed = "size_finder_completed"
    # Quiz-first size card: seven questions, an estimate, then the fit passport CTA.
    # Step events carry a step id only, never the shopper's answers.
    size_finder_quiz_started = "size_finder_quiz_started"
    size_finder_quiz_step = "size_finder_quiz_step"
    size_finder_quiz_completed = "size_finder_quiz_completed"
    size_finder_estimate_shown = "size_finder_estimate_shown"
    size_finder_passport_clicked = "size_finder_passport_clicked"
    size_finder_alt_size_picked = "size_finder_alt_size_picked"
    # The quiz answers saved to an account, and a saved one loaded in another store.
    size_finder_profile_saved = "size_finder_profile_saved"
    size_finder_profile_loaded = "size_finder_profile_loaded"

    # Size events (Category B)
    size_recommended = "size_recommended"
    size_viewed = "size_viewed"
    size_selected = "size_selected"

    # Shopping events
    add_to_cart = "add_to_cart"
    checkout_started = "checkout_started"
    purchase = "purchase"

    # Wishlist events
    wishlist_add = "wishlist_add"
    wishlist_remove = "wishlist_remove"

    # Post-purchase events
    return_item = "return"
    fit_feedback = "fit_feedback"

    # Data pipeline (contract 2026-12-05). Cart outcomes are NOT here: the store-beacon
    # cart_ok / cart_fail is the single source (amendment 4).
    size_chart_viewed = "size_chart_viewed"
    viewer_rotated = "viewer_rotated"
    viewer_zoomed = "viewer_zoomed"
    scroll_depth = "scroll_depth"
    page_dwell = "page_dwell"
    mcp_recommend_size = "mcp_recommend_size"
    mcp_find_products = "mcp_find_products"
    quiz_answer = "quiz_answer"


METADATA_MAX_KEYS = 30
METADATA_MAX_BYTES = 4096
_SCALARS = (str, int, float, bool, type(None))


def check_metadata(v: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """event_data from the open /track endpoint (review #4): at most 30 keys and 4 KB, values
    scalar, or ONE level of scalars (the size finder's `scores` {size: score} and short
    lists). Deeper structures are refused."""
    if v is None:
        return None
    if len(v) > METADATA_MAX_KEYS:
        raise ValueError(f"metadata: at most {METADATA_MAX_KEYS} keys")
    for k, val in v.items():
        if isinstance(val, _SCALARS):
            if isinstance(val, float) and not math.isfinite(val):
                raise ValueError(f"metadata.{k}: not a number")
            continue
        items = list(val.values()) if isinstance(val, dict) else val if isinstance(val, list) else None
        if items is None or len(items) > METADATA_MAX_KEYS or not all(isinstance(x, _SCALARS) for x in items):
            raise ValueError(f"metadata.{k}: only scalars or one flat level of scalars")
    if len(json.dumps(v, default=str)) > METADATA_MAX_BYTES:
        raise ValueError(f"metadata: at most {METADATA_MAX_BYTES} bytes")
    return v


class AnalyticsEvent(BaseModel):
    """Analytics event — matches analytics_events table"""
    event_type: EventType
    user_id: Optional[str] = None  # Nullable for anonymous
    session_id: Optional[str] = None
    brand_id: Optional[str] = None
    shop_domain: Optional[str] = None
    product_id: Optional[str] = None  # Maps from garment_id in frontend
    variant_id: Optional[str] = None
    country: Optional[str] = None
    city: Optional[str] = None
    preferred_fit: Optional[str] = None
    metadata: Optional[Dict[str, Any]] = None  # → event_data JSONB
    timestamp: Optional[datetime] = None
    visitor_id: Optional[str] = Field(None, pattern=VISITOR_ID_PATTERN)
    product_handle: Optional[str] = None

    @field_validator("product_handle", mode="before")
    @classmethod
    def _handle(cls, v):
        from app.services.collection.attribution import normalise_handle
        return normalise_handle(v)

    @field_validator("metadata")
    @classmethod
    def _cap_metadata(cls, v):
        return check_metadata(v)


class AnalyticsEventResponse(BaseModel):
    """Response after tracking event"""
    success: bool
    event_id: Optional[str] = None
    message: str = "Event tracked"


# --- Try-on session ---

def _short(v: Any, n: int, pattern: Optional[str] = None) -> Optional[str]:
    if not isinstance(v, str):
        return None
    v = v.strip()
    if not v or len(v) > n:
        return None
    if pattern and not re.match(pattern, v):
        return None
    return v


class SessionContext(BaseModel):
    """Best-effort device and visit context. Lenient by design: a field a browser fills
    oddly is dropped, never a reason to refuse the session (attribution needs the session)."""
    device_class: Optional[str] = None
    os: Optional[str] = None
    browser: Optional[str] = None
    viewport: Optional[str] = None
    connection_type: Optional[str] = None
    locale: Optional[str] = None
    timezone: Optional[str] = None
    local_hour: Optional[int] = None
    local_weekday: Optional[int] = None
    referrer_host: Optional[str] = None
    utm: Optional[Dict[str, str]] = None
    is_returning: Optional[bool] = None
    consent_analytics: Optional[bool] = None

    @model_validator(mode="before")
    @classmethod
    def _sanitise(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return {}
        out: Dict[str, Any] = {}
        dc = data.get("device_class")
        out["device_class"] = dc if dc in ("mobile", "tablet", "desktop") else None
        out["os"] = (_short(data.get("os"), 32, r"^[\w .\-]+$") or "").lower() or None
        out["browser"] = (_short(data.get("browser"), 32, r"^[\w .\-]+$") or "").lower() or None
        out["viewport"] = _short(data.get("viewport"), 11, r"^\d{2,5}x\d{2,5}$")
        out["connection_type"] = (_short(data.get("connection_type"), 16, r"^[\w\-]+$") or "").lower() or None
        out["locale"] = _short(data.get("locale"), 35, r"^[A-Za-z]{2,3}([_-][A-Za-z0-9]{2,8})*$")
        out["timezone"] = _short(data.get("timezone"), 64, r"^[A-Za-z0-9_+\-/]+$")
        for k, hi in (("local_hour", 23), ("local_weekday", 6)):
            v = data.get(k)
            out[k] = v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= hi else None
        rh = _short(data.get("referrer_host"), 253, r"^[A-Za-z0-9.\-]+(:\d{1,5})?$")
        out["referrer_host"] = rh.lower() if rh else None
        utm = data.get("utm")
        if isinstance(utm, dict):
            clean = {k: _short(utm.get(k), 128) for k in ("source", "medium", "campaign", "content", "term")}
            clean = {k: v for k, v in clean.items() if v}
            out["utm"] = clean or None
        for k in ("is_returning", "consent_analytics"):
            v = data.get(k)
            out[k] = v if isinstance(v, bool) else None
        return out


class CreateTryonSessionRequest(BaseModel):
    """Request to create a try-on session"""
    user_id: Optional[str] = None
    shop_domain: Optional[str] = None
    product_id: Optional[str] = None
    product_name: Optional[str] = None
    variant_id: Optional[str] = None
    brand_id: Optional[str] = None
    # Data pipeline (contract section 1)
    visitor_id: Optional[str] = Field(None, pattern=VISITOR_ID_PATTERN)
    product_handle: Optional[str] = None  # normalised; unusable values become None, not a 422
    shopify_product_id: Optional[str] = Field(None, pattern=r"^\d{1,20}$")
    source: Optional[Literal["size_finder", "tryon", "ar"]] = None
    context: Optional[SessionContext] = None

    @field_validator("product_handle", mode="before")
    @classmethod
    def _handle(cls, v):
        from app.services.collection.attribution import normalise_handle
        return normalise_handle(v)


class SessionConsentRequest(BaseModel):
    """POST /api/events/session-consent (review round 3, N1)."""
    session_id: str = Field(..., pattern=UUID_PATTERN)
    shop_domain: str = Field(..., min_length=3, max_length=255)
    analytics: bool
    visitor_id: Optional[str] = Field(None, pattern=VISITOR_ID_PATTERN)


# --- Body inputs (size quiz answers, pseudonymous; contract section 1 + amendment 3) ---

ADULT_AGE_BANDS = ("18-24", "25-34", "35-44", "45-54", "55-64", "65+")
# Bands that may contain someone under 18. The live quiz's youngest band is "15-24": we cannot
# tell 16 from 22, so it is treated as under 18 and nothing is stored (fail closed).
MINOR_AGE_BANDS = ("<18", "15-24", "15-17", "under-18")
# The quiz sends slim|regular|loose (size-finder.html FITS); the table holds tight|regular|loose.
FIT_MAP = {
    "tight": "tight", "slim": "tight", "snug": "tight", "closer": "tight", "tighter": "tight", "fitted": "tight",
    "regular": "regular", "normal": "regular", "right": "regular", "true": "regular",
    "loose": "loose", "looser": "loose", "relaxed": "loose", "roomy": "loose", "oversized": "loose",
}


class BodyShape(BaseModel):
    # belly: the old quiz (the card also sends the new waist answer as belly, so reports built
    # on belly keep working). shoulders / waist / legs: the five body questions.
    shoulders: Optional[Literal[-1, 0, 1]] = None
    chest: Optional[Literal[-1, 0, 1]] = None
    belly: Optional[Literal[-1, 0, 1]] = None
    waist: Optional[Literal[-1, 0, 1]] = None
    hips: Optional[Literal[-1, 0, 1]] = None
    legs: Optional[Literal[-1, 0, 1]] = None


class BodyEstimate(BaseModel):
    chest_cm: Optional[float] = Field(None, ge=40, le=250)
    waist_cm: Optional[float] = Field(None, ge=40, le=250)
    hips_cm: Optional[float] = Field(None, ge=40, le=250)
    inseam_cm: Optional[float] = Field(None, ge=40, le=120)   # crotch to ankle

    @field_validator("chest_cm", "waist_cm", "hips_cm", "inseam_cm")
    @classmethod
    def _finite(cls, v):
        if v is not None and not math.isfinite(v):
            raise ValueError("not a number")
        return v


class BodyInputsRequest(BaseModel):
    session_id: str = Field(..., pattern=UUID_PATTERN)
    shop_domain: str = Field(..., min_length=3, max_length=255)
    visitor_id: Optional[str] = Field(None, pattern=VISITOR_ID_PATTERN)
    user_id: Optional[str] = Field(None, pattern=UUID_PATTERN)
    gender: Optional[Literal["female", "male", "other"]] = None
    height_cm: Optional[float] = Field(None, ge=120, le=230)
    weight_kg: Optional[float] = Field(None, ge=30, le=250)
    age: Optional[int] = Field(None, ge=0, le=120)
    age_band: Optional[Literal["<18", "15-24", "18-24", "25-34", "35-44", "45-54", "55-64", "65+"]] = None
    shape: Optional[BodyShape] = None
    fit_preference: Optional[str] = Field(None, max_length=24)
    estimate: Optional[BodyEstimate] = None
    source: Literal["quiz", "passport", "measure"]
    consent_analytics: Optional[bool] = None

    @field_validator("height_cm", "weight_kg")
    @classmethod
    def _finite(cls, v):
        if v is not None and not math.isfinite(v):
            raise ValueError("not a number")
        return v

    @field_validator("fit_preference")
    @classmethod
    def _fit(cls, v):
        if v is None:
            return None
        mapped = FIT_MAP.get(v.strip().lower())
        if mapped is None:
            raise ValueError("unknown fit preference")
        return mapped

    def is_minor(self) -> bool:
        return (self.age is not None and self.age < 18) or (self.age_band in MINOR_AGE_BANDS)


class CreateTryonSessionResponse(BaseModel):
    """Response with session id for attribution"""
    session_id: str
    session_token: str
