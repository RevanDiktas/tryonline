"""
Where runs, actions and decisions live. Two implementations, one interface:

    SupabaseStore   brand_signals / brand_actions / action_outcomes / model_runs /
                    shopper_brand_stats through the service client (013). Writes only from
                    save_run (engine, not in dry runs) and decide (a brand's decision).
    MemoryStore     the same in dicts: tests and --dry-run.

Re-run semantics (brand_actions UNIQUE (shop_domain, dedupe_key)):
    proposed / expired / snoozed-past    refreshed with the new numbers, status proposed
    accepted / executed / dismissed      left as decided (the brand's word stands)
    snoozed (until in the future)        left snoozed
    proposed but not found again         -> expired
Decision API: accept | dismiss (reason_code wrong_data|already_done|not_priority|other) |
execute (only when executable) | snooze (snooze_days, default 7; teaches nothing).
"""
from __future__ import annotations

import copy
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from app.services.intelligence.data import Dataset, parse_ts
from app.services.intelligence.schema import has_column, present

logger = logging.getLogger(__name__)

REASON_CODES = ("wrong_data", "already_done", "not_priority", "other")
ACTION_FIELDS = ("action_type", "title", "rationale", "payload", "impact_eur", "impact_basis", "confidence",
                 "priority", "autonomy_level")


class DecisionError(ValueError):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(v) -> Optional[str]:
    if v is None:
        return None
    return v.isoformat() if isinstance(v, datetime) else str(v)


def merge_status(existing: Optional[dict], now: datetime) -> tuple[bool, str]:
    """(refresh numbers?, status to keep) for an action found again by a run."""
    if existing is None:
        return True, "proposed"
    st = existing.get("status")
    if st == "dismissed":
        from app.services.intelligence.actions import dismissal_lapsed
        # "Not now" comes back after 30 days; every other dismissal stands (#5).
        return (True, "proposed") if dismissal_lapsed(existing, now) else (False, "dismissed")
    if st in ("accepted", "executed"):
        return False, st
    if st == "snoozed":
        until = parse_ts(existing.get("snoozed_until") or (existing.get("payload") or {}).get("snoozed_until"))
        if until and until > now:
            return False, "snoozed"
    return True, "proposed"


def _verdict_from_notes(notes) -> Optional[str]:
    """Outcomes written before the verdict column existed carry it as "did:<verdict>"."""
    n = notes or ""
    if n.startswith("did:"):
        return n[4:].split(";", 1)[0].strip()
    return None


def _low_from_notes(notes) -> Optional[float]:
    import re
    m = re.search(r"realised_low=(-?[0-9.]+)", notes or "")
    return float(m.group(1)) if m else None


def summarise(actions: list[dict], now: Optional[datetime] = None) -> dict:
    """GET /actions summary (contract 3b).
    impact_eur_open   the headline: sum of the LOW ends of the open actions' estimates (review #17;
                      overlapping claims are already removed by actions.build_all)
    realised_eur_30d  "saved": only outcomes with verdict = positive, at realised_eur_low, one per
                      action and metric (review #16)"""
    now = now or _now()
    since = now - timedelta(days=30)
    open_ = [a for a in actions if a.get("status") == "proposed"]
    recent = [a for a in actions if (parse_ts(a.get("decided_at")) or datetime.min.replace(tzinfo=timezone.utc)) >= since]
    acted = [a for a in recent if a.get("status") in ("accepted", "executed")]
    dismissed = [a for a in recent if a.get("status") == "dismissed"]
    snoozed = [a for a in actions if a.get("status") == "snoozed"]
    realised = 0.0
    for a in actions:
        latest: dict = {}
        for o in a.get("outcomes") or []:
            k = o.get("metric")
            if k not in latest or str(o.get("measured_at") or "") >= str(latest[k].get("measured_at") or ""):
                latest[k] = o
        for o in latest.values():
            low_o = o.get("realised_eur_low")
            if low_o is None:
                low_o = _low_from_notes(o.get("notes"))
            if ((o.get("verdict") or _verdict_from_notes(o.get("notes"))) == "positive"
                    and (parse_ts(o.get("measured_at")) or now) >= since and low_o is not None):
                realised += max(0.0, float(low_o))
    # Measurement state of every acted-on action (round 3, I5), so "€0 saved" is never read as
    # "no effect": measuring = no outcome yet; otherwise the latest outcome's verdict.
    states = {"measuring": 0, "positive": 0, "negative": 0, "inconclusive": 0, "not_measurable": 0}
    for a in actions:
        if a.get("status") not in ("accepted", "executed"):
            continue
        outs = a.get("outcomes") or []
        if not outs:
            states["measuring"] += 1
            continue
        o = max(outs, key=lambda o: str(o.get("measured_at") or ""))
        if o.get("metric") == "not_measurable":
            states["not_measurable"] += 1
        else:
            v = o.get("verdict") or _verdict_from_notes(o.get("notes"))
            states[v if v in states else "inconclusive"] += 1
    decided = len(acted) + len(dismissed)
    low = lambda a: float((a.get("payload") or {}).get("impact_low_eur") or 0)
    return {"open": len(open_), "impact_eur_open": round(sum(low(a) for a in open_), 2),
            "impact_eur_open_mid": round(sum(float(a.get("impact_eur") or 0) for a in open_), 2),
            "accepted_30d": len(acted), "acted_on_30d": len(acted), "dismissed_30d": len(dismissed),
            "snoozed": len(snoozed), "total_30d": len(recent),
            "accept_rate": round(len(acted) / decided, 4) if decided else None,
            "realised_eur_30d": round(realised, 2), **states}


