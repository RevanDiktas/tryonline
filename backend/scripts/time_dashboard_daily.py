"""Time daily.overview (what /api/intelligence/dashboard returns) for a store, and check it against the
raw path for the same range. Read-only. Usage: python scripts/time_dashboard_daily.py SHOP [days ...]"""
import sys, time
sys.path.insert(0, ".")
from datetime import datetime, timezone
from app.services.intelligence import chat, daily, dashboard as D
shop = sys.argv[1]; wins = [int(x) for x in sys.argv[2:] if x.isdigit()] or [7, 30, 90, 365]
TIME_ONLY = "--time-only" in sys.argv
now = datetime.now(timezone.utc)
for n in wins + wins:   # second pass = warm caches
    s, e = D.parse_range(None, None, n, now=now)
    t = time.time(); o = daily.overview(shop, s, e, now=now); ms = round(1000 * (time.time() - t))
    print(f"{n:>3} days: {ms} ms  orders {o['totals']['orders']} uses {o['totals']['size_button_uses']} "
          f"returned {o['totals']['items_returned']} avoided {o['returns']['avoided']} today {o['today']['orders']}", flush=True)
if TIME_ONLY:
    sys.exit(0)
f = chat.load_facts(shop); f.loaded_at = now
for n in wins:
    s, e = D.parse_range(None, None, n, now=now)
    raw = D.build(f, s, e, with_today=True); o = daily.overview(shop, s, e, now=now)
    keys = [k for k in ("totals", "previous", "series", "sizes", "recommendation", "returns", "today", "yesterday", "sold_out") if raw[k] != o[k]]
    print(f"{n:>3} days vs raw: {'MATCH' if not keys else 'DIFF ' + ','.join(keys)}")
