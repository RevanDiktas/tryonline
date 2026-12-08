"""
segments: who the brand's shoppers are, in plain words, and which body groups come back more.

describe()  KMeans on standardised size-and-fit features (height, the recommended size, age band,
            gender), k chosen by silhouette (2..6), each cluster labelled in fit words ("Men
            178-190 cm, wear L-XL, mostly 25-34") with its size mix, return rate and top styles. Descriptive: shown
            on /segments, stored in model_runs (model='segments') with its bootstrap stability.

detect()    the signal. A body group that returns more is found by a shallow regression tree
            on the return residual (returned - expected for that product and region), fitted
            on a random HALF of the shoppers; each leaf that returns more is then tested on the
            OTHER half only. Searching and testing on the same rows would find "segments" in
            pure noise; the split keeps the p-value honest. Bracketed orders are left out: they
            come back by design and bracketing has its own signal. Only non-size returns count
            (style, not as described, ...): size returns are the fit signals' job.
"""
from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from typing import Optional

import numpy as np

from app.services.intelligence.config import Settings
from app.services.intelligence.data import AGE_BANDS, SIZE_ORDER, SIZE_REASONS, Dataset, age_index, norm_size
from app.services.intelligence.signals.base import Finding, Readiness, line_key, returned
from app.services.intelligence.stats import family_counts, rate_test, rho_with_baseline

# Body inputs are used ONLY in garment terms (GDPR: height / weight / age / shape can be read
# as health data). No BMI or other health index is ever computed; weight enters only through
# the size the size finder recommended. Segment labels are fit language: "who wear L or larger,
# up to 165 cm (shorter lengths)", never build or health words.
FEATURES = ["height_cm", "size_rec", "age", "female", "male", "shape_chest", "shape_belly",
            "shape_hips", "fit_loose", "fit_tight"]
FIT_WORDS = {"fit_loose": "who like a loose fit", "fit_tight": "who like a close fit"}
ROOM_WORDS = {"shape_chest": "the chest", "shape_belly": "the waist", "shape_hips": "the hips"}
SIZE_IDX = {s: i for i, s in enumerate(SIZE_ORDER)}


def body_vector(b: dict, size_rec: Optional[str] = None) -> Optional[list[float]]:
    h = b.get("height_cm")
    si = SIZE_IDX.get(norm_size(size_rec)) if size_rec else None
    if not h or si is None:
        return None
    shape = b.get("shape") or {}
    a = age_index(b.get("age_band"))
    fp = b.get("fit_preference")
    return [float(h), float(si), float(a) if a is not None else np.nan,
            float(b.get("gender") == "female"), float(b.get("gender") == "male"),
            float(shape.get("chest") or 0), float(shape.get("belly") or 0), float(shape.get("hips") or 0),
            float(fp == "loose"), float(fp == "tight")]


def _half(session_id: str) -> int:
    return int(hashlib.md5(session_id.encode()).hexdigest()[:8], 16) % 2


def _size_name(v: float) -> str:
    return SIZE_ORDER[int(np.clip(round(v), 0, len(SIZE_ORDER) - 1))]


def _rule_words(conds: list[tuple[str, str, float]]) -> str:
    """[(feature, '<='|'>', threshold)] -> 'women who wear L or larger, up to 165 cm (shorter lengths)'"""
    lo: dict[str, float] = {}; hi: dict[str, float] = {}
    for f, op, t in conds:
        if op == ">":
            lo[f] = max(lo.get(f, -np.inf), t)
        else:
            hi[f] = min(hi.get(f, np.inf), t)
    who = "shoppers"
    parts = []
    for f in FEATURES:
        if f not in lo and f not in hi:
            continue
        if f in ("female", "male"):
            yes = f in lo
            who = ("women" if f == "female" else "men") if yes else ("men" if f == "female" else "women")
            continue
        if f in FIT_WORDS:
            parts.append(FIT_WORDS[f] if f in lo else f"who do not choose a {f[4:]} fit")
            continue
        if f in ROOM_WORDS:
            if f in lo:
                parts.append(f"who need more room at {ROOM_WORDS[f]}")
            continue
        if f == "size_rec":
            if f in lo and f in hi:
                parts.append(f"who wear {_size_name(np.floor(lo[f]) + 1)} to {_size_name(np.floor(hi[f]))}")
            elif f in lo:
                parts.append(f"who wear {_size_name(np.floor(lo[f]) + 1)} or larger")
            else:
                parts.append(f"who wear {_size_name(np.floor(hi[f]))} or smaller")
            continue
        if f == "age":
            if f in lo and f in hi:
                parts.append(f"aged {AGE_BANDS[int(np.floor(lo[f])) + 1]} to {AGE_BANDS[int(np.floor(hi[f]))]}")
            elif f in lo:
                parts.append(f"aged {AGE_BANDS[int(np.floor(lo[f])) + 1]} or older")
            else:
                parts.append(f"aged {AGE_BANDS[int(np.floor(hi[f]))]} or younger")
            continue
        if f == "height_cm":
            if f in lo and f in hi:
                parts.append(f"{lo[f]:.0f} to {hi[f]:.0f} cm tall")
            elif f in lo:
                parts.append(f"taller than {lo[f]:.0f} cm (longer lengths)")
            else:
                parts.append(f"up to {hi[f]:.0f} cm (shorter lengths)")
    return (who + (" " + ", ".join(parts) if parts else "")).strip()