class BaseStore:
    def is_executable(self, shop: str, action: dict) -> bool:
        t = action.get("action_type")
        if t == "fix_size_chart":
            return bool((action.get("payload") or {}).get("chart_id"))
        if t == "add_fit_note":
            return "write_products" in self.granted_scopes(shop)
        return False

    def granted_scopes(self, shop: str) -> set:
        return set()

    def chart_for_product(self, shop: str, product_id: str, ds: Dataset, direction: str = "small") -> Optional[dict]:
        return None

    def _decide_row(self, row: dict, decision: str, reason: Optional[str], reason_code: Optional[str],
                    snooze_days: Optional[int], user_id: Optional[str]) -> dict:
        now = _now()
        if decision not in ("accept", "dismiss", "execute", "snooze"):
            raise DecisionError(400, "decision must be accept, dismiss, execute or snooze")
        if reason_code is not None and reason_code not in REASON_CODES:
            raise DecisionError(400, f"reason_code must be one of {', '.join(REASON_CODES)}")
        upd: dict[str, Any] = {"decided_at": _iso(now), "decided_by": user_id}
        if decision == "accept":
            upd["status"] = "accepted"
        elif decision == "dismiss":
            upd["status"] = "dismissed"
            code = reason_code or "other"
            upd["dismiss_reason"] = f"{code}: {reason}" if reason else code
        elif decision == "snooze":
            days = int(snooze_days or 7)
            if not 1 <= days <= 90:
                raise DecisionError(400, "snooze_days must be 1..90")
            payload = dict(row.get("payload") or {})
            payload["snoozed_at"] = _iso(now)              # no column for it; history dates it
            upd["payload"] = payload
            upd["snoozed_until"] = _iso(now + timedelta(days=days))
            upd["status"] = "snoozed"
            upd["decided_at"] = row.get("decided_at")      # a snooze is not a decision
        else:
            if not row.get("executable", self.is_executable(row.get("shop_domain"), row)):
                raise DecisionError(409, "This action can't be done automatically; accept it to mark it done")
            self.execute(row)
            upd["status"] = "executed"
            upd["executed_at"] = _iso(now)
        return upd

    def execute(self, row: dict) -> None:
        raise DecisionError(409, "execution not available")


# ------------------------------------------------------------------------------- memory

