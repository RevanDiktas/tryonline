"""Check: the per-day path gives the same overview as the raw path, on a real store.

Raw path   = chat.load_facts (a year of raw rows) -> dashboard.build
Daily path = daily.load_day per Amsterdam day (what dashboard_daily stores) -> dashboard.merge
Read-only: nothing is written. Usage: python scripts/check_dashboard_daily.py SHOP [days ...]
"""
import sys, time, json
from datetime import datetime, timedelta, timezone
sys.path.insert(0, ".")
from app.services.intelligence import chat, dashboard as D, daily

shop = sys.argv[1]
FROZEN = "--live" not in sys.argv
windows = [int(x) for x in sys.argv[2:] if x.isdigit()] or [7, 30, 90]
now = datetime.now(timezone.utc)
t = time.time(); f = chat.load_facts(shop); f.loaded_at = now
print(f"raw load {time.time()-t:.1f}s", flush=True)
client = daily._client()
cache = {}
def payload(d):
    if d not in cache:
        ff, s, e = daily.load_day(client, shop, d); cache[d] = D.day_payload(ff, s, e)
    return cache[d]

SKIP = {"range", "catalogue"}
def diff(a, b, path=""):
    out = []
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if path == "" and k in SKIP: continue
            out += diff(a.get(k), b.get(k), f"{path}.{k}")
    elif isinstance(a, list) and isinstance(b, list) and path in (".cities", ".countries"):
        key = (lambda r: f"{r['country']}|{r.get('city')}")
        out += diff({key(r): r for r in a}, {key(r): r for r in b}, path + "{}")
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b)): out += diff(x, y, f"{path}[{i}]")
    elif a != b:
        out.append(f"{path}: raw={json.dumps(a)[:120]} daily={json.dumps(b)[:120]}")
    return out

bad = 0
for n in windows:
    s, e = D.parse_range(None, None, n, now=now)
    if FROZEN:   # end at the start of today: no rows arrive while the check runs
        e = D.day_bounds(now.astimezone(D.TZ).date())[0]; s = D.day_bounds((e - timedelta(days=n)).astimezone(D.TZ).date())[0]
    f.loaded_at = now; raw = D.build(f, s, e)
    t = time.time()
    days = [(d, payload(d)) for d in D.days_between(s, e)]
    prev = [payload(d) for d in D.days_between(D.previous_start(s, e), s)]
    got = D.merge(days, s, e, prev_t=D._sum_t(prev), avg_item=raw["sold_out"]["avg_item_eur"] if False else
                  (sum(D.eur(l) * int(l.get("quantity") or 1) for l in f.ds.order_lines) / max(1, sum(int(l.get("quantity") or 1) for l in f.ds.order_lines))),
                  first_order=f.first_order, product_fit=f.product_fit,
                  product_category={pid: p.get("category") for pid, p in f.ds.products.items()},
                  products_without_fit=raw["gaps"]["products_without_fit"], catalogue=f.catalogue, loaded_at=now,
                  cohort=(lambda c: (c[0], c[1], [payload(d) for d in D.days_between(D.day_bounds(c[0])[0], D.day_bounds(c[1])[1])]))(D.cohort_window(s, e, now)))
    d = diff(raw, got)
    bad += bool(d)
    print(f"{n:>3} days: {'MATCH' if not d else f'{len(d)} differences'}  (day reads {time.time()-t:.1f}s)  "
          f"orders {raw['totals']['orders']}/{got['totals']['orders']} uses {raw['totals']['size_button_uses']}/{got['totals']['size_button_uses']}", flush=True)
    for line in d[:25]: print("   ", line)
sys.exit(1 if bad else 0)
