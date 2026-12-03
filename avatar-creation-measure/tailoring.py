"""Tailoring measurements for made-to-measure patterns (Brave Particle, 2026-12-03), from the photo measurements.

All in cm. Coefficients: weights/tailoring.json, made by .local_prototype/measure_ml/bp_derived/tailoring_fit.py.

  arm_length     shoulder point (acromion, outer edge of the shoulder bone) to the wrist bone, arm hanging relaxed.
                 ANSUR II sleeve outseam from height + weight + age, scaled by how long the photo reads the arm
                 against what height + weight alone predict for it (the photo's own arm reading is a shorter,
                 joint-based length: it sets the proportion, not the definition).
  overarm        around the chest at chest height with both arms inside the tape, hanging relaxed.
                 chest + how much the arms add, from SMPL-X bodies fitted to 1,000 tape-measured ANSUR II people,
                 corrected against ANSUR's tape shoulder circumference (also taken around the arms).
  stomach        around the belly at its most forward point. For now equal to the navel-level waist: on the 1,000 fitted
                 bodies the belly's most forward point sits at the navel (men within 0.2 cm), and ANSUR has no separate
                 stomach tape to learn a difference from. Becomes its own model once partner tape values come in.
  trouser_waist  where trousers sit: over the top of the hip bones at the sides, 3 cm below that at the front and
                 higher at the back, tape snug. waist + the difference measured on those bodies.
  outside_leg    from the trouser waistband at the side down the outside of the leg to the floor, barefoot.
                 ANSUR II iliocristale height (the waistband height at the side) from height + weight + age, moved
                 with the photo's leg reading, + the extra length of following the hip and leg instead of a plumb line.
  waist          unchanged: around the body at navel level (ANSUR's omphalion waist), not the narrowest point.
"""
import json
from pathlib import Path

WEIGHTS = Path(__file__).resolve().parent / "weights" / "tailoring.json"
RATIO_LIMIT = 0.08          # the photo may move arm and leg length by at most 8% from the height + weight estimate
_M = {}


def _model():
    if "m" not in _M:
        _M["m"] = json.loads(WEIGHTS.read_text()) if WEIGHTS.exists() else None
    return _M["m"]


def version():
    m = _model()
    return m["version"] if m else None


def _dot(c, x):
    return sum(a * b for a, b in zip(c, x))


def _one(m, sex, height, weight, age, meas, prior):
    out = {}
    x7 = [1.0, height, weight, age, height ** 2 / 100, weight ** 2 / 100, height * weight / 100]
    A = m["ansur"][sex]
    clip = lambda r: min(1 + RATIO_LIMIT, max(1 - RATIO_LIMIT, r))

    arm = _dot(A["arm_length"]["coef"], x7)
    if meas.get("arm_length") and prior.get("arm_length"):
        arm *= clip(meas["arm_length"] / prior["arm_length"])
    out["arm_length"] = arm

    band = _dot(A["waistband_height"]["coef"], x7)
    if meas.get("leg_length") and prior.get("leg_length"):
        crotch = _dot(A["crotch_height"]["coef"], x7)
        band += m["leg_beta"][sex] * crotch * (clip(meas["leg_length"] / prior["leg_length"]) - 1)
    bases = {"waistband_height": band, "chest": meas.get("chest"), "waist": meas.get("waist")}
    f = {"1": 1.0, "height_cm": height, "weight_kg": weight, "chest": meas.get("chest"), "waist": meas.get("waist"), "hips": meas.get("hips")}
    for name, d in m["delta"][sex].items():
        if bases.get(d["base"]) is None or any(f.get(k) is None for k in d["features"]):
            continue
        delta = min(d["clip"][1], max(d["clip"][0], _dot(d["coef"], [f[k] for k in d["features"]])))
        out[name] = bases[d["base"]] + delta
    return out


def derive(height, weight, age, gender, meas, prior):
    """meas / prior: the photo measurements and the height + weight-only estimate, our API keys (cm).
    Returns {key: cm} for arm_length, overarm, stomach, trouser_waist, outside_leg (those it can make), or {}."""
    m = _model()
    if not m:
        return {}
    age = 35.0 if age is None else float(age)
    sexes = ["male", "female"] if gender == "neutral" else [gender]
    runs = [_one(m, s, float(height), float(weight), age, meas, prior) for s in sexes]
    keys = set.intersection(*(set(r) for r in runs))
    return {k: round(sum(r[k] for r in runs) / len(runs), 1) for k in sorted(keys)}