def _short_words(conds: list[tuple[str, str, float]]) -> str:
    """A short name for a group, for titles: "shorter women who wear M+"."""
    lo: dict[str, float] = {}; hi: dict[str, float] = {}
    for f, op, t in conds:
        (lo.__setitem__(f, max(lo.get(f, -np.inf), t)) if op == ">" else hi.__setitem__(f, min(hi.get(f, np.inf), t)))
    who = "shoppers"
    if "female" in lo or "male" in hi:
        who = "women"
    elif "male" in lo or "female" in hi:
        who = "men"
    adj = "shorter " if "height_cm" in hi and "height_cm" not in lo else ("taller " if "height_cm" in lo and "height_cm" not in hi else "")
    wear = ""
    if "size_rec" in lo and "size_rec" not in hi:
        wear = f" who wear {_size_name(np.floor(lo['size_rec']) + 1)}+"
    elif "size_rec" in hi and "size_rec" not in lo:
        wear = f" who wear up to {_size_name(np.floor(hi['size_rec']))}"
    elif "size_rec" in lo and "size_rec" in hi:
        wear = f" who wear {_size_name(np.floor(lo['size_rec']) + 1)}-{_size_name(np.floor(hi['size_rec']))}"
    if not adj and not wear and who == "shoppers":
        return "this group of shoppers"
    return f"{adj}{who}{wear}"


def _leaf_rules(tree, names) -> dict[int, list[tuple[str, str, float]]]:
    t = tree.tree_
    rules: dict[int, list] = {}

    def walk(node, path):
        if t.children_left[node] == -1:
            rules[node] = path
            return
        f = names[t.feature[node]]; thr = float(t.threshold[node])
        walk(t.children_left[node], path + [(f, "<=", thr)])
        walk(t.children_right[node], path + [(f, ">", thr)])
    walk(0, [])
    return rules


def _segment_lines(ds: Dataset, settings: Settings) -> list[dict]:
    return [l for l in ds.mature_lines(settings.return_maturity_days)
            if l.get("session_id") in ds.body_inputs and not l.get("is_bracketed")]


def readiness(ds: Dataset, settings: Settings) -> list[Readiness]:
    return [Readiness("segment", len(_segment_lines(ds, settings)), settings.min_lines_segments, "orders",
                      "orders from shoppers who answered the size finder")]


