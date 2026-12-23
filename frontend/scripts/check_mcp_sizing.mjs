/**
 * Offline check for the MCP's sizing (lib/mcp/sizing.ts): letter sizes and W/L jeans, from
 * five-answer quiz profiles and a fit passport, and that jeans get exactly what the store card
 * (public/size-finder.html compute()) gives for the same answers.
 *
 *     cd frontend && node scripts/check_mcp_sizing.mjs
 *
 * sizing.ts is TypeScript: it is transpiled with the project's own typescript into a temp file
 * (imports rewritten to absolute paths) and loaded from there. No network.
 */
import { readFileSync, writeFileSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, dirname, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import ts from 'typescript';
import { quickJeansSize, measuredJeansSize } from '../public/jeans-size.js';

const here = dirname(fileURLToPath(import.meta.url));
const src = resolve(here, '../lib/mcp/sizing.ts');
const out = ts.transpileModule(readFileSync(src, 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2020 },
}).outputText.replace(/from '(\.\.?\/[^']+)'/g, (_m, p) => `from '${pathToFileURL(resolve(dirname(src), p)).href}'`);
const dir = mkdtempSync(join(process.env.TMPDIR || tmpdir(), 'mcp-sizing-'));
const file = join(dir, 'sizing.mjs');
writeFileSync(file, out);
const { sizeFor, garmentFromProduct, MIN_FALLBACK_MATCH } = await import(pathToFileURL(file).href);
rmSync(dir, { recursive: true, force: true });

let failures = 0;
function check(name, cond, detail) {
  console.log(`${cond ? 'ok  ' : 'FAIL'} ${name}${detail ? `  (${detail})` : ''}`);
  if (!cond) failures++;
}
const stock = (labels, out = []) => labels.map((label) => ({ label, available: !out.includes(label) }));

const male = { gender: 'male', height: 180, weight: 80, age: 30, shape: { shoulders: 0, chest: 0, waist: 0, hips: 0, legs: 0 }, fit: 'regular' };
const female = { gender: 'female', height: 168, weight: 62, age: 28, shape: { shoulders: 0, chest: 1, waist: -1, hips: 1, legs: 1 } };
const tee = garmentFromProduct('T-Shirt', 'Logo tee');
const jeansG = garmentFromProduct('Jeans', 'Slim jeans');

// (a) letter sizes
const LETTERS = ['XS', 'S', 'M', 'L', 'XL', 'XXL'];
const a = sizeFor({ basis: 'estimate', answers: male }, stock(LETTERS), tee, undefined, 'NL');
check('letters: a size', !!a && LETTERS.includes(a.size), a && `${a.size} ${a.match}%`);
check('letters: no jeans fields', a && a.shown === undefined && a.jeans === undefined);
check('letters: score per size', a && LETTERS.every((l) => typeof a.scores[l] === 'number'));

// (b) W/L jeans, same answers as the card
const JEANS = [];
for (let w = 28; w <= 38; w++) for (const l of [30, 32, 34]) JEANS.push(`${w}/${l}`);
for (const [name, ans] of [['male', male], ['female', female]]) {
  const r = sizeFor({ basis: 'estimate', answers: ans }, stock(JEANS), jeansG, undefined, 'NL');
  // Exactly the call size-finder.html compute() makes on Shopify (no sizeChart).
  const card = quickJeansSize({ gender: ans.gender, height: ans.height, weight: ans.weight, age: ans.age, shape: ans.shape },
    JEANS, undefined, { preferredFit: ans.fit || 'regular' });
  check(`jeans ${name}: W/L size`, !!r && JEANS.includes(r.size), r && `${r.size} ${r.match}%, W${r.jeans?.w} L${r.jeans?.l}`);
  check(`jeans ${name}: same size as the card`, r && card && r.size === card.recommendedSize, card && card.recommendedSize);
  check(`jeans ${name}: same scores as the card`, r && card && JEANS.every((l) => (r.scores[l] || 0) === (card.scores[l] || 0)));
  check(`jeans ${name}: shown = card's shown, includes best`, r && card && JSON.stringify(r.shown) === JSON.stringify(card.shown) && r.shown.includes(r.size), r && r.shown.join(' '));
  check(`jeans ${name}: reasoning names W and L`, r && /W\d+/.test(r.reasoning) && /L\d+/.test(r.reasoning), r && r.reasoning);
}

