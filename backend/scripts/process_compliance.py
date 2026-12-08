#!/usr/bin/env python3
"""
Retry Shopify compliance requests that are still pending or failed (compliance_requests),
up to MAX_ATTEMPTS attempts each. The webhook already tried in the background; this picks up
what a crash, a deploy or a database outage left behind. Run daily (the intelligence CLI's
daily run can call run()) or by hand:

    cd backend && .venv/bin/python scripts/process_compliance.py [--limit 50]

Rows that reach MAX_ATTEMPTS stay 'failed' with last_error and are reported as GAVE UP:
they need a person.
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def run(limit: int = 50) -> dict:
    from app.services.collection import compliance
    return compliance.run_open(limit)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=50)
    args = ap.parse_args()
    result = run(args.limit)
    print(f"compliance requests: {result}")
    return 1 if result["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
