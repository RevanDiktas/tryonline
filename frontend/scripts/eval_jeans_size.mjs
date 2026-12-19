/**
 * Accuracy of the jeans sizer (public/jeans-size.js) on ANSUR II.
 *
 *     cd frontend && node scripts/eval_jeans_size.mjs <ansur_jeans.json>
 *
 * The JSON holds, per gender, rows of [height cm, weight kg, age, waist cm, hips cm, inside leg cm]
 * from the two ANSUR II CSVs (self-reported height and weight, as a shopper types them; the
 * dataset is not in the repo, see scripts/fit_jeans_estimator.py).
 *
 * Every person takes the quiz as a shopper would: height, weight, age, and the build question
 * (men: Belly, women: Hips), answered by which third of their height-and-weight group they are
 * really in. Their tape-measured size is the W/L nearest their measured waist (or, on a chart,
 * the chart's W for it) and inside leg. Sizes on offer: W24-W44, L28-L36 in steps of 2.
 */
import { readFileSync } from 'node:fs';
import { estimateBody } from '../public/size-estimator.js';
import { quickJeansSize, waistChartCurve, parseJeansSize } from '../public/jeans-size.js';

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

function nearest(wc, lc) {
  let best = null;
  let bd = Infinity;
  for (const p of PARSED) {
    const d = (wc - p.w) ** 2 + ((lc - p.l) / 2) ** 2;
    if (d < bd) { bd = d; best = p; }
  }
  return best;
}

function run(gender, allRows, chart) {
  // Rows the quiz itself would refuse (an implausible self-reported height or weight) are left out.
  const rows = allRows.filter(([h, w, age]) => estimateBody({ gender, height: h, weight: w, age }));
  const key = 'waist';
  const answer = gender === 'male' ? 'belly' : 'hips';
  const target = gender === 'male' ? 'waist' : 'hips';
  // Thirds of "my build against people of my height and weight", from the unanswered estimate.
  const res = rows.map(([h, w, age, waist, hips]) => {
    const e = estimateBody({ gender, height: h, weight: w, age }, { keepWaist: true });
    return (target === 'waist' ? waist : hips) - e.measurements[target];
  });
  const sorted = res.slice().sort((a, b) => a - b);
  const lo = sorted[Math.floor(sorted.length / 3)];
  const hi = sorted[Math.floor((2 * sorted.length) / 3)];
  const curve = chart ? waistChartCurve(chart, key) : null;
  let n = 0, same = 0, wOne = 0, lOne = 0, bothOne = 0;
  rows.forEach(([h, w, age, waist, hips, inseam], i) => {
    if (chart && (waist < 74 || waist > 99)) return; // outside the chart's run
    const third = res[i] < lo ? -1 : res[i] > hi ? 1 : 0;
    const r = quickJeansSize({ gender, height: h, weight: w, age, shape: { [answer]: third } },
      chart ? PARSED.filter((p) => p.w >= 26 && p.w <= 36).map((p) => p.s) : SIZES, chart, {});
    if (!r) return;
    const truth = nearest(curve ? curve(waist) : waist / 2.54, inseam / 2.54);
    const got = parseJeansSize(r.recommendedSize);
    n++;
    if (got.w === truth.w && got.l === truth.l) same++;
    const wok = Math.abs(got.w - truth.w) <= 1;
    const lok = Math.abs(got.l - truth.l) <= 2;
    if (wok) wOne++;
    if (lok) lOne++;
    if (wok && lok) bothOne++;
  });
  const pct = (x) => Math.round((1000 * x) / n) / 10;
  console.log(`${gender.padEnd(6)} ${chart ? 'The Sting chart' : 'no chart       '} n=${n}  same W/L as tape ${pct(same)}%  | W within 1 inch ${pct(wOne)}%  `
    + `| L within one size ${pct(lOne)}%  | both within one ${pct(bothOne)}%`);
  return { both_within_one: Math.round((100 * bothOne) / n) / 100, waist_within_one: Math.round((100 * wOne) / n) / 100, leg_within_one: Math.round((100 * lOne) / n) / 100 };
}

const out = { male: run('male', data.male), female: run('female', data.female) };
run('male', data.male, STING);
console.log('JEANS_ACCURACY =', JSON.stringify(out));
