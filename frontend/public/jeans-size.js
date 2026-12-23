/**
 * Jeans: sizes sold as W/L ("32/32", "W32 L34", "32x34").
 *
 * W is a waist and L an inside-leg length, both in inches, so a jeans size is two numbers and
 * the letter-size engine cannot rank them (every "32/32" would look like an unknown label).
 * This sizes them on two axes, with the same idea of "% match" as the letter sizes: the
 * chance a size fits, averaged over the estimate's own error (sizing-engine.js fitChance).
 *
 *  - Waist (W). From the store's own chart when it has one: the chart says which body waist in
 *    cm each W is for, and brands differ a lot (The Sting puts an 84-87 cm waist, 33-34 inches,
 *    in W30/31). Without a chart, a typical brand chart (TYPICAL, the median of 10 brands): a W
 *    is not the waist in inches, and the result says brands differ. With a store chart, men are
 *    sized on the waist and women on the hips when the chart gives hips, else the waist. On the
 *    typical chart, women on the hips and men on a waist + hips mix (see jeansFromBody).
 *  - Length (L). The inside leg from the crotch to the ankle bone, which is what a jeans L is cut
 *    to ("measure from the crotch to the bottom of the ankle"). Not to the floor: that is 7 cm
 *    longer and put a 1.88 m man in L36, where The Sting's own 1.88 m model wears L32.
 *
 * WHERE THE NUMBERS COME FROM. The waist and hips are size-estimator.js's estimate (ANSUR II,
 * waist at the navel, which sits lower than most brands' waist), and the inside leg is its crotch-to-ankle target, which
 * the quiz's "Your legs" answer moves (scripts/fit_quiz_answers.py). Accuracy: JEANS_ACCURACY.
 *
 * Plain ES module, like size-estimator.js.
 */

import { estimateBody, normalizeGender, validateInput, QUIZ_MODEL } from './size-estimator.js';
import { normalQuantile } from './sizing-engine.js';

// Share of ANSUR II people (five-question quiz, answers as their true third) whose size lands with
// the W within one and the L exactly on what their tape-measured body gives on the typical brand
// chart, no store chart. Measured by scripts/eval_jeans_size.mjs (2026-12-23, after the W stopped
// being read as the waist in inches). The old two-question quiz: men 56%, women 65%. On The
// Sting's men's chart: 70%. Real shoppers judge their build less well than this.
export const JEANS_ACCURACY = {
  male: { w_within_one_l_exact: 0.74, waist_within_one: 0.93, leg_exact: 0.80 },
  female: { w_within_one_l_exact: 0.78, waist_within_one: 0.90, leg_exact: 0.87 },
};

