"""
Fit the jeans (waist / length) part of the "Find my size" estimator (frontend/public/size-estimator.js).

Jeans are sold as W/L: W = waist in inches, L = inside leg in inches. The body estimator
already gives the waist at the navel (ANSUR "waistcircumference"), which is where jeans sit,
for men and women alike. This adds the inside leg: ANSUR "crotchheight", crotch to floor,
standing barefoot, which is what a jeans L is cut to.

Same method as scripts/fit_size_estimator.py: linear in the SELF-REPORTED height and weight
(+ age), 5-fold cross-validated residual SD.

    python3 scripts/fit_jeans_estimator.py <dir with the two "ANSUR II ... Public.csv" files>

Prints the JSON block pasted into size-estimator.js (JEANS_MODEL) and, on stderr, how often
the W and L picked from height / weight / age match the W and L of the tape-measured body:
  W = nearest whole inch of the measured navel waist, L = nearest whole inch of the measured
  crotch height. That is the no-chart rule the widget uses; a brand's own W/L chart replaces it.
"""
import glob
import json
import sys

import numpy as np
import pandas as pd

TARGETS = {"waist": "waistcircumference", "inseam": "crotchheight"}


def load(path):
    d = pd.read_csv(path, encoding="latin-1")
    x = pd.DataFrame({
        "h": d.Heightin * 2.54, "w": d.Weightlbs * 0.45359237, "age": d.Age.astype(float),
        **{k: d[c] / 10 for k, c in TARGETS.items()},
    })
    return x[(x.w > 35) & (x.h > 135)].reset_index(drop=True)


def design(x, with_age):
    return np.column_stack([np.ones(len(x)), x.h.values, x.w.values] + ([x.age.values] if with_age else []))


def cv_pred(x, target, with_age, k=5, seed=0):
    idx = np.random.default_rng(seed).permutation(len(x))
    X, y, pred = design(x, with_age), x[target].values, np.zeros(len(x))
    for fold in np.array_split(idx, k):
        train = np.setdiff1d(idx, fold)
        beta, *_ = np.linalg.lstsq(X[train], y[train], rcond=None)
        pred[fold] = X[fold] @ beta
    return pred


def inch(cm):
    return np.rint(np.asarray(cm) / 2.54).astype(int)


def main(folder):
    out = {}
    for gender, pattern in (("male", "*MALE*Public.csv"), ("female", "*FEMALE*Public.csv")):
        files = [f for f in glob.glob(f"{folder}/{pattern}") if gender == "female" or "FEMALE" not in f]
        x = load(files[0])
        g = {"n": len(x)}
        preds = {}
        for t in TARGETS:
            entry = {}
            for with_age, key in ((True, "age"), (False, "noage")):
                beta, *_ = np.linalg.lstsq(design(x, with_age), x[t].values, rcond=None)
                p = cv_pred(x, t, with_age)
                entry[key] = {"coef": [round(float(b), 5) for b in beta], "sd": round(float((x[t].values - p).std()), 2)}
                if with_age:
                    preds[t] = p
            g[t] = entry
        out[gender] = {"inseam": g["inseam"], "n": g["n"]}
        tw, tl = inch(x.waist.values), inch(x.inseam.values)
        pw, pl = inch(preds["waist"]), inch(preds["inseam"])
        for name, t, p in (("W", tw, pw), ("L", tl, pl)):
            print(f"{gender:6s} {name}: same inch as measured {np.mean(t == p) * 100:.0f}% | within 1 inch {np.mean(abs(t - p) <= 1) * 100:.0f}% "
                  f"| within 2 inches {np.mean(abs(t - p) <= 2) * 100:.0f}%", file=sys.stderr)
        # With the quiz's Belly answer (flatter / average / rounder than most people of this height
        # and weight = the lower / middle / upper third of the waist residual): the estimator moves
        # the waist by that third's mean residual, as size-estimator.js does with `shift`.
        r = x.waist.values - preds["waist"]
        lo, hi = np.quantile(r, [1 / 3, 2 / 3])
        third = np.where(r < lo, 0, np.where(r > hi, 2, 1))
        shift = np.array([r[third == 0].mean(), 0.0, r[third == 2].mean()])
        pwb = inch(preds["waist"] + shift[third])
        print(f"{gender:6s} W with the Belly answer: same inch {np.mean(tw == pwb) * 100:.0f}% | within 1 inch {np.mean(abs(tw - pwb) <= 1) * 100:.0f}% "
              f"| within 2 inches {np.mean(abs(tw - pwb) <= 2) * 100:.0f}%", file=sys.stderr)
        bothb = np.mean((abs(tw - pwb) <= 1) & (abs(tl - pl) <= 1))
        print(f"{gender:6s} W and L both within 1 inch, with the Belly answer: {bothb * 100:.0f}%", file=sys.stderr)
        both = np.mean((abs(tw - pw) <= 1) & (abs(tl - pl) <= 1))
        print(f"{gender:6s} W and L both within 1 inch: {both * 100:.0f}%  (n={len(x)}, inseam sd {g['inseam']['age']['sd']} cm, "
              f"waist sd {g['waist']['age']['sd']} cm)", file=sys.stderr)
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
