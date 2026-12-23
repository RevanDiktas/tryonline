/**
 * Accuracy of the jeans sizer (public/jeans-size.js) on ANSUR II, old quiz against new.
 *
 *     cd frontend && node scripts/eval_jeans_size.mjs <ansur_quiz5.json>
 *
 * The JSON holds, per gender, rows of [height, weight, age, waist, hips, inside leg to the ankle,
 * chest, then the true answer (-1/0/1) to shoulders, chest, waist, hips, legs]: the third each
 * person is really in after height, weight and age (exported with scripts/fit_quiz_answers.py;
 * the dataset is not in the repo). Self-reported height and weight, as a shopper types them.
 *
 *   old quiz  height, weight, age, and chest + belly (men) / bust + hips (women)
 *   new quiz  height, weight, age, and all five questions
 *
 * Answers are taken as true. Real shoppers judge themselves less well, which jeans-size.js
 * allows for (SHAPE_WEIGHT): read these as the ceiling for honest answers.
 *
 * The tape-measured size: the W the sizer's own chart rule gives the measured body (the store
 * chart, or with no chart the typical brand chart: women's hips, men's waist + hips mix) and the
 * L its rule gives the measured leg (nearest, leaning half an inch longer). Before 2026-12-23 the
 * no-chart truth was the waist in inches, the same wrong rule as the sizer, so it could not see
 * that it put everyone one to three W too big.
 * Sizes on offer: W24-W44, L28-L36 in steps of 2.
 */
import { readFileSync } from 'node:fs';
import { quickJeansSize, jeansFromBody, waistChartCurve, parseJeansSize, LENGTH_LEAN_IN } from '../public/jeans-size.js';

const data = JSON.parse(readFileSync(process.argv[2], 'utf8'));
const SIZES = [];
for (let w = 24; w <= 44; w++) for (const l of [28, 30, 32, 34, 36]) SIZES.push(`${w}/${l}`);
const PARSED = SIZES.map((s) => ({ s, ...parseJeansSize(s) }));
// The Sting's men's jeans chart, from their product pages (body waist and hips in cm).
const STING = [
  { label: 'W26/27', waist: '76-79', hips: '88-91' },
  { label: 'W28/29', waist: '80-83', hips: '92-95' },
  { label: 'W30/31', waist: '84-87', hips: '96-99' },
  { label: 'W32/33', waist: '88-91', hips: '100-103' },
  { label: 'W34/36', waist: '92-97', hips: '104-109' },
];
const STING_SIZES = PARSED.filter((p) => p.w >= 26 && p.w <= 36).map((p) => p.s);

function nearest(wc, lc, list) {
  let best = null;
  let bd = Infinity;
  for (const p of list) {
    const d = (wc - p.w) ** 2 + ((lc - p.l) / 2) ** 2;
    if (d < bd) { bd = d; best = p; }
  }
  return best;
}

function run(gender, rows, quiz, chart) {
  const curve = chart ? waistChartCurve(chart, 'waist') : null;
  const list = chart ? PARSED.filter((p) => STING_SIZES.includes(p.s)) : PARSED;
  let n = 0, same = 0, wOne = 0, lOne = 0, both = 0;
  for (const [h, w, age, waist, hips, inseam, , aS, aC, aW, aH, aL] of rows) {
    if (chart && (waist < 74 || waist > 99)) continue;
    const shape = quiz === 'new'
      ? { shoulders: aS, chest: aC, waist: aW, hips: aH, legs: aL }
      : gender === 'male' ? { chest: aC, belly: aW } : { chest: aC, hips: aH };
    const r = quickJeansSize({ gender, height: h, weight: w, age, shape }, chart ? STING_SIZES : SIZES, chart, {});
    if (!r) continue;
    const tape = curve ? curve(waist)
      : jeansFromBody({ gender, waist, hips, inseam, sd: { waist: 0.01, hips: 0.01, inseam: 0.01 } }, ['30/32', '31/32'], null, 'regular').jeans.w;
    const truth = nearest(tape, inseam / 2.54 + LENGTH_LEAN_IN, list);
    const got = parseJeansSize(r.recommendedSize);
    n++;
    if (got.w === truth.w && got.l === truth.l) same++;
    const wok = Math.abs(got.w - truth.w) <= 1;
    const lok = Math.abs(got.l - truth.l) <= 0;
    if (wok) wOne++;
    if (lok) lOne++;
    if (wok && lok) both++;
  }
  const pct = (x) => (Math.round((1000 * x) / n) / 10).toFixed(1).padStart(5);
  console.log(`${gender.padEnd(6)} ${quiz} quiz ${chart ? 'Sting chart' : 'no chart   '} n=${String(n).padStart(4)}  exact W/L ${pct(same)}%  | W within 1 ${pct(wOne)}%  `
    + `| L exact ${pct(lOne)}%  | W within 1 and L exact ${pct(both)}%`);
  return { w_within_one_l_exact: Math.round((100 * both) / n) / 100, waist_within_one: Math.round((100 * wOne) / n) / 100, leg_exact: Math.round((100 * lOne) / n) / 100 };
}

const out = {};
for (const g of ['male', 'female']) {
  run(g, data[g], 'old');
  out[g] = run(g, data[g], 'new');
}
run('male', data.male, 'old', STING);
run('male', data.male, 'new', STING);
console.log('JEANS_ACCURACY =', JSON.stringify(out));