// What a W is for when the product has no chart of its own: the median BODY waist (and hips) in
// cm that published brand charts give each W, 2026-12-23, 10 brands for most sizes (Levi's,
// G-Star, Wrangler (Lee is the same chart), Jack & Jones / JJXX, Tommy Hilfiger, Tommy Jeans,
// Calvin Klein, Scotch & Soda, Garcia, The Sting; source table in docs/research/2026-12-23_jeans_waist_charts.json). A W is NOT the
// waist in inches: a men's W32 is for an 84 cm (33 in) body waist, and brands spread from 81
// (Levi's, exact inches) to 90 cm (Garcia, The Sting). Women's medians land near W x 2.54.
// Sizes in between are interpolated. Hips only where at least three brands give them.
const TYPICAL = {
  male: { 26: [69.0, 82.8], 27: [71.3, 85.5], 28: [74.0, 89.1], 29: [76.5, 91.6], 30: [78.9, 93.0], 31: [81.4, 95.5],
    32: [83.9, 98.0], 33: [86.5, 100.5], 34: [89.4, 103.0], 36: [94.2, 108.0], 38: [99.5, 113.0], 40: [104.1, 118.0],
    42: [108.6, 122.5], 44: [113.9, 127.5] },
  female: { 24: [62.0, 86.0], 25: [64.0, 88.9], 26: [66.5, 91.4], 27: [69.0, 94.0], 28: [71.0, 95.5], 29: [73.7, 98.0],
    30: [75.0, 100.5], 31: [78.5, 103.0], 32: [81.4, 105.8], 33: [84.0, 108.2], 34: [88.5, 113.5], 36: [93.5, 117.5] },
};
function typicalRows(gender) {
  const t = TYPICAL[gender === 'female' ? 'female' : 'male'];
  const ws = Object.keys(t).map(Number).sort((a, b) => a - b);
  const rows = [];
  for (let i = 0; i < ws.length; i++) {
    rows.push({ label: `W${ws[i]}`, waist: [t[ws[i]][0], t[ws[i]][0]], hips: [t[ws[i]][1], t[ws[i]][1]] });
    const next = ws[i + 1];
    for (let w = ws[i] + 1; next && w < next; w++) {   // W35, W37, ...: halfway, as brands that sell them do
      const f = (w - ws[i]) / (next - ws[i]);
      const at = (k) => Math.round((t[ws[i]][k] + f * (t[next][k] - t[ws[i]][k])) * 10) / 10;
      rows.push({ label: `W${w}`, waist: [at(0), at(0)], hips: [at(1), at(1)] });
    }
  }
  return rows;
}
/** The typical brand chart for a gender, as chart rows (same shape as a store's sizeChart). */
export function typicalJeansChart(gender) { return typicalRows(normalizeGender(gender) === 'female' ? 'female' : 'male'); }

const JEANS_RE = /^\s*w?\s*(\d{2})\s*(?:[/x×-]|\s+)\s*l?\s*(\d{2})\s*$/i;

/** { w, l } from a W/L label, or null. */
export function parseJeansSize(label) {
  const m = JEANS_RE.exec(String(label == null ? '' : label));
  if (!m) return null;
  const w = Number(m[1]);
  const l = Number(m[2]);
  if (w < 20 || w > 54 || l < 24 || l > 40) return null;
  return { w, l };
}

/** True when every size of a product is a W/L size. */
export function isJeansSizes(sizes) {
  const list = (sizes || []).map(String).filter((s) => s.trim());
  return list.length >= 2 && list.every((s) => parseJeansSize(s));
}

function cm(v) {
  const n = parseFloat(String(v).replace(',', '.'));
  return isFinite(n) ? n : null;
}
function cmRange(v) {
  if (v == null) return null;
  if (Array.isArray(v)) {
    const a = cm(v[0]);
    const b = cm(v[v.length - 1]);
    return a == null || b == null ? null : [Math.min(a, b), Math.max(a, b)];
  }
  const m = /(\d+(?:[.,]\d+)?)\s*[-–]\s*(\d+(?:[.,]\d+)?)/.exec(String(v));
  if (m) return [cm(m[1]), cm(m[2])];
  const one = cm(v);
  return one == null ? null : [one, one];
}

/**
 * A store's waist chart as a curve from body cm to W.
 * rows: [{ label: 'W30/31' | '30/31' | 'W32' | '32', waist: [84, 87] | '84-87', hips?: ... }]
 *       (cm; a row that covers two W's is a range of body sizes split evenly between them).
 * key:  'waist' | 'hips'. Returns null when fewer than two rows are usable.
 */
export function waistChartCurve(rows, key) {
  const usable = [];
  for (const r of rows || []) {
    const ws = String((r && r.label) || '').match(/\d{2}/g);
    const range = cmRange(r && r[key]);
    if (!ws || !range) continue;
    const nums = ws.map(Number).filter((n) => n >= 20 && n <= 54);
    if (!nums.length) continue;
    usable.push({ w0: Math.min(...nums), w1: Math.max(...nums), lo: range[0], hi: range[1] });
  }
  if (usable.length < 2) return null;
  usable.sort((a, b) => a.lo - b.lo);
  const pts = [];
  usable.forEach((r, i) => {
    // Charts write whole-cm ranges (76-79, 80-83): a row starts and ends halfway to its neighbours.
    const start = i > 0 ? (usable[i - 1].hi + r.lo) / 2 : r.lo - 0.5;
    const end = i < usable.length - 1 ? (r.hi + usable[i + 1].lo) / 2 : r.hi + 0.5;
    pts.push([start, r.w0 - 0.5], [end, r.w1 + 0.5]);
  });
  const clean = pts.filter((p, i) => i === 0 || (p[0] > pts[i - 1][0] && p[1] >= pts[i - 1][1]));
  if (clean.length < 2) return null;
  return (x) => {
    let i = 1;
    while (i < clean.length - 1 && x > clean[i][0]) i++;
    const [x0, y0] = clean[i - 1];
    const [x1, y1] = clean[i];
    return y0 + ((x - x0) * (y1 - y0)) / (x1 - x0);
  };
}

