"""A small in-memory stand-in for the supabase-py client, faithful where the engine depends on it:
column projection (a select that leaves a column out does not return it), missing tables
(PGRST205), missing columns (42703), a missing unique index for upserts (42P10), insert / upsert /
update / delete with eq / neq / in_ / gte / lte filters, order, range, limit, count."""
from __future__ import annotations

import copy
import itertools
import uuid


class APIError(Exception):
    pass


class Res:
    def __init__(self, data, count=None):
        self.data = data
        self.count = count


class Q:
    def __init__(self, db: "FakeDB", name: str):
        self.db, self.name = db, name
        self.filters, self.op, self.payload, self.cols = [], "select", None, "*"
        self.n = None; self.lo = None; self.hi = None; self.count = None; self.on_conflict = None

    # ---- builders
    def select(self, cols="*", count=None):
        self.cols, self.count = cols, count
        self.db.selects.append((self.name, cols))
        return self

    def insert(self, rows):
        self.op, self.payload = "insert", rows; return self

    def upsert(self, rows, on_conflict=None):
        self.op, self.payload, self.on_conflict = "upsert", rows, on_conflict; return self

    def update(self, d):
        self.op, self.payload = "update", d; return self

    def delete(self):
        self.op = "delete"; return self

    def eq(self, c, v):
        self.filters.append(("eq", c, v)); return self

    def neq(self, c, v):
        self.filters.append(("neq", c, v)); return self

    def gte(self, c, v):
        self.filters.append(("gte", c, v)); return self

    def lte(self, c, v):
        self.filters.append(("lte", c, v)); return self

    def in_(self, c, vs):
        self.filters.append(("in", c, list(vs))); return self

    def order(self, *a, **k):
        return self

    def limit(self, n):
        self.n = n; return self

    def range(self, lo, hi):
        self.lo, self.hi = lo, hi; return self

    # ---- execution
    def _table(self):
        if self.name not in self.db.tables:
            raise APIError(f"{{'code': 'PGRST205', 'message': \"Could not find the table 'public.{self.name}'\"}}")
        return self.db.tables[self.name]

    def _check_cols(self, cols):
        known = self.db.columns.get(self.name)
        if known is None:
            return
        for c in cols:
            base = c.split("->>")[0]
            if base not in known:
                raise APIError(f"{{'code': '42703', 'message': 'column {self.name}.{base} does not exist'}}")

    def _match(self, r):
        for op, c, v in self.filters:
            if "->>" in c:
                col, key = c.split("->>")
                val = (r.get(col) or {}).get(key)
            else:
                val = r.get(c)
            if op == "eq" and val != v: return False
            if op == "neq" and val == v: return False
            if op == "gte" and not (val is not None and str(val) >= str(v)): return False
            if op == "lte" and not (val is not None and str(val) <= str(v)): return False
            if op == "in" and val not in v: return False
        return True

    def execute(self):
        rows = self._table()
        self._check_cols([c for op, c, v in self.filters])
        if self.db.fail_on and (self.name, self.op) in self.db.fail_on:
            raise APIError(f"injected failure on {self.op} {self.name}")
        if self.op == "select":
            cols = [c.strip() for c in self.cols.split(",")] if self.cols != "*" else None
            if cols:
                self._check_cols(cols)
            hit = [r for r in rows if self._match(r)]
            total = len(hit)
            if self.lo is not None:
                hit = hit[self.lo:self.hi + 1]
            if self.n is not None:
                hit = hit[: self.n]
            out = [copy.deepcopy(r) if cols is None else {c: copy.deepcopy(r.get(c)) for c in cols} for r in hit]
            return Res(out, total if self.count else None)
        payload = self.payload if isinstance(self.payload, list) else [self.payload]
        if self.op in ("insert", "upsert"):
            for p in payload:
                self._check_cols(list(p))
            if self.op == "upsert" and self.on_conflict and (self.name, self.on_conflict) not in self.db.unique:
                raise APIError("{'code': '42P10', 'message': 'there is no unique or exclusion constraint matching "
                               "the ON CONFLICT specification'}")
            out = []
            for p in payload:
                p = dict(p)
                if self.op == "upsert" and self.on_conflict:
                    keys = [k.strip() for k in self.on_conflict.split(",")]
                    ex = next((r for r in rows if all(r.get(k) == p.get(k) for k in keys)), None)
                    if ex is not None:
                        ex.update(p); out.append(copy.deepcopy(ex)); continue
                p.setdefault("id", str(uuid.uuid4()) if self.name != "action_outcomes" else next(self.db.seq))
                rows.append(p); out.append(copy.deepcopy(p))
            return Res(out)
        if self.op == "update":
            self._check_cols(list(self.payload))
            hit = [r for r in rows if self._match(r)]
            for r in hit:
                r.update(copy.deepcopy(self.payload))
            return Res([copy.deepcopy(r) for r in hit])
        if self.op == "delete":
            keep = [r for r in rows if not self._match(r)]
            gone = [r for r in rows if self._match(r)]
            rows[:] = keep
            return Res(gone)
        raise AssertionError(self.op)


class FakeDB:
    def __init__(self, tables: dict, columns: dict | None = None, unique: set | None = None, fail_on: set | None = None):
        self.tables = tables
        self.columns = columns or {}
        self.unique = unique or set()
        self.fail_on = fail_on or set()
        self.selects: list = []
        self.seq = itertools.count(1)

    def table(self, name):
        return Q(self, name)

    def rpc(self, *a, **k):
        raise AssertionError("no rpc in tests")
