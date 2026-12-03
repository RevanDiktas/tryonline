"""Checks for tailoring.py: every key comes out, in a sane range, for bodies across the whole input range, and
moves the right way when the photo does. Run: python test_tailoring.py (no GPU, no photos)."""
import itertools

import tailoring

KEYS = ("arm_length", "overarm", "stomach", "trouser_waist", "outside_leg")


def body(h, w, sex):
    """A plausible photo result for this height and weight (BMI-scaled girths), in our API keys."""
    bmi = w / (h / 100) ** 2
    chest = (0.52 if sex == "male" else 0.53) * h + 1.1 * (bmi - 22)
    waist = (0.45 if sex == "male" else 0.43) * h + 2.0 * (bmi - 22)
    hips = 0.55 * h + 1.6 * (bmi - 22) + (0 if sex == "male" else 4)
    return {"chest": chest, "waist": waist, "hips": hips, "arm_length": 0.28 * h, "leg_length": 0.46 * h}


def main():
    fails = []
    assert tailoring.version(), "weights/tailoring.json missing"
    for h, w, sex, age in itertools.product((145, 160, 175, 190, 210), (40, 60, 85, 120, 160), ("male", "female", "neutral"), (None, 20, 60)):
        bmi = w / (h / 100) ** 2
        if not 15 <= bmi <= 50:
            continue
        m = body(h, w, "female" if sex == "female" else "male")
        r = tailoring.derive(h, w, age, sex, m, dict(m))
        if set(r) != set(KEYS):
            fails.append((h, w, sex, age, "keys", sorted(r))); continue
        checks = {
            "arm 0.28-0.38 h": 0.28 * h <= r["arm_length"] <= 0.38 * h,
            "outside_leg 0.55-0.68 h": 0.55 * h <= r["outside_leg"] <= 0.68 * h,
            "overarm 2-30 over chest": 2 <= r["overarm"] - m["chest"] <= 30,
            "stomach within -3..+12 of waist": -3 <= r["stomach"] - m["waist"] <= 12,
            "trouser within -12..+6 of waist": -12 <= r["trouser_waist"] - m["waist"] <= 6,
        }
        bad = [k for k, ok in checks.items() if not ok]
        if bad:
            fails.append((h, w, sex, age, bad, r, {k: round(v, 1) for k, v in m.items()}))
    # the photo moves arm and leg the right way, and at most 8%
    m = body(180, 80, "male"); p = dict(m)
    base = tailoring.derive(180, 80, 30, "male", m, p)
    long = tailoring.derive(180, 80, 30, "male", {**m, "arm_length": m["arm_length"] * 1.04, "leg_length": m["leg_length"] * 1.04}, p)
    huge = tailoring.derive(180, 80, 30, "male", {**m, "arm_length": m["arm_length"] * 1.5}, p)
    if not long["arm_length"] > base["arm_length"] or not long["outside_leg"] > base["outside_leg"]:
        fails.append(("photo direction", base, long))
    if abs(huge["arm_length"] / base["arm_length"] - 1.08) > 1e-3:
        fails.append(("8% limit", base["arm_length"], huge["arm_length"]))
    # a missing input never crashes, it only drops what depends on it
    r = tailoring.derive(180, 80, None, "male", {"chest": 100}, {})
    if "overarm" in r or "arm_length" not in r:
        fails.append(("partial input", r))
    for f in fails[:20]:
        print("FAIL", f)
    print(f"{len(fails)} failures")
    return not fails


if __name__ == "__main__":
    raise SystemExit(0 if main() else 1)
