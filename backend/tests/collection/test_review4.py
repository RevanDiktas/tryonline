"""Fourth review (2026-12-08): reproductions written before the fixes.

R4-1  the live la-fam-11 cart writes _tryon_session_id on every line, consent or not, so a
      line property alone is not consent evidence. New widget lines carry a consent marker
      (_tryon_c=1). Unmarked + consent unknown links only with a consent_log yes, or in the
      backfill's explicit legacy mode (history before the new extension; Revan 2026-12-08).
R4-2  a withdrawn cart visitor blocks the line-property path too, and a withdrawn visitor
      passed in blocks sessions that carry no visitor id of their own.
R4-3  inference (backfill) follows the same three-state consent rule.
R4-4  the consent lookup fails closed.
R4-6  orders/paid answers before writing order_lines, and retries the write.
R4-7  compliance requests that gave up never starve new ones; retries back off.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from tests.collection.conftest import SHOP, load_fixture, post_webhook
from app.services.collection import attribution as A

VID = "v_abcdefgh1234"
S1 = "11111111-1111-4111-8111-111111111111"
NOW = datetime(2026, 12, 5, tzinfo=timezone.utc)


def _order(marked: bool | None = None):
    order = load_fixture("order_18701940949322.json")  # one line, ordered 2026-11-29T17:42:46+01:00
    if marked is not None:
        props = order["line_items"][0]["properties"]
        props.append({"name": "_tryon_session_id", "value": S1})
        if marked:
            props.append({"name": "_tryon_c", "value": "1"})
    return order


def _pid(order):
    return str(order["line_items"][0]["product_id"])


def _sess(order, **kw):
    return {"id": S1, "shop_domain": SHOP, "shopify_product_id": _pid(order),
            "created_at": "2026-11-29T15:00:00+00:00", "is_minor": False} | kw


def _withdrawn_cart(order):
    order["note_attributes"] = (order.get("note_attributes") or []) + [{"name": "_tryon_visitor_id", "value": VID}]
    return order


# ---------------------------------------------------------------- R4-1 consent marker

def test_r4_1_marked_line_with_unknown_consent_links():
    order = _order(marked=True)
    [row] = A.build_order_lines(order, {S1: _sess(order, consent_analytics=None)}, [], NOW, shop_domain=SHOP)
    assert row["attribution"] == "line_property"


def test_r4_1_unmarked_line_with_unknown_consent_links_same_cart():
    """Same-cart rule (2026-12-16): the bought line's own session id links, marker or not."""
    order = _order(marked=False)
    [row] = A.build_order_lines(order, {S1: _sess(order, consent_analytics=None)}, [], NOW, shop_domain=SHOP)
    assert row["attribution"] == "line_property" and row["session_id"] == S1


def test_r4_1_unmarked_line_refused_session_never_links():
    order = _order(marked=False)
    [row] = A.build_order_lines(order, {S1: _sess(order, consent_analytics=False)}, [], NOW, shop_domain=SHOP)
    assert row["attribution"] == "none" and row["session_id"] is None


def test_r4_1_unmarked_line_links_with_consent_log_yes():
    order = _withdrawn_cart(_order(marked=False))  # cart visitor, said yes
    [row] = A.build_order_lines(order, {S1: _sess(order, consent_analytics=None)}, [], NOW,
                                shop_domain=SHOP, consented_visitors={VID})
    assert row["attribution"] == "line_property"


def test_r4_1_unmarked_line_with_consented_session_links():
    order = _order(marked=False)
    [row] = A.build_order_lines(order, {S1: _sess(order, consent_analytics=True)}, [], NOW, shop_domain=SHOP)
    assert row["attribution"] == "line_property"


def test_r4_1_legacy_mode_links_unmarked_history():
    order = _order(marked=False)
    [row] = A.build_order_lines(order, {S1: _sess(order, consent_analytics=None)}, [], NOW,
                                shop_domain=SHOP, legacy_line_property=True)
    assert row["attribution"] == "line_property" and row["session_id"] == S1