class MemoryStore(BaseStore):
    def __init__(self, scopes: Optional[set] = None, charts: Optional[dict] = None):
        self.signals: list[dict] = []
        self.actions: dict[str, dict] = {}
        self.outcomes: list[dict] = []
        self.model_runs: list[dict] = []
        self.stats: dict[tuple, dict] = {}
        self.scopes = scopes or set()
        self.charts = charts or {}          # product_id -> chart dict (tests)
        self.executed: list[dict] = []
        self.runs: list[dict] = []

    # ---- run markers (the 2-per-hour limit lives in the store, not in a worker's memory)
    def count_runs_since(self, shop: str, since: datetime) -> int:
        return sum(1 for r in self.runs if r["shop_domain"] == shop and parse_ts(r["started_at"]) >= since)

    def start_run(self, shop: str, run_id: str) -> None:
        self.runs.append({"shop_domain": shop, "run_id": run_id, "status": "running", "started_at": _iso(_now()),
                          "n_signals": None, "n_actions": None})

    def finish_run(self, shop: str, run_id: str, status: str, n_signals=None, n_actions=None, error=None) -> None:
        for r in self.runs:
            if r["shop_domain"] == shop and r["run_id"] == run_id:
                r.update({"status": status, "n_signals": n_signals, "n_actions": n_actions, "error": error,
                          "finished_at": _iso(_now())})

    def get_run(self, shop: str, run_id: str) -> Optional[dict]:
        return next((dict(r) for r in self.runs if r["shop_domain"] == shop and r["run_id"] == run_id), None)

    def granted_scopes(self, shop):
        return self.scopes

    def chart_for_product(self, shop, product_id, ds, direction="small"):
        c = self.charts.get(product_id)
        return chart_change(c["chart_id"], c["size_chart"], direction=direction) if c else None

    def execute(self, row):
        self.executed.append(copy.deepcopy(row))

    def action_history(self, shop: str) -> list[dict]:
        out = []
        for a in self.actions.values():
            if a["shop_domain"] == shop:
                h = dict(a); h["outcomes"] = [o for o in self.outcomes if o["action_id"] == a["id"]]
                out.append(h)
        return out

    def save_run(self, shop: str, result: dict, ds: Dataset, stats_rows: list[dict]) -> None:
        now = _now()
        sig_ids = {}
        for s in result["signals"]:
            sid = str(uuid.uuid4())
            self.signals.append({"id": sid, "shop_domain": shop, "run_id": result["run_id"],
                                 "window_start": result["window"]["start"], "window_end": result["window"]["end"],
                                 "created_at": _iso(now), **{k: s[k] for k in ("kind", "subject_type", "subject_id",
                                                                              "metrics", "evidence_n", "confidence")}})
            sig_ids[f"{s['kind']}:{s['subject_id']}"] = sid
        by_key = {a["dedupe_key"]: a for a in self.actions.values() if a["shop_domain"] == shop}
        seen = set()
        for a in result["actions"]:
            seen.add(a["dedupe_key"])
            ex = by_key.get(a["dedupe_key"])
            refresh, status = merge_status(ex, now)
            if ex is None:
                ex = {"id": str(uuid.uuid4()), "shop_domain": shop, "dedupe_key": a["dedupe_key"],
                      "created_at": _iso(now), "decided_at": None, "decided_by": None, "dismiss_reason": None,
                      "executed_at": None}
                self.actions[ex["id"]] = ex
            if refresh:
                ex.update({k: a[k] for k in ACTION_FIELDS})
                ex["executable"] = a.get("executable", False)
                ex["signal_id"] = sig_ids.get(f"{a['signal']['kind']}:{a['signal']['subject_id']}")
            ex["status"] = status
            ex["updated_at"] = _iso(now)
        for ex in by_key.values():
            if ex["dedupe_key"] not in seen and ex["status"] == "proposed":
                ex["status"] = "expired"
        for o in result["outcomes"]:
            if o.get("action_id") in self.actions:
                # one row per (action, metric), replaced each run (review #16)
                self.outcomes = [x for x in self.outcomes
                                 if not (x["action_id"] == o["action_id"] and x["metric"] == o["metric"])]
                self.outcomes.append({"id": len(self.outcomes) + 1, "measured_at": _iso(now), **o})
        for m in result["model_runs"]:
            self.model_runs.append({"id": str(uuid.uuid4()), "trained_at": _iso(now), **m})
        for r in stats_rows:
            self.stats[(r["shop_domain"], r["shopper_key"])] = r

    def list_actions(self, shop: str, status: str = "proposed") -> list[dict]:
        rows = [a for a in self.actions.values() if a["shop_domain"] == shop and (status == "all" or a["status"] == status)]
        sigs = {s["id"]: s for s in self.signals}
        out = []
        for a in sorted(rows, key=lambda a: -float(a.get("priority") or 0)):
            r = dict(a)
            r["signal"] = sigs.get(a.get("signal_id"))
            r["outcomes"] = [o for o in self.outcomes if o["action_id"] == a["id"]]
            out.append(r)
        return out

    def get_action(self, shop: str, action_id: str) -> Optional[dict]:
        a = self.actions.get(action_id)
        return a if a and a["shop_domain"] == shop else None

    def decide(self, shop, action_id, decision, reason=None, reason_code=None, snooze_days=None, user_id=None):
        a = self.get_action(shop, action_id)
        if a is None:
            raise DecisionError(404, "Action not found")
        a.update(self._decide_row(a, decision, reason, reason_code, snooze_days, user_id))
        return [x for x in self.list_actions(shop, "all") if x["id"] == action_id][0]

    def list_signals(self, shop: str, kind: Optional[str] = None) -> list[dict]:
        rows = [s for s in self.signals if s["shop_domain"] == shop]
        if not rows:
            return []
        last = rows[-1]["run_id"]
        return [s for s in rows if s["run_id"] == last and (not kind or s["kind"] == kind)]

    def list_model_runs(self, shop: str) -> list[dict]:
        return list(reversed([m for m in self.model_runs if m.get("shop_domain") == shop]))


