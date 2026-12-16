"""
Test harness for the collection + attribution layer.

FakeClient is an in-memory stand-in for the supabase-py PostgREST client, so the real
SupabaseService methods (queries, fallbacks, the redact cascade) run under test. It mirrors
the parts of migration 013 the code depends on: the analytics_events -> tryon_sessions FK,
the return refund_id unique index (006), order_lines' unique key and attribution CHECK,
session_body_inputs CHECKs, and (with legacy=True) a database where 013 is not applied yet.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import itertools
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND))
FIXTURES = Path(__file__).resolve().parent / "fixtures"

SHOP = "la-fam-ams.myshopify.com"
WEBHOOK_SECRET = "test-webhook-secret"
PEPPER = "test-pepper"

# tryon_sessions / analytics_events columns that only exist once 013 is applied.
NEW_COLUMNS = {
    "tryon_sessions": {
        "visitor_id", "product_handle", "shopify_product_id", "source", "device_class", "os", "browser",
        "viewport", "connection_type", "locale", "timezone", "local_hour", "local_weekday",
        "referrer_host", "utm", "is_returning", "consent_analytics", "is_minor",
    },
    "analytics_events": {"visitor_id", "product_handle"},
}
NEW_TABLES = {
    "order_lines", "session_body_inputs", "consent_log", "interaction_points", "product_attributes",
    "shopper_brand_stats", "checkout_links", "brand_signals", "brand_actions", "model_runs",
    "compliance_requests", "pipeline_job_runs", "shopify_client_links",
}
UNIQUE = {
    "order_lines": ("shop_domain", "order_id", "line_id"),
    "session_body_inputs": ("session_id",),
    "checkout_links": ("shop_domain", "checkout_token"),
    "product_attributes": ("shop_domain", "product_id"),
    "shopify_client_links": ("shop_domain", "client_id", "visitor_id"),
}


# Primary keys / unique indexes enforced on INSERT (013).
INSERT_KEYS = {
    "checkout_links": ("shop_domain", "checkout_token"),
    "pipeline_job_runs": ("job",),
    "compliance_requests": ("shop_domain", "topic", "request_id"),  # partial: request_id not null
}


class APIError(Exception):
    pass


def _get(row: dict, col: str):
    if "->>" in col:
        base, key = col.split("->>", 1)
        v = (row.get(base) or {}).get(key)
        return None if v is None else str(v)
    return row.get(col)


def _cmp(a, b):
    return str(a) if a is not None else None, str(b) if b is not None else None


class Result:
    def __init__(self, data):
        self.data = data


class Query:
    def __init__(self, client: "FakeClient", table: str):
        self.c, self.table = client, table
        self.op, self.payload, self.filters = "select", None, []
        self._order, self._limit, self._single, self.on_conflict = None, None, False, None

    # builders
    def select(self, *cols, **_):
        self.op = "select"
        cols = ",".join(cols)
        self._check_columns([c.strip() for c in cols.split(",") if c.strip() and c.strip() != "*"])
        return self

    def insert(self, payload):
        self.op, self.payload = "insert", payload
        return self

    def upsert(self, payload, on_conflict=None, **_):
        self.op, self.payload, self.on_conflict = "upsert", payload, on_conflict
        return self

    def update(self, payload):
        self.op, self.payload = "update", payload
        return self

    def delete(self):
        self.op = "delete"
        return self

    def eq(self, col, val):
        self.filters.append(lambda r: _cmp(_get(r, col), val)[0] == _cmp(_get(r, col), val)[1])
        return self

    def ilike(self, col, pattern):
        # PostgREST ilike; only wildcard-free patterns are used (shop domains), i.e. a
        # case-insensitive equality.
        assert "%" not in pattern and "*" not in pattern
        self.filters.append(lambda r: _get(r, col) is not None and str(_get(r, col)).lower() == str(pattern).lower())
        return self

    def in_(self, col, vals):
        vals = {str(v) for v in vals}
        self.filters.append(lambda r: _get(r, col) is not None and str(_get(r, col)) in vals)
        return self

    def ilike(self, col, pattern):
        assert "%" not in pattern and "_" not in pattern, "only exact case-insensitive matches are used"
        self.filters.append(lambda r: str(_get(r, col) or "").lower() == pattern.lower())
        return self

    def is_(self, col, val):
        assert val == "null"
        self.filters.append(lambda r: _get(r, col) is None)
        return self

    def gte(self, col, val):
        self.filters.append(lambda r: _get(r, col) is not None and str(_get(r, col)) >= str(val))
        return self

    def lt(self, col, val):
        self.filters.append(lambda r: _get(r, col) is not None and str(_get(r, col)) < str(val))
        return self

    def lte(self, col, val):
        self.filters.append(lambda r: _get(r, col) is not None and str(_get(r, col)) <= str(val))
        return self

    def order(self, col, desc=False):
        self._order = (col, desc)
        return self

    def limit(self, n):
        self._limit = n
        return self

    def single(self):
        self._single = True
        return self

    # schema checks
    def _check_table(self):
        if self.c.legacy and self.table in NEW_TABLES:
            raise APIError(f'relation "{self.table}" does not exist')

    def _check_columns(self, cols):
        if self.c.legacy:
            missing = [c for c in cols if c.split("->>")[0] in NEW_COLUMNS.get(self.table, set())]
            if missing:
                raise APIError(f"{{'code': 'PGRST204', 'message': \"Could not find the '{missing[0]}' column\"}}")

    def _check_row(self, row):
        self._check_columns(list(row.keys()))
        t = self.table
        if t == "analytics_events":
            sid = row.get("session_id")
            if sid and not any(str(s["id"]) == str(sid) for s in self.c.tables["tryon_sessions"]):
                raise APIError("insert or update on table analytics_events violates foreign key constraint")
            if row.get("event_type") == "return":
                rid = (row.get("event_data") or {}).get("refund_id")
                for r in self.c.tables[t]:
                    if r.get("event_type") == "return" and r.get("shop_domain") == row.get("shop_domain") \
                            and (r.get("event_data") or {}).get("refund_id") == rid:
                        raise APIError("duplicate key value violates unique constraint")
        if t == "order_lines":
            assert row.get("ordered_at"), "order_lines.ordered_at is NOT NULL"
            assert row.get("attribution", "none") in ("line_property", "cart_session", "visitor", "inferred", "none")
            assert row.get("shop_domain") and row.get("order_id") and row.get("line_id")
            if row.get("session_id"):
                uuid.UUID(str(row["session_id"]))
        if t == "session_body_inputs":
            if row.get("gender") is not None:
                assert row["gender"] in ("female", "male", "other")
            if row.get("height_cm") is not None:
                assert 120 <= row["height_cm"] <= 230
            if row.get("weight_kg") is not None:
                assert 30 <= row["weight_kg"] <= 250
            if row.get("age_band") is not None:
                assert row["age_band"] in ("18-24", "25-34", "35-44", "45-54", "55-64", "65+"), "CHECK age_band"
            if row.get("fit_preference") is not None:
                assert row["fit_preference"] in ("tight", "regular", "loose"), "CHECK fit_preference"
            assert row.get("source") in ("quiz", "passport", "measure")
        if t == "interaction_points":
            assert row["surface"] in ("pdp", "size_finder", "viewer", "ar")
            assert row["kind"] in ("click", "tap", "hover", "scroll", "dwell", "rotate", "zoom", "open", "close", "size_chart_view")
            assert "ip_address" not in row
        if t == "checkout_links":
            assert row.get("checkout_token")  # visitor_id nullable since round 3 (N7)

    def _matches(self, r):
        return all(f(r) for f in self.filters)

    def execute(self):
        self._check_table()
        rows = self.c.tables[self.table]
        if self.op == "select":
            out = [copy.deepcopy(r) for r in rows if self._matches(r)]
            if self._order:
                col, desc = self._order
                out.sort(key=lambda r: str(_get(r, col) or ""), reverse=desc)
            if self._limit is not None:
                out = out[: self._limit]
            if self._single:
                if len(out) != 1:
                    raise APIError("JSON object requested, multiple (or no) rows returned")
                return Result(out[0])
            return Result(out)
        if self.op in ("insert", "upsert"):
            payload = self.payload if isinstance(self.payload, list) else [self.payload]
            out = []
            for row in payload:
                row = copy.deepcopy(row)
                self._check_row(row)
                key = UNIQUE.get(self.table) if self.op == "upsert" else None
                pk = INSERT_KEYS.get(self.table) if self.op == "insert" else None
                if pk and all(row.get(k) is not None for k in pk) and \
                        any(all(str(r.get(k)) == str(row.get(k)) for k in pk) for r in rows):
                    raise APIError(f"duplicate key value violates unique constraint {self.table}_pkey")
                existing = None
                if key:
                    existing = next((r for r in rows if all(str(r.get(k)) == str(row.get(k)) for k in key)), None)
                if existing is not None:
                    existing.update(row)
                    existing["updated_at"] = self.c.now()
                    out.append(copy.deepcopy(existing))
                    continue
                if self.table in ("tryon_sessions", "analytics_events") and "id" not in row:
                    row["id"] = str(uuid.uuid4())
                elif "id" not in row and self.table not in ("session_body_inputs", "checkout_links", "product_attributes",
                                                            "pipeline_job_runs", "shopify_client_links"):
                    row["id"] = next(self.c.ids)
                row.setdefault("created_at", self.c.now())
                if self.table == "order_lines":
                    for k, v in (("returned_qty", 0), ("attribution", "none"), ("is_bracketed", False)):
                        row.setdefault(k, v)
                if self.table == "tryon_sessions" and not self.c.legacy:
                    row.setdefault("is_minor", False)  # 013: NOT NULL DEFAULT false
                if self.table == "compliance_requests":
                    row.setdefault("status", "pending")
                    row.setdefault("attempts", 0)
                rows.append(row)
                out.append(copy.deepcopy(row))
            return Result(out)
        if self.op == "update":
            self._check_columns(list(self.payload.keys()))
            out = []
            for r in rows:
                if self._matches(r):
                    r.update(copy.deepcopy(self.payload))
                    out.append(copy.deepcopy(r))
            return Result(out)
        if self.op == "delete":
            keep, gone = [], []
            for r in rows:
                (gone if self._matches(r) else keep).append(r)
            self.c.tables[self.table] = keep
            if self.table == "brand_actions":
                ids = {g["id"] for g in gone}
                self.c.tables["action_outcomes"] = [o for o in self.c.tables["action_outcomes"] if o.get("action_id") not in ids]
            return Result(copy.deepcopy(gone))
        raise AssertionError(self.op)


class FakeClient:
    def __init__(self, legacy: bool = False):
        from collections import defaultdict
        self.tables: dict[str, list] = defaultdict(list)
        self.legacy = legacy
        self.ids = itertools.count(1)
        self.rpc_calls: list[str] = []

    @staticmethod
    def now():
        return datetime.now(timezone.utc).isoformat()

    def table(self, name):
        return Query(self, name)

    def rpc(self, name, params=None):
        client = self

        class _Rpc:
            def execute(self_inner):
                if client.legacy:
                    raise APIError(f"function {name} does not exist")
                client.rpc_calls.append(name)
                return Result({"interaction_points": 0})
        return _Rpc()

    # the code under test never calls these here
    @property
    def storage(self):  # pragma: no cover
        raise AssertionError("storage not expected")


def load_fixture(name: str):
    return json.loads((FIXTURES / name).read_text())


def sign(body: bytes) -> str:
    return base64.b64encode(hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).digest()).decode()


@pytest.fixture
def fake_db(monkeypatch):
    from app.services.supabase import supabase_service
    db = FakeClient()
    db.tables["brands"].append({"id": "a3e127f6-d606-44ae-9d9d-779e8c82c2ec", "shopify_domain": SHOP, "name": "La Fam"})
    monkeypatch.setattr(supabase_service, "client", db)
    return db


@pytest.fixture
def app_client(fake_db, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api import deps
    from app.api.routes import events
    from app.config import get_settings
    import app.main as main

    monkeypatch.setattr(deps, "_webhook_hmac_secrets", lambda: [WEBHOOK_SECRET])
    monkeypatch.setattr(get_settings(), "data_hash_pepper", PEPPER)
    events.limiter.reset()
    events._KNOWN_SHOPS.clear()
    events._MINOR_SESSIONS.clear()
    events._SESSION_INFO.clear()
    events._PIXEL_IGNORED = 0
    return TestClient(main.app)


def post_webhook(client, path: str, payload, topic: str, shop: str = SHOP):
    body = json.dumps(payload).encode()
    return client.post(
        f"/api/webhooks/shopify/{path}",
        content=body,
        headers={"X-Shopify-Hmac-Sha256": sign(body), "X-Shopify-Topic": topic,
                 "X-Shopify-Shop-Domain": shop, "Content-Type": "application/json"},
    )


def mark_consented(order: dict) -> dict:
    """What the consent-aware widget writes: _tryon_c=1 next to every line's session id
    (review 2026-12-08, R4-1). The real fixtures come from la-fam-11, which wrote none."""
    for li in order.get("line_items") or []:
        props = li.setdefault("properties", [])
        if any(p.get("name") == "_tryon_session_id" for p in props):
            props.append({"name": "_tryon_c", "value": "1"})
    return order


def seed_linked_sessions(db: FakeClient) -> dict:
    """The two real sessions the linked orders point at, with their real events."""
    data = load_fixture("sessions_linked.json")
    for sid, d in data.items():
        db.tables["tryon_sessions"].append(dict(d["session"]))
        for e in d["events"]:
            db.tables["analytics_events"].append({"id": str(uuid.uuid4()), "session_id": sid, "shop_domain": SHOP, **e})
    return data