def test_r4_1_legacy_mode_still_never_links_refusal_or_minor():
    order = _order(marked=False)
    for kw in ({"consent_analytics": False}, {"consent_analytics": None, "is_minor": True}):
        [row] = A.build_order_lines(order, {S1: _sess(order, **kw)}, [], NOW,
                                    shop_domain=SHOP, legacy_line_property=True)
        assert row["attribution"] == "none"


def test_r4_1_la_fam_old_extension_order_links_same_cart(app_client, fake_db):
    """la-fam-11 order through the webhook: no marker, consent unknown -> the line's own
    session links (same-cart rule, 2026-12-16)."""
    data = load_fixture("sessions_linked.json")
    for d in data.values():
        fake_db.tables["tryon_sessions"].append(dict(d["session"]) | {"consent_analytics": None})
    assert post_webhook(app_client, "orders-paid", load_fixture("order_18714998866250.json"),
                        "orders/paid").status_code == 200
    rows = {r["line_id"]: r for r in fake_db.tables["order_lines"]}
    assert rows["49651198361930"]["attribution"] == "line_property"


# ---------------------------------------------------------------- R4-2 withdrawal wins

@pytest.mark.parametrize("consent", [None, True])
@pytest.mark.parametrize("legacy", [False, True])
def test_r4_2_withdrawn_cart_visitor_blocks_line_property(consent, legacy):
    order = _withdrawn_cart(_order(marked=True))
    sess = _sess(order, consent_analytics=consent)  # no visitor_id of its own
    [row] = A.build_order_lines(order, {S1: sess}, [], NOW, shop_domain=SHOP,
                                withdrawn_visitors={VID}, legacy_line_property=legacy)
    assert row["attribution"] == "none" and row["session_id"] is None and row["visitor_id"] is None


def test_r4_2_session_eligible_checks_passed_visitor():
    sess = {"id": S1, "shop_domain": SHOP, "consent_analytics": True, "created_at": "2026-11-29T15:00:00+00:00"}
    assert A.session_eligible(sess, SHOP, NOW, withdrawn={VID}, visitor_id=VID) is False
    assert A.session_eligible(sess, SHOP, NOW, withdrawn={VID}, visitor_id="v_other12345") is True


# ---------------------------------------------------------------- R4-3 inference

def _backfill():
    import sys
    from tests.collection.conftest import BACKEND
    if str(BACKEND / "scripts") not in sys.path:
        sys.path.insert(0, str(BACKEND / "scripts"))
    import backfill_order_lines
    return backfill_order_lines


def _line():
    return {"ordered_at": "2026-11-29T16:42:46+00:00", "product_id": "42", "size_bought": "M", "title": "Tee"}


def _cand(**kw):
    return {"id": S1, "shop_domain": SHOP, "shopify_product_id": "42", "created_at": "2026-11-29T12:00:00+00:00",
            "added_to_cart": True, "sizes": ["m"], "is_minor": False, "visitor_id": VID} | kw


def test_r4_3_inference_needs_consent_evidence():
    assert A.infer_attribution(_line(), [_cand(consent_analytics=None)], {}, set()) is None
    assert A.infer_attribution(_line(), [_cand(consent_analytics=True)], {}, set())["session_id"] == S1
    assert A.infer_attribution(_line(), [_cand(consent_analytics=None)], {}, set(),
                               consented_visitors={VID})["session_id"] == S1
    assert A.infer_attribution(_line(), [_cand(consent_analytics=None)], {}, set(),
                               allow_unknown_consent=True)["session_id"] == S1


def test_r4_3_inference_skips_withdrawn_even_in_legacy():
    assert A.infer_attribution(_line(), [_cand(consent_analytics=True)], {}, set(),
                               withdrawn_visitors={VID}, allow_unknown_consent=True) is None