// Slim fit and the fit preference reach the jeans path
const slim = sizeFor({ basis: 'estimate', answers: male }, stock(JEANS), jeansG, 'slim', null);
const cardSlim = quickJeansSize(male, JEANS, null, { preferredFit: 'slim' });
check('jeans: fit override passes through', slim && slim.size === cardSlim.recommendedSize, slim && slim.size);

// Old three-question profile (belly) still sizes jeans
const old = { gender: 'male', height: 180, weight: 80, age: 30, shape: { chest: 0, belly: 1 } };
const o = sizeFor({ basis: 'estimate', answers: old }, stock(JEANS), jeansG, undefined, null);
check('jeans: old belly profile still works', !!o && JEANS.includes(o.size), o && o.size);

// Fit passport
const meas = { height: 180, chest: 100, waist: 86, hips: 100, inseam: 80 };
const m = sizeFor({ basis: 'measured', measurements: meas, gender: 'male' }, stock(JEANS), jeansG, undefined, null);
const cardM = measuredJeansSize(meas, 'male', JEANS, undefined, 'regular');
check('jeans measured: same size as the card', m && cardM && m.size === cardM.recommendedSize && m.basis === 'measured', m && `${m.size} ${m.match}%`);
const mNoLeg = sizeFor({ basis: 'measured', measurements: { height: 180, waist: 86 }, gender: 'male' }, stock(JEANS), jeansG, undefined, null);
check('jeans measured, no inseam: leg from height', !!mNoLeg && JEANS.includes(mNoLeg.size), mNoLeg && mNoLeg.size);

// Sold out
const base = sizeFor({ basis: 'estimate', answers: male }, stock(JEANS), jeansG, undefined, null);
const so = sizeFor({ basis: 'estimate', answers: male }, stock(JEANS, [base.size]), jeansG, undefined, null);
check('jeans sold out: best size kept, flagged', so.size === base.size && so.soldOut && !so.allSoldOut);
check('jeans sold out: next in stock is in stock and fits enough',
  so.nextInStock === null || (so.nextInStock !== base.size && so.scores[so.nextInStock] >= MIN_FALLBACK_MATCH), `${so.nextInStock} ${so.nextInStock ? so.scores[so.nextInStock] : ''}%`);
const neigh = base.shown.filter((l) => l !== base.size);
const soMany = sizeFor({ basis: 'estimate', answers: male }, stock(JEANS, [base.size, ...neigh]), jeansG, undefined, null);
check('jeans sold out around the best: no weak fallback named',
  soMany.nextInStock === null || soMany.scores[soMany.nextInStock] >= MIN_FALLBACK_MATCH, `${soMany.nextInStock}`);
const all = sizeFor({ basis: 'estimate', answers: male }, stock(JEANS, JEANS), jeansG, undefined, null);
check('jeans all sold out', all.allSoldOut && all.nextInStock === null);
check('jeans estimate: waist range + length % line',
  /^Waist W\d+ · most people like you wear W\d+(–W\d+)? · Length L\d+ · \d+% fit$/.test(base.fitLine || ''), base.fitLine);

// Labels written other ways ("W32 L32", "32x34") are jeans too
const ALT = ['W30 L32', 'W32 L32', 'W34 L32', 'W32 L34'];
const alt = sizeFor({ basis: 'estimate', answers: male }, stock(ALT), jeansG, undefined, null);
check('jeans: "W32 L32" labels', !!alt && ALT.includes(alt.size) && !!alt.jeans, alt && alt.size);

console.log(failures ? `\n${failures} failed` : '\nall passed');
process.exit(failures ? 1 : 0);
