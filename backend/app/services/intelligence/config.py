"""
Every assumption the engine makes, in one place, as explicit parameters.

Two kinds of numbers live here and they are kept apart on purpose:

  Statistical settings   how sure the data must be before a finding is emitted (FDR level,
                         minimum evidence). Changing these changes the false-positive rate;
                         they are justified from the null scenarios (tests/intelligence/LOOP_LOG.md).
  Business assumptions   what a return, a lost sale or an overproduced unit costs, and how
                         much of a problem an action removes. They only scale impact_eur and
                         are written into every action's impact_basis so a brand can see,
                         and override, what its money figure rests on.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any


@dataclass(frozen=True)
class Costs:
    # Handling one returned line: shipping label, inspection, repackaging (default per brief).
    return_handling_eur: float = 12.0
    # Gross margin as a share of the selling price ((price - unit cost) / price).
    gross_margin_rate: float = 0.60
    # Share of returns that are refunds rather than exchanges / rebuys: the margin on those is lost.
    lost_sale_on_return: float = 0.5
    # Unit cost as a share of price (1 - gross margin unless a brand sets its own).
    unit_cost_rate: float = 0.40
    # Share of an overproduced unit's cost that is lost (1.0 = the unit cost, as briefed).
    overproduction_loss_share: float = 1.0
    # Share of the measured excess each action type removes once done. Assumptions, replaced
    # per brand by measured outcomes (outcomes.py) once there are any.
    efficacy: dict = field(default_factory=lambda: {
        "adjust_size_curve": 1.0,   # the curve is recomputed; the misallocated units are the impact
        "fix_size_chart": 0.6,
        "add_fit_note": 0.4,
        "restock_size": 0.8,
        "review_product": 0.3,
        "target_segment": 0.3,
        "fix_funnel": 0.5,
        "bracketing_nudge": 0.3,
    })

    def cost_per_return(self, unit_price: float) -> float:
        """What one avoided return is worth: handling + the margin lost on refunds."""
        return self.return_handling_eur + unit_price * self.gross_margin_rate * self.lost_sale_on_return

    def unit_cost(self, unit_price: float) -> float:
        return unit_price * self.unit_cost_rate

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Settings:
    # Benjamini-Hochberg false discovery rate across every test in one run.
    fdr_q: float = 0.05
    # Analysis window.
    window_days: int = 180
    # The shop's return window (days a shopper may send something back; 30 unless the brand
    # says otherwise) and the maturity used for labels and rates: return window + 7 days for
    # the parcel to arrive and the refund / return to be recorded (review #22: 21 days was
    # shorter than a 30-day policy, so late returns were counted as kept).
    return_window_days: int = 30
    return_maturity_days: int = 37
    # lost_demand: a size must have been sold out for at least this long before its lost
    # demand is extrapolated to a month (review #20: one sold-out day became x30).
    min_sold_out_days: int = 14
    # Minimum evidence per subject before it is tested at all (a test that cannot reach
    # significance only costs FDR budget). Sizes from the power analysis.
    min_lines_return: int = 30
    min_expected_returns: float = 5.0
    min_lines_fit: int = 20
    min_sessions_curve: int = 60
    min_sessions_lost: int = 10
    min_sessions_funnel: int = 100
    min_orders_bracketing: int = 50
    min_sessions_style: int = 200
    min_lines_segments: int = 300
    # Materiality: the smallest effect a brand would act on. Business thresholds, not
    # significance levels; a finding below them is real but not worth a card.
    material_abs_rate: float = 0.04      # +4 points on a return / conversion / bracketing rate
    material_rel_rate: float = 0.25      # and +25% relative to the baseline
    material_tv_curve: float = 0.10      # 10% of units in the wrong sizes
    material_style_share: float = 0.04   # 4 points of demand share
    material_style_rel: float = 0.30
    # Empirical-Bayes prior strength bounds (pseudo-observations). The prior is estimated
    # from the other subjects; these bounds keep one subject from being shrunk to nothing
    # when its peers are homogeneous, or left raw when they are not.
    prior_n_min: float = 10.0
    prior_n_max: float = 100.0
    # Autonomy: one_click needs this many accepted actions of a type with a positive
    # measured outcome for this brand.
    one_click_min_accepted: int = 5
    # Outcome measurement windows.
    outcome_window_days: int = 30
    outcome_min_days: int = 14


DEFAULT_COSTS = Costs()
DEFAULT_SETTINGS = Settings()


# Evidence a signal needs before it is trustworthy, from the power analysis
# (tests/intelligence/power_analysis.py, 10 seeds x 6 volumes; table in LOOP_LOG.md): the volume at
# which the standard planted effect is recovered >= 80% of the time.
#   need_n         in the readiness unit (what GET /readiness counts for the brand)
#   need_evidence  the finding's own evidence_n at that volume (drives evidence_label)
# Also the minimum evidence_n per signal (contract 0.10): below need_evidence a finding can only
# ever be labelled "early".
POWER: dict[str, dict] = {
    "fit_drift":      {"need_n": 45, "need_evidence": 45, "unit": "orders_with_return_outcome",
                       "label": "Sizes that run small or large"},
    "chart_mismatch": {"need_n": 135, "need_evidence": 135, "unit": "orders_with_return_outcome",
                       "label": "Size charts that are off"},
    "return_hotspot": {"need_n": 160, "need_evidence": 160, "unit": "orders_with_return_outcome",
                       "label": "Products that come back too often"},
    "size_curve":     {"need_n": 1350, "need_evidence": 1350, "unit": "size_checks",
                       "label": "Which sizes to make more of"},
    "lost_demand":    {"need_n": 140, "need_evidence": 140, "unit": "size_checks",
                       "label": "Demand lost to sold-out sizes"},
    "bracketing":     {"need_n": 210, "need_evidence": 210, "unit": "orders_via_size_finder",
                       "label": "Who orders two sizes"},
    "segment":        {"need_n": 4000, "need_evidence": 160, "unit": "orders_via_size_finder",
                       "label": "Body groups that return more"},
    "funnel_leak":    {"need_n": 2000, "need_evidence": 4750, "unit": "visits",
                       "label": "Devices where shoppers get stuck"},
    "style_shift":    {"need_n": 7200, "need_evidence": 14400, "unit": "visits",
                       "label": "Colours and styles on the move"},
}
