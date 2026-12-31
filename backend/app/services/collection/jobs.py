"""
In-process background jobs of the data pipeline, started from main.py's lifespan like the
drape dispatcher (review round 3, N3/N4/N8):

- every SWEEP_INTERVAL seconds: retry open compliance requests (compliance.run_open), so a
  request whose background task died with a deploy is not left pending;
- once a day: purge_expired_pipeline_data() (migration 013), guarded in memory and by the
  pipeline_job_runs row, so several replicas or restarts still run it once a day;
- every SWEEP_INTERVAL seconds: rebuild the brand dashboard's daily totals (DASHBOARD_DAILY_ENABLED=0 stops it);
- at startup: warn about missing secrets that silently weaken the pipeline.

COMPLIANCE_SWEEPER_ENABLED=0 turns the sweeper off (tests, one-off scripts).
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Optional

log = logging.getLogger("tryon.pipeline.jobs")

SWEEP_INTERVAL = 300.0
PURGE_EVERY = timedelta(hours=23)  # "daily", with slack for the sweep interval
_LAST_PURGE: Optional[datetime] = None


def startup_warnings() -> None:
    from app.config import get_settings
    settings = get_settings()
    if not ((getattr(settings, "tryon_proxy_secret", "") or "").strip() or os.getenv("TRYON_PROXY_SECRET", "").strip()):
        log.warning("TRYON_PROXY_SECRET is unset: shoppers reaching the API through the tryon.global "
                    "rewrite share rate-limit buckets per Vercel egress IP (app/api/rate_limit.py)")
    if not (getattr(settings, "data_hash_pepper", "") or "").strip():
        log.warning("DATA_HASH_PEPPER is unset: no customer email hashes are stored, and customers/redact "
                    "cannot match by email")


def maybe_purge(now: Optional[datetime] = None) -> bool:
    """Run the retention purge if it has not run in the last day. True when it ran here."""
    global _LAST_PURGE
    from app.services.supabase import supabase_service
    now = now or datetime.now(timezone.utc)
    if _LAST_PURGE is not None and now - _LAST_PURGE < PURGE_EVERY:
        return False
    if not supabase_service.claim_daily_job("purge_expired_pipeline_data", now.isoformat(),
                                            (now - PURGE_EVERY).isoformat()):
        _LAST_PURGE = now  # another replica ran it; check again tomorrow
        return False
    result = supabase_service.purge_expired_pipeline_data()
    _LAST_PURGE = now
    log.info("retention purge ran: %s", result)
    print(f"[pipeline] retention purge: {result}")
    return True


def _sweep_once() -> None:
    from app.services.collection import compliance
    try:
        result = compliance.run_open(50)
        if result["done"] or result["failed"]:
            print(f"[pipeline] compliance sweep: {result}")
    except Exception as e:
        log.error("%s sweep failed: %s", compliance.ALERT_TAG, e)
    try:
        maybe_purge()
    except Exception as e:
        log.error("[PIPELINE-ALERT] retention purge failed: %s", e)
    if os.getenv("DASHBOARD_DAILY_ENABLED", "1") == "1":
        refresh_dashboards()


def refresh_dashboards() -> None:
    """Dashboard daily totals (intelligence/daily.py): today, yesterday until final, changed days."""
    from app.services.intelligence import daily
    try:
        shops = daily.shops()
    except Exception as e:
        log.error("[PIPELINE-ALERT] dashboard daily: shop list failed: %s", e)
        return
    for shop in shops:
        try:
            if daily.has_days(shop):          # stores are backfilled once first (scripts/backfill_dashboard_daily.py)
                daily.refresh(shop)
                daily.warm(shop)
        except Exception as e:
            log.error("[PIPELINE-ALERT] dashboard daily refresh failed for %s: %s", shop, e)


async def sweeper_loop(stop: asyncio.Event, interval: float = SWEEP_INTERVAL) -> None:
    while not stop.is_set():
        await asyncio.to_thread(_sweep_once)
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except asyncio.TimeoutError:
            pass


def start() -> tuple[Optional[asyncio.Task], Optional[asyncio.Event]]:
    """Called from main.lifespan. Returns (task, stop_event); both None when disabled."""
    startup_warnings()
    if os.getenv("COMPLIANCE_SWEEPER_ENABLED", "1") != "1":
        print("[pipeline] compliance sweeper disabled")
        return None, None
    stop = asyncio.Event()
    return asyncio.create_task(sweeper_loop(stop)), stop


async def stop(task: Optional[asyncio.Task], stop_event: Optional[asyncio.Event]) -> None:
    if task is None or stop_event is None:
        return
    stop_event.set()
    try:
        await asyncio.wait_for(task, timeout=5.0)
    except asyncio.TimeoutError:
        task.cancel()
