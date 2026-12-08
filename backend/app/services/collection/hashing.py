"""
The one email hash of the data pipeline (contract amendment 2):

    hex sha256(DATA_HASH_PEPPER || lower(trim(email)))

Without a pepper nothing is stored: an unpeppered hash of an email is reversible by anyone
holding a list of emails. Used by orders/paid, the backfill and customers/redact, so the
same shopper always hashes to the same value.
"""
from __future__ import annotations

import hashlib
from typing import Any, Optional


def normalise_email(email: Any) -> Optional[str]:
    e = str(email or "").strip().lower()
    if not e or "@" not in e or len(e) > 320:
        return None
    return e


def hash_email(email: Any, pepper: Optional[str]) -> Optional[str]:
    if not pepper:
        return None
    e = normalise_email(email)
    if e is None:
        return None
    return hashlib.sha256((pepper + e).encode("utf-8")).hexdigest()


def configured_pepper() -> Optional[str]:
    """DATA_HASH_PEPPER from settings, or None."""
    try:
        from app.config import get_settings
        return (get_settings().data_hash_pepper or "").strip() or None
    except Exception:
        return None