/** Inside leg to the ankle (cm) and its SD, from height (cm), weight (kg) and optionally age. */
export function estimateInseam(gender, height, weight, age) {
  const g = normalizeGender(gender);
  const one = (sex) => {
    const m = QUIZ_MODEL[sex].inseam;
    const a = age == null ? (sex === 'male' ? 30 : 28) : age;
    return { mean: m.coef[0] + m.coef[1] * height + m.coef[2] * weight + m.coef[3] * a, sd: m.sd[0] };
  };
  if (g !== 'unisex') return one(g);
  const x = one('male');
  const y = one('female');
  return { mean: (x.mean + y.mean) / 2, sd: Math.sqrt(Math.max(x.sd, y.sd) ** 2 + ((x.mean - y.mean) / 2) ** 2) };
}

const logistic = (x) => 1 / (1 + Math.exp(-x));
// Same shape as sizing-engine.js fitChance, on an axis whose sizes are `gap` inches apart.
function fitChance(offset, gap) {
  const half = (0.5 + 0.25) * gap;
  const edge = 0.12 * gap;
  return logistic((half - offset) / edge) * logistic((half + offset) / edge);
}
// ASSUMPTION, not measured: a pair of jeans fits a waist up to one inch (2.5 cm) either side of
// the waist it is cut for, fading over about a centimetre. Set in cm, not in W, because brands
// spread their W's differently (The Sting: one W per 2 cm of body). Revisit with returns data.
export const WAIST_FIT_CM = 2.5;
const WAIST_EDGE_CM = 0.6;
function waistFit(offsetCm) {
  return logistic((WAIST_FIT_CM - offsetCm) / WAIST_EDGE_CM) * logistic((WAIST_FIT_CM + offsetCm) / WAIST_EDGE_CM);
}
const FIT_SHIFT = { slim: -0.5, regular: 0, loose: 0.5 };
// Between two lengths, lean longer: an inch too long stacks on the shoe, an inch too short shows
// the ankle. Half an inch, so a leg exactly between L30 and L32 gets L32.
export const LENGTH_LEAN_IN = 0.5;
const W_STEPS = 41;
const L_STEPS = 21;
// One inch of waist matters about as much as two inches of leg (L is sold in steps of two).
const L_WEIGHT = 2;

function gapsOf(values) {
  const u = [...new Set(values)].sort((a, b) => a - b);
  const gap = {};
  u.forEach((v, i) => {
    const d = [i > 0 ? v - u[i - 1] : null, i < u.length - 1 ? u[i + 1] - v : null].filter((x) => x != null);
    gap[v] = d.length ? Math.min(...d) : 1;
  });
  return gap;
}

/**
 * The core: a body (cm, with SDs) against a product's W/L sizes.
 * body  { gender, waist, hips, inseam, sd: { waist, hips, inseam } }
 */
