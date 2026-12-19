"""
Fit the five-question body quiz of the size finder (frontend/public/quiz-model.js).

The quiz asks height and weight (and age), then five three-way questions, each about one part of
the body against "people of my height and weight": shoulders, chest, waist, hip & thigh, legs.
This fits what those answers are worth, on ANSUR II, for four targets the sizing uses:

    chest   chestcircumference
    waist   waistcircumference (at the navel, where jeans sit)
    hips    buttockcircumference
    inseam  crotchheight - lateralmalleolusheight: crotch to the ankle bone, the inside leg a jeans
            L is cut to ("measure from the crotch to the bottom of the ankle")

Each question is about one measurement:

    shoulders  bideltoidbreadth (the visible width, with the muscle)
    chest      chestcircumference
    waist      waistcircumference
    hips       buttockcircumference and thighcircumference (mean of their standardized residuals)
    legs       crotch to ankle, as above

A person's answer is taken as the third they are really in for that measurement, after height,
weight and age. Every target is then one linear model:

    target = b0 + bh*h + bw*w + ba*age + sum over questions of (lo * [answer low] + hi * [answer high])

with the answer columns centred (minus 1/3), so a question nobody answered adds nothing. All
five answers are fitted together, so two answers that say the same thing are not counted twice.

    python3 scripts/fit_quiz_answers.py <dir with the two "ANSUR II ... Public.csv" files>

Prints the JSON pasted into quiz-model.js, and on stderr the cross-validated SD of each target
with no answers and with all five (answers taken as given; quiz-model.js discounts them, people
judge their own build imperfectly).
"""
import glob
import json
import sys

import numpy as np
import pandas as pd

TARGETS = ["chest", "waist", "hips", "inseam"]
QUESTIONS = ["shoulders", "chest", "waist", "hips", "legs"]


def load(path):
    d = pd.read_csv(path, encoding="latin-1")
    x = pd.DataFrame({
        "h": d.Heightin * 2.54, "w": d.Weightlbs * 0.45359237, "age": d.Age.astype(float),
        "chest": d.chestcircumference / 10, "waist": d.waistcircumference / 10, "hips": d.buttockcircumference / 10,
        "inseam": (d.crotchheight - d.lateralmalleolusheight) / 10,
        "shoulders_m": d.bideltoidbreadth / 10, "thigh_m": d.thighcircumference / 10,
    })
    return x[(x.w > 35) & (x.h > 135)].reset_index(drop=True)


def base(x):
    return np.column_stack([np.ones(len(x)), x.h.values, x.w.values, x.age.values])


def resid(x, col):
    X = base(x)
    beta, *_ = np.linalg.lstsq(X, x[col].values, rcond=None)
    return x[col].values - X @ beta


def answers(x):
    """Each person's true third (-1/0/+1) on each question."""
    r = {
        "shoulders": resid(x, "shoulders_m"),
        "chest": resid(x, "chest"),
        "waist": resid(x, "waist"),
        "legs": resid(x, "inseam"),
    }
    b, t = resid(x, "hips"), resid(x, "thigh_m")
    r["hips"] = b / b.std() + t / t.std()
    out = {}
    for q in QUESTIONS:
        lo, hi = np.quantile(r[q], [1 / 3, 2 / 3])
        out[q] = np.where(r[q] < lo, -1, np.where(r[q] > hi, 1, 0))
    return out


def design(x, ans, with_answers):
    cols = [base(x)]
    if with_answers:
        for q in QUESTIONS:
            cols.append(((ans[q] == -1) - 1 / 3).astype(float)[:, None])
            cols.append(((ans[q] == 1) - 1 / 3).astype(float)[:, None])
    return np.hstack(cols)


def cv_sd(X, y, k=5, seed=0):
    idx = np.random.default_rng(seed).permutation(len(y))
    res = np.zeros(len(y))
    for fold in np.array_split(idx, k):
        train = np.setdiff1d(idx, fold)
        beta, *_ = np.linalg.lstsq(X[train], y[train], rcond=None)
        res[fold] = y[fold] - X[fold] @ beta
    return float(res.std())


def main(folder):
    out = {}
    for gender, pattern in (("male", "MALE"), ("female", "FEMALE")):
        f = [p for p in glob.glob(f"{folder}/*Public.csv") if pattern in p and (gender == "female" or "FEMALE" not in p)][0]
        x = load(f)
        ans = answers(x)
        g = {"n": len(x), "targets": {}}
        for t in TARGETS:
            y = x[t].values
            X0, X1 = design(x, ans, False), design(x, ans, True)
            b1, *_ = np.linalg.lstsq(X1, y, rcond=None)
            sd0, sd1 = cv_sd(X0, y), cv_sd(X1, y)
            entry = {"coef": [round(float(v), 5) for v in b1[:4]], "answers": {}, "sd_none": round(sd0, 2), "sd_all": round(sd1, 2)}
            for i, q in enumerate(QUESTIONS):
                entry["answers"][q] = [round(float(b1[4 + 2 * i]), 3), round(float(b1[5 + 2 * i]), 3)]
            g["targets"][t] = entry
            print(f"{gender:6s} {t:6s} sd none {sd0:.2f} cm -> all five answered {sd1:.2f} cm | "
                  + " ".join(f"{q}:{entry['answers'][q]}" for q in QUESTIONS), file=sys.stderr)
        out[gender] = g
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