# ------------------------------------------------------------------------------- supabase

HISTORY_COLUMNS = ["id", "action_type", "status", "decided_at", "executed_at", "dedupe_key", "dismiss_reason",
                   "payload", "snoozed_until"]


def load_action_history(client, shop: str) -> list[dict]:
    """Every brand_actions row of the shop with what the engine needs to respect the brand's
    answers (dismiss_reason, snoozed_until), plus their outcomes. The ONE loader both production
    paths use (round 3, I1: the source's own loader left dismiss_reason and snoozed_until out, so
    dismissals and snoozes were ignored in production). snoozed_until falls back to the payload
    when the column is not there yet."""
    cols = present(client, "brand_actions", HISTORY_COLUMNS)
    rows = (client.table("brand_actions").select(",".join(cols)).eq("shop_domain", shop).execute().data or [])
    ids = [r["id"] for r in rows if r.get("status") in ("accepted", "executed")]
    outs: dict[str, list] = {}
    for i in range(0, len(ids), 100):
        for o in (client.table("action_outcomes").select("*").in_("action_id", ids[i:i + 100]).execute().data or []):
            outs.setdefault(o["action_id"], []).append(o)
    for r in rows:
        r.setdefault("snoozed_until", (r.get("payload") or {}).get("snoozed_until"))
        r["outcomes"] = outs.get(r["id"], [])
    return rows


def _missing(exc: Exception) -> bool:
    s = str(exc)
    return "PGRST205" in s or "42P01" in s or "does not exist" in s or "Could not find the table" in s


class TablesMissing(RuntimeError):
    pass


