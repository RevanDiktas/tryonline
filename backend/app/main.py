"""
TryOn Backend API - Main Application Entry Point
"""
import asyncio
import os
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from contextlib import asynccontextmanager

from slowapi import Limiter
from app.api.rate_limit import client_key
from slowapi.errors import RateLimitExceeded

from app.config import get_settings
from app.api.routes import auth, avatar, measurements, events, health, webhooks, analytics, products, addresses, checkout_profile, shopify, brand, garments, wishlist, draping, size_app, size_charts, measure
from app.api.routes import intelligence
from app.api.routes import compliance as compliance_routes


settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifecycle management"""
    print(f"Starting {settings.app_name}...")

    # Drape dispatcher: opt-in via env (default on if RunPod is configured).
    dispatcher_task = None
    stop_event: asyncio.Event | None = None
    enabled = os.getenv("DRAPE_DISPATCHER_ENABLED", "1") == "1"
    if enabled and settings.runpod_api_key and settings.runpod_draping_endpoint_id:
        from app.services.drape_dispatcher import dispatcher_loop
        stop_event = asyncio.Event()
        dispatcher_task = asyncio.create_task(dispatcher_loop(stop_event))
    else:
        print("[main] Drape dispatcher not started (disabled or RunPod not configured)")

    # Data pipeline: compliance sweeper + daily retention purge + startup warnings.
    from app.services.collection import jobs as pipeline_jobs
    pipeline_task, pipeline_stop = pipeline_jobs.start()

    # Brand dashboard: the GeoNames place table (2.4 MB) loads off the event loop at start-up.
    try:
        from app.services.intelligence import geo
        print(f"[main] geo places loaded: {await asyncio.to_thread(geo.warm)}")
    except Exception as exc:
        print(f"[main] geo places not loaded: {exc}")

    try:
        yield
    finally:
        print(f"Shutting down {settings.app_name}...")
        await pipeline_jobs.stop(pipeline_task, pipeline_stop)
        if stop_event is not None:
            stop_event.set()
        if dispatcher_task is not None:
            try:
                await asyncio.wait_for(dispatcher_task, timeout=5.0)
            except asyncio.TimeoutError:
                dispatcher_task.cancel()


# Create FastAPI app
app = FastAPI(
    title=settings.app_name,
    description="Backend API for TryOn virtual fitting room platform",
    version=settings.api_version,
    lifespan=lifespan,
)

# Configure CORS from environment (comma-separated); production sets CORS_ORIGINS
def _cors_origins() -> list[str]:
    raw = (settings.cors_origins or "").strip()
    if not raw:
        return ["http://localhost:3000", "http://localhost:3001"]
    return [o.strip() for o in raw.split(",") if o.strip()]


app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Rate limiter (in-memory; suitable for single-instance Railway deploy)
# Note: default_limits only apply with SlowAPIMiddleware, which is not installed; routes opt in
# via @limiter.limit, and /api/analytics uses rate_limit.analytics_rate_limit.
limiter = Limiter(key_func=client_key, default_limits=["120/minute"])
app.state.limiter = limiter


@app.exception_handler(RateLimitExceeded)
async def _rate_limit_handler(request: Request, exc: RateLimitExceeded):
    return JSONResponse(
        status_code=429,
        content={"detail": "Too many requests. Please slow down."},
    )

# Include routers
app.include_router(health.router, tags=["Health"])
app.include_router(avatar.router, prefix="/api/avatar", tags=["Avatar"])
app.include_router(measurements.router, prefix="/api/measurements", tags=["Measurements"])
app.include_router(events.router, prefix="/api/events", tags=["Events"])
app.include_router(webhooks.router, prefix="/api/webhooks", tags=["Webhooks"])
app.include_router(analytics.router, prefix="/api/analytics", tags=["Analytics"])
app.include_router(products.router, prefix="/api/products", tags=["Products"])
app.include_router(addresses.router, prefix="/api/addresses", tags=["Addresses"])
app.include_router(checkout_profile.router, prefix="/api/checkout-profile", tags=["Checkout Profile"])
app.include_router(shopify.router, prefix="/api/shopify", tags=["Shopify"])
app.include_router(auth.router, prefix="/api/auth", tags=["Auth"])
app.include_router(brand.router, prefix="/api/brand", tags=["Brand"])
app.include_router(garments.router, prefix="/api/garments", tags=["Garments"])
app.include_router(size_charts.router, prefix="/api/size-charts", tags=["Size charts"])
app.include_router(wishlist.router, prefix="/api/wishlist", tags=["Wishlist"])
app.include_router(draping.router, prefix="/api/draping", tags=["Draping"])
app.include_router(size_app.router, prefix="/api/size-app", tags=["TryOn Size"])
app.include_router(measure.router, prefix="/api/measure", tags=["Measure"])
app.include_router(intelligence.router, prefix="/api/intelligence", tags=["Intelligence"])
app.include_router(compliance_routes.router, prefix="/api/brand", tags=["Compliance"])
app.include_router(compliance_routes.health_router, tags=["Health"])


@app.get("/")
async def root():
    """Root endpoint"""
    return {
        "name": settings.app_name,
        "version": settings.api_version,
        "status": "running"
    }


@app.get("/version")
async def version():
    """Which commit is actually serving. Railway injects the git SHA at build
    time; without this there is no way to tell a finished deploy from a stale
    container still answering 200 on /health."""
    return {
        "commit": os.getenv("RAILWAY_GIT_COMMIT_SHA", "unknown")[:12],
        "branch": os.getenv("RAILWAY_GIT_BRANCH", "unknown"),
        "deployment_id": os.getenv("RAILWAY_DEPLOYMENT_ID", "unknown"),
    }


@app.get("/routes")
async def list_routes():
    """Debug: list all registered routes. Only available when DEBUG=true."""
    if not settings.debug:
        raise HTTPException(status_code=404, detail="Not found")
    routes = []
    for r in app.routes:
        path = getattr(r, "path", None)
        if path is None:
            continue
        methods = list(r.methods) if getattr(r, "methods", None) else []
        routes.append({"path": path, "methods": methods or ["GET"]})
    return {"routes": routes, "shopify_ok": any("/api/shopify" in (r.get("path") or "") for r in routes)}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=settings.port,
        reload=settings.debug,
    )