def test_r4_3_backfill_legacy_cutoff():
    """Same-cart rule (2026-12-16): unmarked line properties link whatever --legacy-until says."""
    B = _backfill()
    order = _order(marked=False)
    sessions = {S1: _sess(order, consent_analytics=None)}
    kw = dict(all_sessions=[], products={}, now=NOW, pepper=None)
    before = datetime(2026, 12, 1, tzinfo=timezone.utc)
    after = datetime(2026, 11, 1, tzinfo=timezone.utc)
    [row] = B.backfill_order(order, SHOP, sessions, claimed=set(), legacy_until=before, consent_rows=[], **kw)
    assert row["attribution"] == "line_property"
    [row] = B.backfill_order(order, SHOP, sessions, claimed=set(), legacy_until=after, consent_rows=[], **kw)
    assert row["attribution"] == "line_property"
    [row] = B.backfill_order(order, SHOP, sessions, claimed=set(), legacy_until=None, consent_rows=[], **kw)
    assert row["attribution"] == "line_property"


def test_r4_3_backfill_honours_withdrawal():
    B = _backfill()
    order = _withdrawn_cart(_order(marked=False))
    sessions = {S1: _sess(order, consent_analytics=None)}
    consent_rows = [{"visitor_id": VID, "analytics": False, "created_at": "2026-11-29T10:00:00+00:00"}]
    [row] = B.backfill_order(order, SHOP, sessions, [], {}, NOW, None, set(),
                             legacy_until=datetime(2026, 12, 1, tzinfo=timezone.utc), consent_rows=consent_rows)
    assert row["attribution"] == "none"


def test_r4_3_consent_rows_latest_before_order():
    B = _backfill()
    rows = [{"visitor_id": VID, "analytics": True, "created_at": "2026-11-01T00:00:00+00:00"},
            {"visitor_id": VID, "analytics": False, "created_at": "2026-11-20T00:00:00+00:00"},
            {"visitor_id": VID, "analytics": True, "created_at": "2026-12-03T00:00:00+00:00"}]
    yes, no = B.consent_sets(rows, datetime(2026, 11, 29, tzinfo=timezone.utc))
    assert no == {VID} and yes == set()
    yes, no = B.consent_sets(rows, datetime(2026, 12, 4, tzinfo=timezone.utc))
    assert yes == {VID} and no == set()


# ---------------------------------------------------------------- R4-4 fail closed

