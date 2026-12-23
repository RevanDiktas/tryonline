"""A login can read a store shared with it (brand_members) but cannot change it."""
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.api import deps

OWNER = "00000000-0000-0000-0000-0000000000aa"
VIEWER = "00000000-0000-0000-0000-0000000000bb"
NOBODY = "00000000-0000-0000-0000-0000000000cc"
LAFAM = "la-fam-ams.myshopify.com"
RAMIN = "ph2360-eq.myshopify.com"


class Q:
    def __init__(self, db, table):
        self.db, self.table, self.filters = db, table, []

    def select(self, *_):
        return self

    def eq(self, col, val):
        self.filters.append(lambda r: str(r.get(col)) == str(val))
        return self

    def in_(self, col, vals):
        vals = {str(v) for v in vals}
        self.filters.append(lambda r: str(r.get(col)) in vals)
        return self

    def execute(self):
        if self.table not in self.db:
            raise Exception("relation \"public.%s\" does not exist" % self.table)
        rows = [r for r in self.db[self.table] if all(f(r) for f in self.filters)]
        return type("R", (), {"data": rows})()


class FakeClient:
    def __init__(self, db):
        self.db = db

    def table(self, name):
        return Q(self.db, name)


def _db(with_members=True):
    db = {"brands": [
        {"id": "b-lafam", "name": "la fam", "shopify_domain": LAFAM, "user_id": OWNER},
        {"id": "b-ramin", "name": "RaminStudios", "shopify_domain": RAMIN, "user_id": VIEWER},
    ]}
    if with_members:
        db["brand_members"] = [{"brand_id": "b-lafam", "user_id": VIEWER, "role": "viewer"}]
    return db


@pytest.fixture
def app_for(monkeypatch):
    from app.services import supabase as S

    def make(user, db):
        monkeypatch.setattr(S.supabase_service, "client", FakeClient(db))
        deps._brand_scope_cache.clear()
        app = FastAPI()

        @app.get("/read")
        def read(shop: str = Depends(deps.get_brand_shop)):
            return {"shop": shop}

        @app.post("/write")
        def write(shop: str = Depends(deps.get_brand_owner_shop)):
            return {"shop": shop}

        app.dependency_overrides[deps.get_current_user_id] = lambda: user
        return TestClient(app)
    return make


def test_viewer_reads_shared_store_and_own(app_for):
    c = app_for(VIEWER, _db())
    assert c.get("/read", params={"shop": LAFAM}).json() == {"shop": LAFAM}
    assert c.get("/read", params={"shop": RAMIN}).json() == {"shop": RAMIN}
    assert c.get("/read").status_code == 400            # two stores: must say which


def test_viewer_cannot_change_shared_store(app_for):
    c = app_for(VIEWER, _db())
    assert c.post("/write", params={"shop": LAFAM}).status_code == 403
    assert c.post("/write", params={"shop": RAMIN}).json() == {"shop": RAMIN}   # own store still works


def test_owner_unchanged(app_for):
    c = app_for(OWNER, _db())
    assert c.get("/read").json() == {"shop": LAFAM}
    assert c.post("/write").json() == {"shop": LAFAM}


def test_stranger_gets_nothing(app_for):
    c = app_for(NOBODY, _db())
    assert c.get("/read", params={"shop": LAFAM}).status_code == 403


def test_works_before_migration(app_for):
    c = app_for(OWNER, _db(with_members=False))
    assert c.get("/read").json() == {"shop": LAFAM}
    c = app_for(VIEWER, _db(with_members=False))
    assert c.get("/read", params={"shop": LAFAM}).status_code == 403


def test_viewer_only_login(app_for):
    db = _db()
    db["brands"] = [b for b in db["brands"] if b["id"] == "b-lafam"]
    c = app_for(VIEWER, db)
    assert c.get("/read").json() == {"shop": LAFAM}     # one store, no ?shop= needed
    assert c.post("/write").status_code == 403
