"""
Configuration settings for TryOn Backend API
"""
from pydantic_settings import BaseSettings
from pydantic import field_validator
from functools import lru_cache


class Settings(BaseSettings):
    """Application settings loaded from environment variables"""
    
    # App Settings
    app_name: str = "TryOn API"
    debug: bool = False
    api_version: str = "v1"
    
    # Supabase
    supabase_url: str
    supabase_service_key: str  # Service role key for backend operations
    supabase_jwt_secret: str = ""  # JWT secret (Project Settings → API → JWT Secret) for verifying access tokens
    
    # Redis (for Celery)
    redis_url: str = "redis://localhost:6379/0"
    
    # RunPod
    runpod_api_key: str = ""
    runpod_endpoint_id: str = ""
    runpod_draping_endpoint_id: str = ""
    runpod_heatmap_endpoint_id: str = ""
    
    # Storage Buckets
    photos_bucket: str = "photos"
    avatars_bucket: str = "avatars"
    garments_bucket: str = "garments"

    @field_validator("photos_bucket", "avatars_bucket", "garments_bucket", mode="after")
    @classmethod
    def strip_bucket_names(cls, v: str) -> str:
        return v.strip()
    
    # Processing
    avatar_processing_timeout: int = 300  # 5 minutes

    # Shopify (optional)
    shopify_webhook_secret: str = ""  # For HMAC verification of orders/paid
    shopify_client_id: str = ""  # From Partners app (API key)
    shopify_client_secret: str = ""  # From Partners app (Client secret)
    # Second app (e.g. custom-distribution pilot on raminstudios) — same callback URL, different credentials
    shopify_client_id_pilot: str = ""
    shopify_client_secret_pilot: str = ""
    # Comma-separated *.myshopify.com hostnames that use pilot OAuth credentials (default: Ramin Studios store)
    shopify_pilot_shops: str = "raminstudios.myshopify.com"
    # Third app: Lafam's dedicated custom app ("la fam") — same callback URL, different credentials.
    # Exact parallel of the pilot slot above; used for shops listed in shopify_lafam_shops.
    shopify_client_id_lafam: str = ""
    shopify_client_secret_lafam: str = ""
    # Comma-separated *.myshopify.com hostnames served by the la fam app (default: Lafam Amsterdam store)
    shopify_lafam_shops: str = "la-fam-ams.myshopify.com"
    # Fourth app: "TryOn Size", the public Find my size app (app/api/routes/size_app.py). Any
    # shop can install it, so it is told apart by the session token's audience, not a shop list.
    shopify_client_id_size: str = "4a902807121d5f2b63a81c31bbf91429"  # public, as in shopify_size_app/shopify.app.toml
    shopify_client_secret_size: str = ""
    # The app's handle in the Partner dashboard, for the Managed Pricing plan page URL.
    shopify_app_handle_size: str = "tryon-size"
    frontend_app_url_lafam: str = ""  # Override for shopify_lafam_shops; falls back to the pilot frontend (tryon.global)
    frontend_app_url: str = "https://tryon-shopify-theta.vercel.app"  # Base URL of Shopify app frontend for OAuth redirect (primary app)
    frontend_app_url_pilot: str = ""  # Override for shopify_pilot_shops (e.g. Ramin Studios stays on tryon.global; App Store submission lives on app.tryon.global)
    backend_public_url: str = ""  # Public URL of this API (e.g. https://api.railway.app) for OAuth callback

    # Store-page widget (see app/services/widget_token.py)
    # Signing key for widget tokens. Empty = derive one from the service key.
    widget_token_secret: str = ""
    widget_token_ttl_days: int = 30
    # False (default): requests that name a user_id without proof still work, and are
    # logged, so the live widget keeps working while the token rolls out. Set to true once
    # the widget sends X-Widget-Token and the tryon.global pages send their bearer token:
    # from then on a bare user_id is refused.
    widget_auth_required: bool = False

    # Partner measurement API (app/api/routes/measure.py)
    # 'partner:key,partner:key'. Empty = nobody can call /api/measure.
    measure_api_keys: str = ""
    # Price of a GPU hour when the worker's GPU is not in measure.GPU_USD_PER_HOUR (the A40 rate).
    measure_gpu_usd_per_hour_default: float = 1.22
    # RunPod endpoint of the measurement-only worker (avatar-creation-measure). Empty = each
    # photo runs on the avatar endpoint as before. Set = one job per request on this endpoint.
    runpod_measure_endpoint_id: str = ""

    # Which girths a new avatar stores: "mesh" (taken off the estimated body, as always) or
    # "photo" (read from the photo outline by the avatar worker; falls back to mesh per avatar
    # when the worker did not return them). Lengths and neck are the mesh's either way.
    avatar_measurements_source: str = "mesh"

    # Data pipeline: pepper for customer email hashes (sha256(pepper || lower(trim(email)))).
    # Empty = no email hash is stored anywhere. Keep it secret and never rotate it casually:
    # a new pepper breaks matching against hashes already stored.
    data_hash_pepper: str = ""
    # Shared secret our own Vercel rewrite sends as X-TryOn-Proxy-Secret together with
    # X-TryOn-Client-IP, so shoppers behind tryon.global/api get their own rate-limit
    # buckets (app/api/rate_limit.py). Empty = those headers are ignored.
    tryon_proxy_secret: str = ""

    # Server (Railway/Render set PORT at runtime)
    port: int = 8000

    # CORS: comma-separated origins, e.g. https://app.yourdomain.com,https://yourapp.vercel.app
    cors_origins: str = "http://localhost:3000,http://localhost:3001,https://tryonline.vercel.app,https://tryon-shopify-theta.vercel.app"

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"


@lru_cache()
def get_settings() -> Settings:
    """Get cached settings instance"""
    return Settings()