export function jeansFromBody(body, sizes, chartRows, preferredFit) {
  const parsed = (sizes || []).map((s) => ({ label: String(s), ...parseJeansSize(s) })).filter((s) => s.w != null);
  if (!parsed.length || body.inseam == null) return null;
  const gender = normalizeGender(body.gender);
  // The store's own chart when it has a usable one, else the typical brand chart (TYPICAL).
  const storeRows = (chartRows || []).length ? chartRows : null;
  const hasHips = (storeRows || []).some((r) => cmRange(r && r.hips));
  const ownKey = gender === 'female' && hasHips && body.hips != null ? 'hips' : 'waist';
  const ownCurve = storeRows && body[ownKey] != null ? waistChartCurve(storeRows, ownKey) : null;
  // No chart of its own: the typical brand chart. Our waist is at the navel (ANSUR), lower and
  // wider than the waist most brands size on (narrowest point, or the waistband), so on its own
  // it puts everyone one to three W too big. Hips are measured the same way everywhere. Women are
  // sized on the hips (as size-estimator.js does for all women's bottoms). Men on the mean of
  // the W their waist gives and the W their hips give, so a belly still counts.
  // ASSUMPTION, not measured: the 50/50 mix. Revisit with jeans orders and returns.
  let key = ownCurve ? ownKey : 'waist';
  let curve = ownCurve;
  if (!curve) {
    const rows = typicalRows(gender);
    const byWaist = waistChartCurve(rows, 'waist');
    const byHips = waistChartCurve(rows, 'hips');
    if (gender === 'female' && body.hips != null) { key = 'hips'; curve = byHips; }
    else if (body.waist != null && body.hips != null) {
      const gap = body.hips - body.waist;   // moves with the waist across the estimate's spread
      curve = (x) => (byWaist(x) + byHips(x + gap)) / 2;
    } else curve = byWaist;
  }
  if (body[key] == null) return null;
  const toW = curve;
  const shift = FIT_SHIFT[preferredFit] || 0;
  const wGap = gapsOf(parsed.map((s) => s.w));
  const lGap = gapsOf(parsed.map((s) => s.l));
  const sdK = (body.sd && body.sd[key]) || 2.5;
  const sdL = (body.sd && body.sd.inseam) || 2.5;

  const sums = parsed.map(() => 0);
  // The two halves of a W/L fit on their own: the chance the waist fits and the chance the
  // length does. Their product is the whole size's chance (sums), which on a jeans run tops out
  // near 40% because each half spreads over two neighbours; read alone, each half is what a
  // shopper means by "will it fit".
  const wSums = parsed.map(() => 0);
  const lSums = parsed.map(() => 0);
  for (let j = 0; j < L_STEPS; j++) {
    const lc = (body.inseam + normalQuantile((j + 0.5) / L_STEPS) * sdL) / 2.54 + LENGTH_LEAN_IN;
    parsed.forEach((s, k) => { lSums[k] += fitChance(lc - s.l, lGap[s.l]); });
  }
  const tally = {};
  for (let i = 0; i < W_STEPS; i++) {
    const x = body[key] + normalQuantile((i + 0.5) / W_STEPS) * sdK;
    const wc = toW(x) + shift;
    const cmPerW = 1 / Math.max(1e-3, toW(x + 0.5) - toW(x - 0.5)); // the chart's local spread
    parsed.forEach((s, k) => { wSums[k] += waistFit((wc - s.w) * cmPerW); });
    for (let j = 0; j < L_STEPS; j++) {
      const lc = (body.inseam + normalQuantile((j + 0.5) / L_STEPS) * sdL) / 2.54 + LENGTH_LEAN_IN;
      let best = 0;
      let bestD = Infinity;
      parsed.forEach((s, k) => {
        sums[k] += waistFit((wc - s.w) * cmPerW) * fitChance(lc - s.l, lGap[s.l]);
        const d = (wc - s.w) ** 2 + ((lc - s.l) / L_WEIGHT) ** 2;
        if (d < bestD) { bestD = d; best = k; }
      });
      tally[parsed[best].label] = (tally[parsed[best].label] || 0) + 1;
    }
  }
  const n = W_STEPS * L_STEPS;
  const scores = {};
  parsed.forEach((s, k) => { scores[s.label] = Math.round((100 * sums[k]) / n); });
  const waistScores = {};
  const lengthScores = {};
  parsed.forEach((s, k) => {
    waistScores[s.label] = Math.round((100 * wSums[k]) / W_STEPS);
    lengthScores[s.label] = Math.round((100 * lSums[k]) / L_STEPS);
  });
  const probabilities = Object.keys(tally)
    .map((size) => ({ size, p: Math.round((tally[size] / n) * 100) / 100 }))
    .sort((a, b) => b.p - a.p);
  let recommendedSize = probabilities[0].size;
  for (const s of parsed) if (scores[s.label] > scores[recommendedSize]) recommendedSize = s.label;
  // A near tie between two lengths of the same waist goes to the longer one (see LENGTH_LEAN_IN).
  const bestP = parsed.find((s) => s.label === recommendedSize);
  const longer = parsed.filter((s) => s.w === bestP.w && s.l > bestP.l).sort((a, b) => a.l - b.l)[0];
  let betweenLengths = null;
  if (longer && scores[longer.label] >= scores[recommendedSize] - 4) {
    betweenLengths = [bestP.l, longer.l];
    recommendedSize = longer.label;
  } else {
    const shorter = parsed.filter((s) => s.w === bestP.w && s.l < bestP.l).sort((a, b) => b.l - a.l)[0];
    if (shorter && scores[shorter.label] >= scores[recommendedSize] - 4) betweenLengths = [shorter.l, bestP.l];
  }
  const own = probabilities.find((x) => x.size === recommendedSize);
  const second = probabilities.find((x) => x.size !== recommendedSize && x.p >= 0.25);

  // Where each size would sit on this body, in words, from the middle of the estimate.
  const wMid = toW(body[key]) + shift;
  const lMid = body.inseam / 2.54 + LENGTH_LEAN_IN;
  const areas = {};
  const feel = {};
  for (const s of parsed) {
    const words = [];
    const dw = wMid - s.w;
    const dl = lMid - s.l;
    if (dw > 0.75 * wGap[s.w]) words.push(key === 'hips' ? 'snug at the hips' : 'snug at the waist');
    else if (dw < -0.75 * wGap[s.w]) words.push(key === 'hips' ? 'roomy at the hips' : 'roomy at the waist');
    if (dl > 0.75 * lGap[s.l]) words.push('short in the leg');
    else if (dl < -0.75 * lGap[s.l]) words.push('long in the leg');
    if (words.length) areas[s.label] = words.join(', ');
    feel[s.label] = dw > 0.75 * wGap[s.w] ? 'snug' : dw < -0.75 * wGap[s.w] ? 'roomy' : 'right';
  }

  // The card shows the best size and its nearest neighbours, not all of a jeans run.
  const best = parsed.find((s) => s.label === recommendedSize);
  const near = parsed
    .slice()
    .sort((a, b) => scores[b.label] - scores[a.label] || Math.abs(a.w - best.w) - Math.abs(b.w - best.w))
    .slice(0, 6);
  if (!near.includes(best)) near.push(best);
  const shown = near.sort((a, b) => a.w - b.w || a.l - b.l).map((s) => s.label);

  // Name the W the size itself has when the waist sits within one of it (a waist right between
  // two W's would otherwise read "about W34" under a recommended W33).
  const recW = parseJeansSize(recommendedSize).w;
  const wNear = Math.abs(wMid - recW) <= 1 ? recW : Math.round(wMid);
  const lNear = Math.round(lMid);
  const parts = [`Your waist is about W${wNear} ${ownCurve ? 'on this size chart' : ''} and your leg about L${lNear}.`.replace('  ', ' ')];
  const ws = parsed.map((s) => s.w);
  const top = Math.max(...ws);
  const low = Math.min(...ws);
  const outside = wMid > top + 1 ? 'above' : wMid < low - 1 ? 'below' : null;
  if (outside) parts.push(outside === 'above'
    ? `That is above the largest waist this pair comes in (W${top}), so it will likely be tight.`
    : `That is below the smallest waist this pair comes in (W${low}), so it will likely be loose.`);
  else if (betweenLengths) parts.push(`You are between L${betweenLengths[0]} and L${betweenLengths[1]}: L${betweenLengths[1]} sits on the shoe, L${betweenLengths[0]} ends at the ankle.`);
  else if (second) parts.push(`You are between ${recommendedSize} and ${second.size}.`);
  if (!ownCurve) parts.push('This product has no size chart, so this is a typical brand\'s W; brands run up to two sizes apart, so check the brand\'s own chart if it has one.');
  return {
    recommendedSize,
    confidence: Math.round((own ? own.p : 0) * 100),
    probabilities,
    scores,
    waistScores,
    lengthScores,
    // The W's on offer within one of the best: where an estimate's waist lands about 9 times in
    // 10 (JEANS_ACCURACY waist_within_one). Shown instead of a waist % for an estimate.
    waistRange: (() => {
      const near = [...new Set(parsed.map((s) => s.w))].filter((w) => Math.abs(w - bestP.w) <= 1).sort((a, b) => a - b);
      return [near[0], near[near.length - 1]];
    })(),
    alternative: second ? second.size : null,
    anchor: 'jeans',
    jeans: { key, chart: !!ownCurve, w: wMid, l: lMid },
    shown,
    areas,
    feel,
    outside,
    reasoning: parts.join(' '),
  };
}