def detect(ds: Dataset, settings: Settings) -> tuple[list[Finding], list[Readiness]]:
    from sklearn.tree import DecisionTreeRegressor

    lines = _segment_lines(ds, settings)
    out: list[Finding] = []
    ready = readiness(ds, settings)
    if len(lines) < settings.min_lines_segments:
        return out, ready
    X, keep = [], []
    rec_by_sid = {x["session_id"]: x.get("size_recommended") for x in ds.sessions}
    for i, l in enumerate(lines):
        v = body_vector(ds.body_inputs[l["session_id"]], l.get("size_recommended") or rec_by_sid.get(l["session_id"]))
        if v is not None:
            X.append(v); keep.append(i)
    lines = [lines[i] for i in keep]
    X = np.array(X)
    if np.isnan(X).any():
        med = np.nanmedian(X, axis=0)
        rr, cc = np.where(np.isnan(X))
        X[rr, cc] = med[cc]
    # Non-size returns only. Size-reason returns depend on where a body sits inside its size
    # bracket (bodies at the edge of a size come back as too small / too large), which every
    # body group shows somewhere; that belongs to the fit signals and the size engine
    # (iteration 2: "shoppers up to 87 kg" fired in every scenario because heavier shoppers in
    # the last size can never be too small).
    y = np.array([returned(l) and l.get("return_reason") not in SIZE_REASONS for l in lines], float)
    # expected per line from product x region rates of ALL lines (the tree only needs a residual)
    # Compare with shoppers who bought the SAME product in the SAME size in the same region:
    # what the size explains belongs to the fit signals (iteration 1: edge sizes that forgive
    # more made mid-range bodies look like a high-return "segment").
    key = [f"{l['product_id']}|{l.get('size_bought')}|{l.get('country')}" for l in lines]
    tot = defaultdict(lambda: [0.0, 0.0])
    for k, yy in zip(key, y):
        tot[k][0] += yy; tot[k][1] += 1
    base = y.mean()
    exp = np.array([(tot[k][0] + 20 * base) / (tot[k][1] + 20) for k in key])
    halves = np.array([_half(l["session_id"]) for l in lines])
    disc, conf = halves == 0, halves == 1
    if disc.sum() < settings.min_lines_segments / 2 or conf.sum() < settings.min_lines_segments / 2:
        return out, ready
    leaf_min = max(40, int(0.06 * disc.sum()))
    tree = DecisionTreeRegressor(max_depth=2, min_samples_leaf=leaf_min, random_state=0)
    tree.fit(X[disc], (y - exp)[disc])
    rules = _leaf_rules(tree, FEATURES)
    leaves_disc = tree.apply(X[disc])
    leaves_all = tree.apply(X)
    resid = (y - exp)[disc]
    for leaf, conds in rules.items():
        in_d = leaves_disc == leaf
        if in_d.sum() == 0 or resid[in_d].mean() <= 0:
            continue
        member = (leaves_all == leaf)
        test_rows = conf
        # confirmation half: the leaf vs everyone else, stratified by product x region
        fam = family_counts(
            ["in" if member[i] else "out" for i in np.flatnonzero(test_rows)],
            [key[i] for i in np.flatnonzero(test_rows)], y[test_rows])
        c = fam.get("in")
        if not c or c["n"] < settings.min_lines_return or c["expected"] < settings.min_expected_returns:
            continue
        rho_b = rho_with_baseline(0.0, c["n"], c["expected"] / c["n"], c["var_expected"])
        r = rate_test(c["x"], c["n"], c["expected"], rho_b, "greater", settings.material_abs_rate,
                      settings.material_rel_rate, settings.prior_n_min, settings.prior_n_max,
                      prior_n=settings.prior_n_min)
        label = _rule_words(conds)
        short = _short_words(conds)
        members = {lines[i]["session_id"] for i in np.flatnonzero(member)}
        share = len(members) / max(1, len({l["session_id"] for l in lines}))
        Xm = X[member]
        m = r.as_metrics()
        m.update({"label": label, "short_label": short, "rule": [[f, op, round(t, 2)] for f, op, t in conds],
                  "share_of_shoppers": round(share, 4), "tested_on": "held-out half",
                  "fit": {"height_cm": round(float(Xm[:, 0].mean()), 1),
                          "typical_size": _size_name(float(np.median(Xm[:, 1]))),
                          "female_share": round(float(Xm[:, 3].mean()), 3)},
                  "lines_per_30d": round(ds.per_30d(int(member.sum())), 2),
                  "avg_unit_price_eur": round(float(np.mean([ds.price(lines[i]["product_id"])
                                                              for i in np.flatnonzero(member)])), 2)})
        out.append(Finding(kind="segment", subject_type="segment", subject_id="seg:" + label, metrics=m,
                           evidence_n=r.n, confidence=r.confidence, p_value=r.p_value, material=r.material,
                           direction="high", internal={"members": members,
                                                       "universe": {l["session_id"] for l in lines},
                                                       "line_ids": {line_key(lines[i]) for i in np.flatnonzero(member)},
                                                       "line_obs": {line_key(lines[i]): (float(y[i]), float(exp[i]))
                                                                    for i in np.flatnonzero(member)}}))
    return out, ready


# ------------------------------------------------------------------------------- describe

