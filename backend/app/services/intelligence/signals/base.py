"""The Finding every signal returns, and helpers they share."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from app.services.intelligence.data import Dataset, SIZE_REASONS, norm_size


@dataclass
class Finding:
    kind: str                 # size_curve | fit_drift | chart_mismatch | return_hotspot | bracketing |
                              # lost_demand | segment | funnel_leak | style_shift
    subject_type: str         # product | variant | size | segment | region | device | brand
    subject_id: str
    metrics: dict
    evidence_n: int
    confidence: float         # 0..1, posterior probability the effect is at least half the material size
    p_value: Optional[float]  # None = descriptive, not a test (never emitted as a finding)
    material: bool
    direction: str = ""
    product_id: Optional[str] = None
    internal: dict = field(default_factory=dict)     # never persisted (members, arrays)
    q_value: Optional[float] = None
    emitted: bool = False
    reject_reason: str = ""

    @property
    def family(self) -> str:
        """The FDR family: one kind of test on one kind of subject in one direction."""
        mode = self.metrics.get("mode") or self.metrics.get("dimension") or self.metrics.get("attribute") or ""
        return f"{self.kind}:{self.subject_type}:{self.direction}:{mode}"

    def key(self) -> str:
        return f"{self.kind}:{self.subject_id}"

    def as_row(self) -> dict[str, Any]:
        m = dict(self.metrics)
        m.update({"p_value": self.p_value, "q_value": self.q_value, "direction": self.direction})
        if self.product_id:
            m["product_id"] = self.product_id
        return {"kind": self.kind, "subject_type": self.subject_type, "subject_id": self.subject_id,
                "metrics": _jsonable(m), "evidence_n": int(self.evidence_n),
                "confidence": round(float(self.confidence), 4)}


@dataclass
class Readiness:
    """How much data a signal had vs needs. Feeds GET /readiness."""
    kind: str
    have_n: int
    need_n: int
    unit: str
    note: str = ""


def _jsonable(v: Any) -> Any:
    import math
    import numpy as np
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [_jsonable(x) for x in v]
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating, float)):
        f = float(v)
        return None if (math.isnan(f) or math.isinf(f)) else round(f, 6)
    if isinstance(v, np.bool_):
        return bool(v)
    return v


def returned(line: dict) -> int:
    return 1 if (line.get("returned_qty") or 0) > 0 else 0


def size_returned(line: dict, reason: Optional[str] = None) -> int:
    if not returned(line):
        return 0
    r = line.get("return_reason")
    return int(r == reason) if reason else int(r in SIZE_REASONS)


def line_key(line: dict) -> str:
    """One order line, unique within a shop."""
    return f"{line.get('order_id')}|{line.get('line_id')}"


def variant_key(line_or_session: dict, size_field: str = "size_bought") -> Optional[str]:
    s = norm_size(line_or_session.get(size_field))
    pid = line_or_session.get("product_id")
    return f"{pid}:{s}" if (pid and s) else None