/**
 * The one line under a jeans size, for the card and the MCP: the waist as a range for an estimate
 * (a W is 2.5 cm, finer than a quiz can place a waist, so its % reads low even when it is right)
 * or as a % when measured, and the length with its %.
 *   estimate: "Waist W33 · most people like you wear W32–W34 · Length L34 · 89% fit"
 *   measured: "Waist W33 · 72% fit · Length L34 · 89% fit"
 */
export function jeansLine(r, basis) {
  const best = r && parseJeansSize(r.recommendedSize);
  if (!best) return '';
  const len = `Length L${best.l} · ${Math.round((r.lengthScores || {})[r.recommendedSize] || 0)}% fit`;
  if (basis === 'measured') return `Waist W${best.w} · ${Math.round((r.waistScores || {})[r.recommendedSize] || 0)}% fit · ${len}`;
  const [lo, hi] = r.waistRange || [best.w, best.w];
  const range = lo === hi ? `W${lo}` : `W${lo}–W${hi}`;
  return `Waist W${best.w} · most people like you wear ${range} · ${len}`;
}

/** From the quiz: same input as size-estimator.js quickSize. */
export function quickJeansSize(input, sizes, chartRows, opts) {
  if (!input || validateInput(input)) return null;
  const est = estimateBody(input, { keepWaist: true });
  if (!est) return null;
  const age = input.age != null && input.age !== '' ? Number(input.age) : null;
  // The five-question quiz estimates the leg itself (with the legs answer); older profiles do not.
  const ins = est.measurements.inseam != null
    ? { mean: est.measurements.inseam, sd: est.sd.inseam }
    : estimateInseam(est.gender, Number(input.height), Number(input.weight), age);
  const r = jeansFromBody({
    gender: est.gender,
    waist: est.measurements.waist,
    hips: est.measurements.hips,
    inseam: ins.mean,
    sd: { waist: est.sd.waist, hips: est.sd.hips, inseam: est.extrapolated && est.measurements.inseam == null ? ins.sd * 1.5 : ins.sd },
  }, sizes, chartRows, (opts && opts.preferredFit) || 'regular');
  return r && { ...r, measurements: { ...est.measurements, inseam: Math.round(ins.mean * 10) / 10 }, extrapolated: est.extrapolated };
}

/** From a measured body (fit passport). The leg comes from the height when it was not measured. */
export function measuredJeansSize(measurements, gender, sizes, chartRows, preferredFit) {
  const m = measurements || {};
  let inseam = m.inseam;
  let sdL = 2;
  if (inseam == null && m.height != null) {
    const g = normalizeGender(gender);
    const e = estimateInseam(g, m.height, m.weight != null ? m.weight : g === 'female' ? 65 : 80, null);
    inseam = e.mean;
    sdL = e.sd;
  }
  return jeansFromBody({ gender, waist: m.waist, hips: m.hips, inseam, sd: { waist: 2.5, hips: 2.5, inseam: sdL } },
    sizes, chartRows, preferredFit);
}