def _people(ds: Dataset) -> tuple[list[str], np.ndarray]:
    """One row per shopper (visitor when known, else session) with body inputs."""
    seen: dict[str, str] = {}
    sess = {s["session_id"]: s for s in ds.sessions}
    for sid, b in ds.body_inputs.items():
        who = (sess.get(sid) or {}).get("visitor_id") or sid
        seen[who] = sid
    sids, X = [], []
    for who, sid in seen.items():
        v = body_vector(ds.body_inputs[sid], (sess.get(sid) or {}).get("size_recommended"))
        if v is not None:
            sids.append(sid); X.append(v)
    X = np.array(X) if X else np.zeros((0, len(FEATURES)))
    if len(X) and np.isnan(X).any():
        med = np.nanmedian(X, axis=0)
        r, c = np.where(np.isnan(X))
        X[r, c] = med[c]
    return sids, X


CLUSTER_FEATURES = [0, 1, 2, 3]   # height, recommended size, age, female (size and fit purposes only)


def fit_kmeans(X: np.ndarray, seed: int = 0, k: Optional[int] = None, sample: int = 3000):
    from sklearn.cluster import KMeans
    from sklearn.metrics import silhouette_score
    from sklearn.preprocessing import StandardScaler

    Z = StandardScaler().fit_transform(X[:, CLUSTER_FEATURES])
    rng = np.random.default_rng(seed)
    idx = rng.choice(len(Z), min(sample, len(Z)), replace=False)
    best = None
    for kk in ([k] if k else range(2, 7)):
        if kk >= len(idx):
            break
        km = KMeans(n_clusters=kk, n_init=4, random_state=seed).fit(Z[idx])
        s = silhouette_score(Z[idx], km.labels_)
        if best is None or s > best[0]:
            best = (s, kk, km)
    if best is None:
        return None
    s, kk, km = best
    return {"k": kk, "silhouette": float(s), "model": km, "Z": Z, "labels": km.predict(Z)}


def _label(Xc: np.ndarray, X: np.ndarray) -> str:
    """Fit words only: who, how tall (as a length need), which sizes they wear, age band."""
    fem = Xc[:, 3].mean()
    who = "Women" if fem >= 0.7 else ("Men" if fem <= 0.3 else "Shoppers")
    h = Xc[:, 0]
    lo, hi = np.percentile(h, 20), np.percentile(h, 80)
    sizes = Counter(_size_name(v) for v in Xc[:, 1])
    top = sorted((s for s, _ in sizes.most_common(2)), key=lambda s: SIZE_IDX.get(s, 0))
    wear = top[0] if len(top) == 1 else f"{top[0]}-{top[-1]}"
    a = _modal_age(Xc) or "?"
    return f"{who} {lo:.0f}-{hi:.0f} cm, wear {wear}, mostly {a}"


def _modal_age(Xc: np.ndarray) -> Optional[str]:
    """The most common age band among these members (column 2). Label and body.age_band both
    come from here, so they can never disagree (a stale column index once read the gender flag
    as an age and printed "<18" under a "mostly 25-34" label)."""
    ages = Counter(int(round(a)) for a in Xc[:, 2] if not np.isnan(a))
    return AGE_BANDS[ages.most_common(1)[0][0]] if ages else None