class SupabaseStore(BaseStore):
    def __init__(self, client=None):
        self._client = client

    @property
    def client(self):
        if self._client is None:
            from app.services.supabase import supabase_service
            self._client = supabase_service.client
        return self._client

    def _q(self, fn):
        try:
            return fn()
        except Exception as exc:
            if _missing(exc):
                raise TablesMissing("intelligence tables are not there yet (migration 013 not applied)") from exc
            raise

    # ---- run markers: model_runs rows with model = 'intelligence_run' (013 has no run table);
    # the 2-per-hour limit counts them, so it holds across workers and restarts (review #24).
    RUN_MODEL = "intelligence_run"

    def count_runs_since(self, shop: str, since: datetime) -> int:
        r = self._q(lambda: self.client.table("model_runs").select("id", count="exact").eq("shop_domain", shop)
                    .eq("model", self.RUN_MODEL).gte("trained_at", since.isoformat()).execute())
        return int(getattr(r, "count", None) or len(r.data or []))

    def start_run(self, shop: str, run_id: str) -> None:
        self._q(lambda: self.client.table("model_runs").insert({
            "shop_domain": shop, "model": self.RUN_MODEL, "n_train": 0, "n_valid": 0,
            "metrics": {"run_id": run_id, "status": "running"}, "beats_baseline": False, "promoted": False}).execute())

    def finish_run(self, shop: str, run_id: str, status: str, n_signals=None, n_actions=None, error=None) -> None:
        self._q(lambda: self.client.table("model_runs").update({"metrics": {
            "run_id": run_id, "status": status, "n_signals": n_signals, "n_actions": n_actions, "error": error}})
            .eq("shop_domain", shop).eq("model", self.RUN_MODEL).eq("metrics->>run_id", run_id).execute())

    def get_run(self, shop: str, run_id: str) -> Optional[dict]:
        r = self._q(lambda: self.client.table("model_runs").select("metrics,trained_at").eq("shop_domain", shop)
                    .eq("model", self.RUN_MODEL).eq("metrics->>run_id", run_id).limit(1).execute().data or [])
        if not r:
            return None
        m = r[0]["metrics"] or {}
        return {"run_id": run_id, "status": m.get("status"), "n_signals": m.get("n_signals"),
                "n_actions": m.get("n_actions"), "started_at": r[0].get("trained_at"), "error": m.get("error")}

    # ---- reads
    def action_history(self, shop: str) -> list[dict]:
        return self._q(lambda: load_action_history(self.client, shop))

    def granted_scopes(self, shop: str) -> set:
        try:
            r = self.client.table("brands").select("*").eq("shopify_domain", shop).limit(1).execute().data or []
            raw = (r[0].get("shopify_scopes") or r[0].get("scopes") or "") if r else ""
            if isinstance(raw, list):
                return set(raw)
            return {s.strip() for s in str(raw).split(",") if s.strip()}
        except Exception:
            return set()

    def chart_for_product(self, shop: str, product_id: str, ds: Dataset, direction: str = "small") -> Optional[dict]:
        """The brand_size_charts row that covers this product (product type, else category)."""
        p = ds.products.get(product_id) or {}
        cat = p.get("category")
        try:
            b = self.client.table("brands").select("id").eq("shopify_domain", shop).limit(1).execute().data or []
            if not b or not cat:
                return None
            rows = (self.client.table("brand_size_charts").select("id,category,product_types,size_chart")
                    .eq("brand_id", b[0]["id"]).eq("is_active", True).execute().data or [])
        except Exception:
            return None
        hit = next((r for r in rows if r.get("category") == cat), None)
        if not hit or not hit.get("size_chart"):
            return None
        return chart_change(hit["id"], hit["size_chart"], direction=direction)

    # ---- writes
    def _replace_outcomes(self, outs: list[dict]) -> None:
        """One row per (action_id, metric). Upsert on the unique index; without it (42P10, round 2
        of 013 missing) delete the old row and insert the new one."""
        cols = present(self.client, "action_outcomes", ["verdict", "realised_eur_low"])
        rows = [{k: v for k, v in o.items() if k not in ("verdict", "realised_eur_low") or k in cols} for o in outs]
        try:
            self.client.table("action_outcomes").upsert(rows, on_conflict="action_id,metric").execute()
        except Exception as exc:
            if "42P10" not in str(exc):
                raise
            for r in rows:
                (self.client.table("action_outcomes").delete().eq("action_id", r["action_id"])
                 .eq("metric", r["metric"]).execute())
            self.client.table("action_outcomes").insert(rows).execute()

    def save_run(self, shop: str, result: dict, ds: Dataset, stats_rows: list[dict]) -> None:
        """Signals, outcomes, model runs and shopper stats first; the brand-facing actions LAST, in
        one statement. If anything fails, this run's signals and model runs are deleted again, so a
        failed save never leaves a half-written run behind (round 3, I4)."""
        now = _now()
        c = self.client
        run_id = result["run_id"]
        model_ids: list = []
        try:
            sig_ids: dict[str, str] = {}
            rows = [{"shop_domain": shop, "run_id": run_id, "window_start": result["window"]["start"],
                     "window_end": result["window"]["end"],
                     **{k: s[k] for k in ("kind", "subject_type", "subject_id", "metrics", "evidence_n", "confidence")}}
                    for s in result["signals"]]
            for i in range(0, len(rows), 200):
                for r in self._q(lambda: c.table("brand_signals").insert(rows[i:i + 200]).execute().data or []):
                    sig_ids[f"{r['kind']}:{r['subject_id']}"] = r["id"]
            outs = [{**{k: o.get(k) for k in ("action_id", "metric", "baseline", "observed", "delta", "realised_eur",
                                              "realised_eur_low", "verdict", "n", "notes")}, "measured_at": _iso(now)}
                    for o in result["outcomes"] if o.get("action_id")]
            if outs:
                self._q(lambda: self._replace_outcomes(outs))
            mr = [{k: m.get(k) for k in ("shop_domain", "model", "n_train", "n_valid", "metrics", "beats_baseline",
                                         "promoted", "params", "feature_names")} for m in result["model_runs"]]
            if mr:
                model_ids = [r.get("id") for r in self._q(lambda: c.table("model_runs").insert(mr).execute().data or [])]
            for i in range(0, len(stats_rows), 500):
                self._q(lambda: c.table("shopper_brand_stats").upsert(
                    stats_rows[i:i + 500], on_conflict="shop_domain,shopper_key").execute())

            has_snooze = has_column(c, "brand_actions", "snoozed_until")
            sel = "id,dedupe_key,status,payload" + (",snoozed_until" if has_snooze else "")
            existing = {r["dedupe_key"]: r for r in self._q(lambda: c.table("brand_actions").select(sel)
                                                            .eq("shop_domain", shop).execute().data or [])}
            upserts, seen = [], set()
            for a in result["actions"]:
                seen.add(a["dedupe_key"])
                ex = existing.get(a["dedupe_key"])
                refresh, status = merge_status(ex, now)
                if not refresh:
                    continue
                row = {"shop_domain": shop, "dedupe_key": a["dedupe_key"], "status": status,
                       "signal_id": sig_ids.get(f"{a['signal']['kind']}:{a['signal']['subject_id']}"),
                       **{k: a[k] for k in ACTION_FIELDS}}
                row["payload"] = {**a["payload"], "executable": bool(a.get("executable"))}
                upserts.append(row)
            if upserts:
                self._q(lambda: c.table("brand_actions").upsert(upserts, on_conflict="shop_domain,dedupe_key").execute())
        except Exception:
            try:
                c.table("brand_signals").delete().eq("shop_domain", shop).eq("run_id", run_id).execute()
                for mid in model_ids:
                    if mid is not None:
                        c.table("model_runs").delete().eq("id", mid).execute()
            except Exception:
                logger.exception("intelligence: rollback of run %s failed", run_id)
            raise
        stale = [r["id"] for k, r in existing.items() if k not in seen and r.get("status") == "proposed"]
        for i in range(0, len(stale), 100):
            self._q(lambda: c.table("brand_actions").update({"status": "expired"}).in_("id", stale[i:i + 100]).execute())

    def list_actions(self, shop: str, status: str = "proposed") -> list[dict]:
        def q():
            b = self.client.table("brand_actions").select("*").eq("shop_domain", shop)
            if status != "all":
                b = b.eq("status", status)
            return b.order("priority", desc=True).limit(500).execute().data or []
        rows = self._q(q)
        sig_ids = list({r["signal_id"] for r in rows if r.get("signal_id")})
        sigs, outs = {}, {}
        for i in range(0, len(sig_ids), 100):
            for s in self._q(lambda: self.client.table("brand_signals").select("*").in_("id", sig_ids[i:i + 100]).execute().data or []):
                sigs[s["id"]] = s
        ids = [r["id"] for r in rows]
        for i in range(0, len(ids), 100):
            for o in self._q(lambda: self.client.table("action_outcomes").select("*").in_("action_id", ids[i:i + 100]).execute().data or []):
                outs.setdefault(o["action_id"], []).append(o)
        for r in rows:
            r["signal"] = sigs.get(r.get("signal_id"))
            r["outcomes"] = outs.get(r["id"], [])
            r["executable"] = bool((r.get("payload") or {}).get("executable"))
        return rows

    def get_action(self, shop: str, action_id: str) -> Optional[dict]:
        r = self._q(lambda: self.client.table("brand_actions").select("*").eq("shop_domain", shop)
                    .eq("id", action_id).limit(1).execute().data or [])
        if r:
            r[0]["executable"] = bool((r[0].get("payload") or {}).get("executable"))
        return r[0] if r else None

    def decide(self, shop, action_id, decision, reason=None, reason_code=None, snooze_days=None, user_id=None):
        row = self.get_action(shop, action_id)
        if row is None:
            raise DecisionError(404, "Action not found")
        row["shop_domain"] = shop
        upd = self._decide_row(row, decision, reason, reason_code, snooze_days, user_id)
        if "snoozed_until" in upd and not has_column(self.client, "brand_actions", "snoozed_until"):
            upd["payload"] = {**(upd.get("payload") or row.get("payload") or {}), "snoozed_until": upd.pop("snoozed_until")}
        self._q(lambda: self.client.table("brand_actions").update(upd).eq("id", action_id).eq("shop_domain", shop).execute())
        return next(a for a in self.list_actions(shop, "all") if a["id"] == action_id)

    def _brand_id(self, shop: str) -> Optional[str]:
        from app.api.deps import normalize_shop_domain
        want = normalize_shop_domain(shop)
        rows = self.client.table("brands").select("id,shopify_domain").eq("shopify_domain", want).limit(1).execute().data or []
        return str(rows[0]["id"]) if rows else None

    def execute(self, row: dict) -> None:
        """fix_size_chart: rewrite our own brand_size_charts row, only one belonging to the brand of
        the shop the action is for (review #23: the chart was looked up and updated by chart_id
        alone). add_fit_note needs the Admin API with write_products, which no shop has granted
        (the app scope is read_orders), so it is refused before it gets here."""
        p = row.get("payload") or {}
        if row.get("action_type") == "fix_size_chart" and p.get("chart_id") and p.get("changes"):
            brand_id = self._brand_id(row.get("shop_domain") or "")
            if not brand_id:
                raise DecisionError(409, "No brand for this store")
            cur = (self.client.table("brand_size_charts").select("size_chart").eq("id", p["chart_id"])
                   .eq("brand_id", brand_id).limit(1).execute().data)
            if not cur:
                raise DecisionError(409, "That size chart is not one of yours")
            chart = dict(cur[0]["size_chart"] or {})
            for ch in p["changes"]:
                s = ch["size"].lower()
                key = s if s in chart else ch["size"]
                entry = dict(chart.get(key) or {})
                if entry.get(ch["field"]) != ch["from_cm"]:
                    raise DecisionError(409, "The size chart changed since this was proposed; run again")
                entry[ch["field"]] = ch["to_cm"]
                chart[key] = entry
            (self.client.table("brand_size_charts").update({"size_chart": chart}).eq("id", p["chart_id"])
             .eq("brand_id", brand_id).execute())
            return
        raise DecisionError(409, "This action can't be done automatically; accept it to mark it done")

    def list_signals(self, shop: str, kind: Optional[str] = None) -> list[dict]:
        last = self._q(lambda: self.client.table("brand_signals").select("run_id").eq("shop_domain", shop)
                       .order("created_at", desc=True).limit(1).execute().data or [])
        if not last:
            return []
        def q():
            b = self.client.table("brand_signals").select("*").eq("shop_domain", shop).eq("run_id", last[0]["run_id"])
            if kind:
                b = b.eq("kind", kind)
            return b.execute().data or []
        return self._q(q)

    def list_model_runs(self, shop: str) -> list[dict]:
        return self._q(lambda: self.client.table("model_runs").select("*").eq("shop_domain", shop)
                       .neq("model", self.RUN_MODEL).order("trained_at", desc=True).limit(100).execute().data or [])


def chart_change(chart_id: str, size_chart: dict, field: str = "chest", direction: str = "small") -> Optional[dict]:
    """Half a size on every size: a product that runs small gets each size's value moved
    halfway toward the next smaller size's (the garment measures smaller than the chart says);
    runs large, the other way. Conservative on purpose; the outcome measurement tells whether a
    second step is needed."""
    from app.services.intelligence.data import norm_size, size_sort_key
    sizes = sorted(size_chart, key=lambda s: size_sort_key(norm_size(s) or s))
    vals = [(s, (size_chart[s] or {}).get(field)) for s in sizes]
    vals = [(s, v) for s, v in vals if isinstance(v, (int, float))]
    if len(vals) < 2:
        return None
    changes = []
    for i, (s, v) in enumerate(vals):
        step = (v - vals[i - 1][1]) if i > 0 else (vals[1][1] - v)
        sign = -1 if direction == "small" else 1
        changes.append({"size": norm_size(s), "field": field, "from_cm": v, "to_cm": round(v + sign * step / 2, 1)})
    first = changes[len(changes) // 2]
    return {"chart_id": chart_id, "size": first["size"], "field": field, "from_cm": first["from_cm"],
            "to_cm": first["to_cm"], "changes": changes}
