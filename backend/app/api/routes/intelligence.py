"""
Intelligence routes: the brand's ranked, money-backed actions and the evidence behind them.
Contract: docs/plans/2026-12-05_PIPELINE_CONTRACTS.md, sections 3 and 3b. Every route is scoped
to the caller's store through get_brand_shop.

Until migration 013 is applied the intelligence tables do not exist: reads answer with empty
lists in the contract shape (plus `note`), writes answer 503.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from cachetools import TTLCache
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.api.deps import get_brand_owner_shop, get_brand_shop, get_current_user_id
from app.api.rate_limit import analytics_rate_limit
from app.services.intelligence import chat as brand_chat
from app.services.intelligence import daily as brand_daily
from app.services.intelligence import dashboard as brand_dashboard
from app.services.intelligence import engine
from app.services.intelligence.config import DEFAULT_SETTINGS
from app.services.intelligence.data import DataSource, Dataset, SupabaseSource
from app.services.intelligence.signals import size_curve
from app.services.intelligence.store import DecisionError, SupabaseStore, TablesMissing, summarise

logger = logging.getLogger(__name__)
router = APIRouter(dependencies=[Depends(analytics_rate_limit)])

NOTE_MISSING = "Intelligence tables are not set up yet (migration 013)."
RUNS_PER_HOUR = 2
_dataset_cache: TTLCache = TTLCache(maxsize=32, ttl=600)
_readiness_cache: TTLCache = TTLCache(maxsize=64, ttl=600)


def get_store():
    return SupabaseStore()


def get_source() -> DataSource:
    return SupabaseSource()


def _dataset(shop: str, source: DataSource) -> Dataset:
    ds = _dataset_cache.get(shop)
    if ds is None:
        now = datetime.now(timezone.utc)
        ds = source.load(shop, now - timedelta(days=DEFAULT_SETTINGS.window_days), now)
        _dataset_cache[shop] = ds
    return ds


ACTION_KEYS = ("id", "action_type", "title", "rationale", "payload", "impact_eur", "impact_basis", "confidence",
               "priority", "autonomy_level", "status", "created_at", "decided_at", "executable",
               "dismiss_reason", "snoozed_until")
SIGNAL_KEYS = ("kind", "subject_type", "subject_id", "metrics", "evidence_n", "confidence")
OUTCOME_KEYS = ("metric", "baseline", "observed", "delta", "realised_eur", "realised_eur_low", "verdict", "n",
                "measured_at")


def _num(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def shape_action(a: dict) -> dict:
    out = {k: a.get(k) for k in ACTION_KEYS}
    for k in ("impact_eur", "confidence", "priority"):
        out[k] = _num(out[k])
    out["executable"] = bool(a.get("executable"))
    dr = a.get("dismiss_reason") or ""
    out["reason_code"] = (dr.split(":", 1)[0].strip() or None) if dr else None
    out["snoozed_at"] = (a.get("payload") or {}).get("snoozed_at")
    out["snoozed_until"] = a.get("snoozed_until") or (a.get("payload") or {}).get("snoozed_until")
    s = a.get("signal")
    out["signal"] = {k: s.get(k) for k in SIGNAL_KEYS} if s else None
    out["outcomes"] = sorted(({k: o.get(k) for k in OUTCOME_KEYS} for o in a.get("outcomes") or []),
                             key=lambda o: str(o.get("measured_at") or ""), reverse=True)
    return out


@router.get("/actions")
def list_actions(
    status: Literal["proposed", "accepted", "dismissed", "executed", "snoozed", "expired", "all"] = "proposed",
    shop: str = Depends(get_brand_shop), store=Depends(get_store),
):
    try:
        rows = store.list_actions(shop, status)
        everything = rows if status == "all" else store.list_actions(shop, "all")
    except TablesMissing:
        return {"actions": [], "summary": summarise([]), "note": NOTE_MISSING}
    return {"actions": [shape_action(a) for a in rows], "summary": summarise(everything)}


class Decision(BaseModel):
    decision: Literal["accept", "dismiss", "execute", "snooze"]
    reason: Optional[str] = Field(None, max_length=500)
    reason_code: Optional[Literal["wrong_data", "already_done", "not_priority", "other"]] = None
    snooze_days: Optional[int] = Field(None, ge=1, le=90)


@router.post("/actions/{action_id}/decision")
def decide(action_id: str, body: Decision, shop: str = Depends(get_brand_owner_shop),
           user_id: str = Depends(get_current_user_id), store=Depends(get_store)):
    try:
        a = store.decide(shop, action_id, body.decision, body.reason, body.reason_code, body.snooze_days, user_id)
    except TablesMissing:
        raise HTTPException(status_code=503, detail=NOTE_MISSING)
    except DecisionError as e:
        raise HTTPException(status_code=e.status, detail=e.detail)
    return shape_action(a)


@router.get("/signals")
def list_signals(kind: Optional[str] = None, shop: str = Depends(get_brand_shop), store=Depends(get_store)):
    try:
        rows = store.list_signals(shop, kind)
    except TablesMissing:
        return {"signals": [], "note": NOTE_MISSING}
    return {"signals": [{"id": r.get("id"), "run_id": r.get("run_id"), "created_at": r.get("created_at"),
                         "window_start": r.get("window_start"), "window_end": r.get("window_end"),
                         **{k: r.get(k) for k in SIGNAL_KEYS}} for r in rows]}


@router.get("/products")
def products(shop: str = Depends(get_brand_shop), source=Depends(get_source)):
    """Products for the size-curve picker: those with at least one size check or sized order."""
    ds = _dataset(shop, source)
    checks: dict[str, int] = {}
    orders: dict[str, int] = {}
    for s in ds.sessions:
        if s.get("size_recommended") and s.get("product_id"):
            checks[s["product_id"]] = checks.get(s["product_id"], 0) + 1
    for l in ds.web_lines:
        orders[l["product_id"]] = orders.get(l["product_id"], 0) + 1
    rows = [{"product_id": pid, "title": ds.title(pid), "n_size_checks": checks.get(pid, 0),
             "n_orders": orders.get(pid, 0)} for pid in ds.products
            if checks.get(pid, 0) + orders.get(pid, 0) > 0]
    rows.sort(key=lambda r: -(r["n_size_checks"] + r["n_orders"]))
    return {"products": rows}


@router.get("/size-curve")
def get_size_curve(product_id: str = Query(..., min_length=1), shop: str = Depends(get_brand_shop),
                   source=Depends(get_source)):
    ds = _dataset(shop, source)
    if product_id not in ds.products:
        raise HTTPException(status_code=404, detail="No data for this product")
    c = size_curve.curve(ds, product_id, DEFAULT_SETTINGS)
    return {k: c[k] for k in ("product_id", "title", "n", "basis", "sizes")}


@router.get("/segments")
def get_segments(shop: str = Depends(get_brand_shop), store=Depends(get_store)):
    try:
        runs = [r for r in store.list_model_runs(shop) if r.get("model") == "segments"]
    except TablesMissing:
        return {"segments": [], "note": NOTE_MISSING}
    if not runs or not (runs[0].get("metrics") or {}).get("segments"):
        return {"segments": []}
    m = runs[0]["metrics"]
    return {"segments": m["segments"], "stable": bool(m.get("stable")), "k": m.get("k"),
            "measured_at": runs[0].get("trained_at")}


@router.get("/models")
def get_models(shop: str = Depends(get_brand_shop), store=Depends(get_store)):
    try:
        return {"runs": store.list_model_runs(shop)}
    except TablesMissing:
        return {"runs": [], "note": NOTE_MISSING}


@router.get("/readiness")
def readiness(shop: str = Depends(get_brand_shop), source=Depends(get_source)):
    """Cheap counts only, cached 10 minutes (review #24: this used to run every signal)."""
    rows = _readiness_cache.get(shop)
    if rows is None:
        rows = engine.quick_readiness(_dataset(shop, source), DEFAULT_SETTINGS)
        _readiness_cache[shop] = rows
    return {"signals": rows}


def _run_in_background(shop: str, run_id: str, store, source) -> None:
    try:
        r = engine.run(shop, source, store=store, dry_run=False, run_id=run_id)
        store.finish_run(shop, run_id, "done", len(r.get("signals") or []), len(r.get("actions") or []))
    except Exception as exc:                    # recorded on the run, never lost
        logger.exception("intelligence: run %s failed for %s", run_id, shop)
        try:
            store.finish_run(shop, run_id, "failed", error=f"{type(exc).__name__}: {exc}"[:300])
        except Exception:
            pass


@router.post("/run")
def run_now(background: BackgroundTasks, shop: str = Depends(get_brand_owner_shop), store=Depends(get_store),
            source=Depends(get_source)):
    """Starts a run and answers at once with its id. The limit (2 per hour per store) is counted
    in the database, so it holds across workers and restarts (review #24)."""
    try:
        if store.count_runs_since(shop, datetime.now(timezone.utc) - timedelta(hours=1)) >= RUNS_PER_HOUR:
            raise HTTPException(status_code=429, detail="Two runs an hour per store. Try again later.")
        run_id = str(uuid.uuid4())
        store.start_run(shop, run_id)
    except TablesMissing:
        raise HTTPException(status_code=503, detail=NOTE_MISSING)
    _dataset_cache.pop(shop, None)
    _readiness_cache.pop(shop, None)
    background.add_task(_run_in_background, shop, run_id, store, source)
    return {"run_id": run_id, "status": "started", "n_signals": None, "n_actions": None}


@router.get("/run/{run_id}")
def run_status(run_id: str, shop: str = Depends(get_brand_shop), store=Depends(get_store)):
    try:
        r = store.get_run(shop, run_id)
    except TablesMissing:
        raise HTTPException(status_code=503, detail=NOTE_MISSING)
    if r is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return {k: r.get(k) for k in ("run_id", "status", "n_signals", "n_actions", "error")}


# ------------------------------------------------------------------------------- chat

class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(max_length=4000)


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    history: list[ChatTurn] = Field(default_factory=list, max_length=24)


def _chat(shop: str, body: ChatRequest) -> dict:
    import anthropic
    try:
        return brand_chat.answer(shop, [t.model_dump() for t in body.history], body.question.strip())
    except anthropic.RateLimitError:
        raise HTTPException(status_code=429, detail="The assistant is busy. Try again in a minute.")
    except (anthropic.APIStatusError, anthropic.APIConnectionError) as exc:
        logger.warning("chat: Claude call failed: %s", exc)
        raise HTTPException(status_code=502, detail="The assistant could not answer right now.")


@router.post("/chat")
def chat(body: ChatRequest, shop: str = Depends(get_brand_shop)):
    """Answers a brand's question from its own data: fixed metric tools, Claude phrases the answer."""
    return _chat(shop, body)


_LOCAL = {"127.0.0.1", "::1", "localhost"}


@router.post("/preview/chat")
def preview_chat(body: ChatRequest, request: Request):
    """Local dev preview only: answers for INTELLIGENCE_PREVIEW_SHOP without a login, and only to a
    caller on this machine (the Next dev server's proxy). 404 when the variable is unset, which it
    is everywhere except a developer's own shell."""
    shop = brand_chat.preview_shop()
    host = request.client.host if request.client else ""
    if not shop or host not in _LOCAL or request.headers.get("x-forwarded-for"):
        raise HTTPException(status_code=404, detail="Not Found")
    return _chat(shop, body)


# ------------------------------------------------------------------------------- dashboard

def _dashboard(shop: str, start: Optional[str], end: Optional[str], days: Optional[int]) -> dict:
    try:
        s, e = brand_dashboard.parse_range(start, end, days)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    try:
        if brand_daily.has_days(shop):
            return brand_daily.overview(shop, s, e)
    except Exception as exc:   # table missing or a read failed: the raw path still answers
        logger.warning("dashboard: daily totals unavailable for %s: %s", shop, exc)
    return brand_dashboard.build(brand_chat.load_facts(shop), s, e, with_today=True)


@router.get("/dashboard")
def dashboard(start: Optional[str] = Query(None, description="YYYY-MM-DD, Amsterdam"),
              end: Optional[str] = Query(None, description="YYYY-MM-DD inclusive"),
              days: Optional[int] = Query(None, ge=1, le=731), shop: str = Depends(get_brand_shop)):
    """Everything the overview shows for a date range (or the last `days` days)."""
    return _dashboard(shop, start, end, days)


@router.get("/preview/dashboard")
def preview_dashboard(request: Request, start: Optional[str] = None, end: Optional[str] = None,
                      days: Optional[int] = Query(None, ge=1, le=731)):
    """Local dev preview only; same gate as /preview/chat."""
    shop = brand_chat.preview_shop()
    host = request.client.host if request.client else ""
    if not shop or host not in _LOCAL or request.headers.get("x-forwarded-for"):
        raise HTTPException(status_code=404, detail="Not Found")
    return _dashboard(shop, start, end, days)