def describe(ds: Dataset, settings: Settings, seed: int = 0) -> Optional[dict]:
    sids, X = _people(ds)
    if len(sids) < max(60, settings.min_lines_segments // 3):
        return None
    fit = fit_kmeans(X, seed)
    if fit is None:
        return None
    labels = fit["labels"]
    sess = {s["session_id"]: s for s in ds.sessions}
    lines_by_sid = defaultdict(list)
    for l in ds.mature_lines(settings.return_maturity_days):
        if l.get("session_id"):
            lines_by_sid[l["session_id"]].append(l)
    # every session of a person belongs to their cluster
    person_cluster = {}
    for sid, lab in zip(sids, labels):
        who = (sess.get(sid) or {}).get("visitor_id") or sid
        person_cluster[who] = int(lab)
    seg_sessions = defaultdict(list)
    for s in ds.sessions:
        who = s.get("visitor_id") or s["session_id"]
        if who in person_cluster and s["session_id"] in ds.body_inputs:
            seg_sessions[person_cluster[who]].append(s)
    all_lines = [l for ls in lines_by_sid.values() for l in ls]
    base = (sum(returned(l) for l in all_lines) / len(all_lines)) if all_lines else None
    segments = []
    for c in range(fit["k"]):
        mask = labels == c
        Xc = X[mask]
        ss = seg_sessions.get(c, [])
        mix = Counter(s.get("size_recommended") for s in ss if s.get("size_recommended"))
        tot = sum(mix.values()) or 1
        ls = [l for s in ss for l in lines_by_sid.get(s["session_id"], [])]
        x = sum(returned(l) for l in ls)
        # shrunk toward the brand rate (20 pseudo-lines) so a small group cannot show 0% or 100%
        rr = (x + 20 * base) / (len(ls) + 20) if base is not None else None
        colours = Counter((ds.products.get(s.get("product_id")) or {}).get("colour_family") for s in ss)
        colours.pop(None, None)
        ctot = sum(colours.values()) or 1
        wts = [float(ds.body_inputs[s["session_id"]]["weight_kg"]) for s in ss
               if ds.body_inputs.get(s["session_id"], {}).get("weight_kg")]
        segments.append({
            "id": f"k{c}", "kind": "cluster", "label": _label(Xc, X), "share": round(float(mask.mean()), 4), "n": int(mask.sum()),
            "body": {"height_cm": round(float(Xc[:, 0].mean()), 1),
                     "weight_kg": round(float(np.mean(wts)), 1) if wts else None,
                     "age_band": _modal_age(Xc),
                     "gender": "female" if Xc[:, 3].mean() >= 0.7 else ("male" if Xc[:, 4].mean() >= 0.7 else "mixed")},
            "size_mix": {k: round(v / tot, 4) for k, v in sorted(mix.items())},
            "return_rate": round(rr, 4) if rr is not None else None, "return_lines": len(ls),
            "top_styles": {"colour_family": {k: round(v / ctot, 3) for k, v in colours.most_common(3)}},
        })
    segments.sort(key=lambda s: -s["share"])
    return {"k": fit["k"], "silhouette": round(fit["silhouette"], 4), "n": len(sids), "segments": segments,
            "_X": X, "_labels": labels}


def describe_group(ds: Dataset, settings: Settings, session_ids: set, gid: str, label: str,
                   kind: str) -> Optional[dict]:
    """A group an action targets (a return group the signal found, or a region), in the same
    shape as the clusters, so every target_segment action's segment_id is on /segments."""
    sess = [s for s in ds.sessions if s["session_id"] in session_ids]
    rows = []
    for s in sess:
        b = ds.body_inputs.get(s["session_id"])
        v = body_vector(b, s.get("size_recommended")) if b else None
        if v is not None:
            rows.append(v)
    if not sess:
        return None
    Xc = np.array(rows) if rows else np.zeros((0, len(FEATURES)))
    lines = [l for l in ds.mature_lines(settings.return_maturity_days) if l.get("session_id") in session_ids]
    mix = Counter(s.get("size_recommended") for s in sess if s.get("size_recommended"))
    tot = sum(mix.values()) or 1
    colours = Counter((ds.products.get(s.get("product_id")) or {}).get("colour_family") for s in sess)
    colours.pop(None, None)
    ctot = sum(colours.values()) or 1
    wts = [float(ds.body_inputs[s["session_id"]]["weight_kg"]) for s in sess
           if ds.body_inputs.get(s["session_id"], {}).get("weight_kg")]
    people = {s.get("visitor_id") or s["session_id"] for s in sess}
    all_people = {s.get("visitor_id") or s["session_id"] for s in ds.sessions if s["session_id"] in ds.body_inputs} or people
    return {
        "id": gid, "kind": kind, "label": label, "share": round(len(people) / max(1, len(all_people)), 4),
        "n": len(people),
        "body": {"height_cm": round(float(Xc[:, 0].mean()), 1) if len(Xc) else None,
                 "weight_kg": round(float(np.mean(wts)), 1) if wts else None,
                 "age_band": _modal_age(Xc) if len(Xc) else None,
                 "gender": (None if not len(Xc) else "female" if Xc[:, 3].mean() >= 0.7
                            else ("male" if Xc[:, 4].mean() >= 0.7 else "mixed"))},
        "size_mix": {k: round(v / tot, 4) for k, v in sorted(mix.items())},
        "return_rate": round(sum(returned(l) for l in lines) / len(lines), 4) if lines else None,
        "return_lines": len(lines),
        "top_styles": {"colour_family": {k: round(v / ctot, 3) for k, v in colours.most_common(3)}},
    }