def test_r4_4_consent_lookup_error_raises(fake_db, monkeypatch):
    from app.services.supabase import supabase_service

    def boom(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(fake_db, "table", boom)
    with pytest.raises(Exception):
        supabase_service.consent_states(SHOP, [VID], NOW.isoformat())


def test_r4_4_order_lines_not_written_when_consent_unknown_due_to_error(app_client, fake_db, monkeypatch):
    from app.services.supabase import supabase_service
    from app.api.routes import webhooks
    monkeypatch.setattr(webhooks, "ORDER_LINES_RETRY_DELAYS", (0, 0))

    def boom(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(supabase_service, "consent_states", boom)
    order = _withdrawn_cart(_order(marked=True))
    fake_db.tables["tryon_sessions"].append(_sess(order, consent_analytics=None))
    assert post_webhook(app_client, "orders-paid", order, "orders/paid").status_code == 200
    assert fake_db.tables["order_lines"] == []


def test_r4_4_ids_allowed_false_on_lookup_error(fake_db, monkeypatch):
    from app.services.supabase import supabase_service
    from app.api.routes import events

    def boom(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(supabase_service, "consent_states", boom)
    info = {"shop_domain": SHOP, "consent_analytics": None, "is_minor": False}
    assert events._ids_allowed(info, SHOP, VID) is False


# ---------------------------------------------------------------- R4-6 webhook off the hot path

def test_r4_6_order_lines_retried_after_transient_error(app_client, fake_db, monkeypatch):
    from app.services.collection import orders
    from app.api.routes import webhooks
    monkeypatch.setattr(webhooks, "ORDER_LINES_RETRY_DELAYS", (0, 0, 0))
    real = orders.write_order_lines
    calls = {"n": 0}

    def flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("timeout")
        return real(*a, **k)
    monkeypatch.setattr(orders, "write_order_lines", flaky)
    assert post_webhook(app_client, "orders-paid", _order(marked=True), "orders/paid").status_code == 200
    assert calls["n"] == 2 and len(fake_db.tables["order_lines"]) == 1


# ---------------------------------------------------------------- R4-7 compliance sweeper

def _creq(i, status, attempts=0, until=None, created="2026-12-01T00:00:00+00:00"):
    return {"id": i, "shop_domain": SHOP, "topic": "customers/redact", "status": status, "attempts": attempts,
            "processing_until": until, "created_at": created, "payload": {}}


def test_r4_7_gave_up_rows_do_not_starve_new_requests(fake_db):
    from app.services.supabase import supabase_service
    fake_db.tables["compliance_requests"].extend(_creq(i, "gave_up", 8) for i in range(1, 61))
    fake_db.tables["compliance_requests"].append(_creq(99, "pending", created="2026-12-07T00:00:00+00:00"))
    ids = [r["id"] for r in supabase_service.list_open_compliance_requests(50)]
    assert ids == [99]


def test_r4_7_failed_rows_wait_for_backoff(fake_db):
    from app.services.supabase import supabase_service
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    fake_db.tables["compliance_requests"].extend([_creq(1, "failed", 3, future), _creq(2, "failed", 3, past)])
    assert [r["id"] for r in supabase_service.list_open_compliance_requests(50)] == [2]


def test_r4_7_failure_sets_backoff_then_gives_up_once(fake_db, monkeypatch):
    from app.services.collection import compliance as C
    fake_db.tables["compliance_requests"].append(_creq(7, "pending"))
    monkeypatch.setattr(C, "_execute", lambda row: (_ for _ in ()).throw(RuntimeError("down")))
    for n in range(1, C.MAX_ATTEMPTS + 1):
        row = fake_db.tables["compliance_requests"][0]
        row["processing_until"] = None if row["status"] != "failed" else row["processing_until"]
        assert C.process_once(7) is False
        row = fake_db.tables["compliance_requests"][0]
        if n < C.MAX_ATTEMPTS:
            assert row["status"] == "failed" and row["processing_until"]
        else:
            assert row["status"] == "gave_up"
    assert C.MAX_ATTEMPTS >= 8  # in-process tries plus about a day of backed-off sweeps


def test_r4_7_health_reports_gave_up(app_client, fake_db):
    fake_db.tables["compliance_requests"].append(_creq(1, "gave_up", 8))
    body = app_client.get("/health/compliance").json()
    assert body["status"] == "degraded" and body["gave_up"] == 1


# ---------------------------------------------------------------- re-review (2026-12-08)

def test_r4_e_failed_row_without_retry_time_is_due(fake_db):
    from app.services.supabase import supabase_service
    fake_db.tables["compliance_requests"].append(_creq(3, "failed", 2, None))
    assert [r["id"] for r in supabase_service.list_open_compliance_requests(50)] == [3]


def test_r4_d_legacy_until_in_future_rejected(monkeypatch):
    B = _backfill()
    import sys
    monkeypatch.setattr(sys, "argv", ["backfill", "--legacy-until", "2999-01-01T00:00:00+00:00"])
    with pytest.raises(SystemExit) as e:
        B.main()
    assert e.value.code == 2


def test_r4_c_pixel_link_stored_during_write_is_applied(app_client, fake_db, monkeypatch):
    """The pixel's link lands after write_order_lines read checkout_links (None) and before
    its upsert: the write looks again and upgrades the line."""
    from app.services.collection import orders
    from app.services.supabase import supabase_service
    order = _order()
    order["checkout_token"] = "tok123"
    fake_db.tables["tryon_sessions"].append(_sess(order, consent_analytics=True, visitor_id=VID))
    real_get = supabase_service.get_checkout_link
    seen = {"n": 0}

    def get_link(shop, token):
        seen["n"] += 1
        if seen["n"] == 1:
            fake_db.tables["checkout_links"].append({"shop_domain": SHOP, "checkout_token": "tok123",
                                                     "visitor_id": VID, "session_ids": [S1]})
            return None  # the read before the pixel's insert
        return real_get(shop, token)
    monkeypatch.setattr(supabase_service, "get_checkout_link", get_link)
    orders.write_order_lines(SHOP, order)
    [row] = fake_db.tables["order_lines"]
    assert row["attribution"] == "cart_session" and row["session_id"] == S1


# ---------------------------------------------------------------- #9 export keeps its customer

def test_r4_9_export_keeps_customer_id_until_fetched(app_client, fake_db):
    from app.api.deps import get_brand_owner_shop
    import app.main as main
    payload = {"shop_domain": SHOP, "customer": {"id": 4242, "email": "a@example.test"},
               "orders_requested": [], "data_request": {"id": 88}}
    assert post_webhook(app_client, "compliance", payload, "customers/data_request").status_code == 200
    [rec] = fake_db.tables["compliance_requests"]
    assert rec["status"] == "done" and rec["customer_id"] == "4242"
    main.app.dependency_overrides[get_brand_owner_shop] = lambda: SHOP
    try:
        [exp] = app_client.get("/api/brand/compliance-exports").json()["exports"]
        assert exp["customer_id"] == "4242" and exp["request_id"] == "88"
    finally:
        main.app.dependency_overrides.pop(get_brand_owner_shop, None)
    assert fake_db.tables["compliance_requests"][0]["customer_id"] is None   # gone once delivered


def test_r4_9_redact_still_clears_customer_id(app_client, fake_db):
    payload = {"shop_domain": SHOP, "customer": {"id": 4242, "email": "a@example.test"}, "orders_to_redact": []}
    post_webhook(app_client, "compliance", payload, "customers/redact")
    [rec] = fake_db.tables["compliance_requests"]
    assert rec["status"] == "done" and rec.get("customer_id") is None


def test_r4_9_purge_clears_export_customer_id():
    from tests.collection.conftest import BACKEND
    sql = (BACKEND / "migrations" / "013_order_lines_and_session_context.sql").read_text()
    body = sql.split("CREATE OR REPLACE FUNCTION purge_expired_pipeline_data()", 1)[1].split("END $$;", 1)[0]
    assert "SET export = NULL, customer_id = NULL" in body


# ---------------------------------------------------------------- bulk upsert (2026-12-08)

def test_upsert_order_lines_sends_same_columns_per_call(fake_db, monkeypatch):
    """PostgREST fills a bulk row's missing keys with NULL; mixed rows broke NOT NULL
    returned_qty on the La Fam backfill."""
    from app.services.supabase import supabase_service
    calls = []
    real = fake_db.table

    def table(name):
        t = real(name)
        if name == "order_lines":
            up = t.upsert

            def upsert(rows, **kw):
                calls.append({tuple(sorted(r)) for r in rows})
                return up(rows, **kw)
            t.upsert = upsert
        return t
    monkeypatch.setattr(fake_db, "table", table)
    base = {"shop_domain": SHOP, "order_id": "1", "attribution": "none", "ordered_at": NOW.isoformat()}
    rows = [base | {"line_id": "a"}, base | {"line_id": "b", "returned_qty": 1, "refunded_amount": 5.0},
            base | {"line_id": "c"}]
    supabase_service.upsert_order_lines(rows)
    assert len(calls) == 2 and all(len(keys) == 1 for keys in calls)
    assert {r["line_id"] for r in fake_db.tables["order_lines"]} == {"a", "b", "c"}
