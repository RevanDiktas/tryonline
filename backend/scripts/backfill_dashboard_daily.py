"""Build dashboard_daily for a store's past (migration 018). Safe to run again.
Usage: python scripts/backfill_dashboard_daily.py SHOP [days=400]"""
import sys, time
from datetime import datetime, timedelta, timezone
sys.path.insert(0, ".")
from app.services.intelligence import daily
from app.services.intelligence.chat import TZ

shop = sys.argv[1]
n = int(sys.argv[2]) if len(sys.argv) > 2 else 400
today = datetime.now(timezone.utc).astimezone(TZ).date()
t = time.time()
built = daily.backfill(shop, today - timedelta(days=n - 1), today)
print(f"{shop}: {built} days built in {time.time()-t:.0f}s")
