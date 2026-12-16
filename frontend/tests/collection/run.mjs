// Consent-gated collection, end to end in headless Chromium.
//   cd frontend/tests/collection && node run.mjs [filter]
// Node 20. Uses playwright-core (PLAYWRIGHT_CORE) and the cached headless Chromium (CHROME_BIN),
// liquidjs from COLLECTION_DEPS. Nothing leaves the machine (see harness.mjs).
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import * as H from './harness.mjs';
import * as C from './contract.mjs';

const { PRODUCT, SHOP } = H;
const tests = [];
const test = (name, fn) => tests.push({ name, fn });
const V = (i) => String(PRODUCT.variants[i].id);   // S, M, L, XL

function noViolations(state, consented, extra) {
  const v = C.all(state, { consented, ...(extra || {}) });
  assert.deepEqual(v, [], 'contract violations:\n  ' + v.join('\n  '));
  assert.deepEqual(state.errors, [], 'page errors:\n  ' + state.errors.join('\n  '));
  assert.deepEqual(state.blocked, [], 'unexpected outbound requests:\n  ' + state.blocked.join('\n  '));
  if (consented === true) assert.equal(H.beacons(state, 'n').length, 0, 'counts sent for a consented visitor (double count)');
}
// Our analytics keys on the store's domain (the size card's own tryon_size_* keys are the
// shopper's answers for the feature, see docs/compliance/STORAGE_LIST.md).
const ANALYTICS_KEYS = ['tryon_vid', 'tryon_vid_first', 'tryon_sids', 'tryon_sent_visit', 'tryon_sent_used', 'tryon_consent_sent'];
async function analyticsStorage(page) {
  return page.evaluate((keys) => {
    const out = {};
    try { keys.forEach((k) => { const v = localStorage.getItem(k); if (v !== null) out[k] = v; }); } catch (e) {}
    try { const t = sessionStorage.getItem('tryon_touch'); if (t !== null) out.tryon_touch = t; } catch (e) {}
    return out;
  }, ANALYTICS_KEYS);
}
const countKinds = (state) => H.beacons(state, 'n').map((c) => c.body.k);
// sameCart: no answer (not a refusal). The cart the shopper is using may carry the session ids
// and nothing else (same-cart rule, Revan 2026-12-16); a refusal gets no cart write at all.
const SAME_CART_KEYS = ['_tryon_session_id', '_tryon_session_ids'];
const nothingNew = (state, { sameCart = false } = {}) => {
  for (const p of ['/api/events/interactions', '/api/events/body-inputs'])
    assert.equal(H.calls(state, p).length, 0, p + ' sent without consent');
  for (const c of H.calls(state, '/cart/update.js')) {
    assert.ok(sameCart, '/cart/update.js sent without consent');
    const a = (c.body && c.body.attributes) || {};
    for (const [k, v] of Object.entries(a))
      assert.ok(SAME_CART_KEYS.includes(k) || (k === '_tryon_visitor_id' && v === ''), 'cart attribute without consent: ' + k);
  }
  assert.equal(state.cart.attributes._tryon_visitor_id || '', '', 'no visitor id on the cart without consent');
  assert.deepEqual(H.beacons(state).filter((c) => c.body.t !== 'n').map((c) => c.body.t), [], 'identified beacons without consent');
  assert.equal(H.tracks(state, 'quiz_answer').length, 0, 'quiz_answer without consent');
};

// Opens the Find my size card, answers the quiz and adds the recommended size.
async function sizeFlow(page, state, { age, add = true } = {}) {
  await page.click('[data-tryon-size-open]');
  const f = await H.doQuiz(page, { age });
  await f.locator('#add').waitFor({ state: 'visible', timeout: 8000 });
  await H.until(() => H.tracks(state, 'size_recommended').length);
  if (add) await f.locator('#add').click();
  return f;
}

// ---------------------------------------------------------------- matrix
test('consent granted: size finder end to end', async () => {
  const { page, state, context } = await H.open({ blocks: 'size', consent: 'granted', query: { utm_source: 'ig', utm_campaign: 'winter' } });
  await page.mouse.wheel(0, 3000);
  await page.click('#size-M');
  await page.click('#size-chart-link');
  await sizeFlow(page, state);
  const ok = await H.until(() => H.beacons(state, 'cart_ok')[0]);
  assert.ok(ok, 'cart_ok beacon');
  const sid = state.sessions[0];
  const add = H.calls(state, '/cart/add.js')[0].body.items[0];
  assert.equal(String(add.id), ok.body.variant_id, 'cart_ok carries the variant really added');
  assert.deepEqual(add.properties, { _tryon_size: ok.body.size, _tryon_source: 'size_finder', _tryon_session_id: sid, _tryon_c: '1' }, 'line properties with consent, marked');
  assert.equal(ok.body.sid, sid);
  assert.equal(ok.body.product_id, String(PRODUCT.id));
  // cart attributes
  await H.until(() => state.cart.attributes._tryon_session_ids);
  assert.equal(state.cart.attributes._tryon_session_id, sid);
  assert.equal(state.cart.attributes._tryon_session_ids, sid);
  assert.match(state.cart.attributes._tryon_visitor_id, /^v_[0-9a-f]{32}$/);
  assert.equal(await H.shopStorage(page, 'tryon_sids'), sid, 'tryon_sids for the checkout pixel');
  // session
  const s = H.calls(state, '/api/events/tryon-session')[0].body;
  assert.equal(s.source, 'size_finder');
  assert.equal(s.shopify_product_id, String(PRODUCT.id));
  assert.equal(s.product_handle, PRODUCT.handle);
  assert.equal(s.visitor_id, state.cart.attributes._tryon_visitor_id);
  assert.deepEqual(s.context.utm, { source: 'ig', campaign: 'winter' });
  assert.equal(s.context.is_returning, false);
  assert.equal(s.context.device_class, 'desktop');
  assert.equal(s.context.timezone, 'Europe/Amsterdam');
  // quiz answers and body inputs
  const answers = H.tracks(state, 'quiz_answer').map((c) => c.body.metadata.step);
  assert.deepEqual(answers, ['gender', 'height', 'weight', 'age', 'shape-chest', 'shape-hips', 'fit']);
  const bi = await H.until(() => H.calls(state, '/api/events/body-inputs')[0]);
  assert.ok(bi, 'body-inputs sent');
  assert.equal(bi.body.session_id, sid);
  assert.deepEqual({ g: bi.body.gender, h: bi.body.height_cm, w: bi.body.weight_kg, a: bi.body.age_band, s: bi.body.shape, f: bi.body.fit_preference },
    { g: 'female', h: 166, w: 64, a: '25-34', s: { chest: 0, hips: 1 }, f: 'regular' });
  // interactions: page and card
  await page.evaluate(() => { document.dispatchEvent(new Event('visibilitychange')); Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true }); document.dispatchEvent(new Event('visibilitychange')); });
  for (const f of page.frames()) await f.evaluate(() => window.TryonCollect && window.TryonCollect.flush()).catch(() => {});
  await H.until(() => H.calls(state, '/api/events/interactions').some((c) => c.body.surface === 'size_finder'));
  const pdp = H.calls(state, '/api/events/interactions').filter((c) => c.body.surface === 'pdp').flatMap((c) => c.body.points);
  const els = pdp.map((p) => p.el);
  for (const e of ['size_option', 'size_chart', 'tryon_button']) assert.ok(els.includes(e), 'pdp point ' + e + ' in ' + els);
  assert.ok(pdp.some((p) => p.k === 'scroll' && p.v === 100), 'scroll 100');
  assert.ok(pdp.some((p) => p.k === 'dwell' && p.v > 0), 'page dwell');
  assert.ok(pdp.some((p) => p.k === 'size_chart_view'), 'size chart view');
  const btn = pdp.find((p) => p.el === 'tryon_button');
  assert.ok(btn.x >= 0 && btn.x <= 1 && btn.y >= 0 && btn.y <= 1, 'element-relative x,y');
  const card = H.calls(state, '/api/events/interactions').filter((c) => c.body.surface === 'size_finder').flatMap((c) => c.body.points);
  assert.ok(card.some((p) => p.k === 'dwell' && p.el === 'quiz:height'), 'quiz step dwell');
  assert.ok(card.some((p) => p.k === 'open'), 'card open');
  assert.equal(H.calls(state, '/api/events/consent').length, 1, 'consent logged once');
  assert.equal(H.tracks(state).filter((c) => /cart_add_/.test(c.body.event_type)).length, 0);
  noViolations(state, true);
  await context.close();
  return { examples: state };
});

test('consent denied: nothing new is collected, the widget still works', async () => {
  const { page, state, context } = await H.open({ blocks: 'size', consent: 'denied' });
  await page.click('#size-M');
  await sizeFlow(page, state);
  await H.until(() => H.calls(state, '/cart/add.js').length);
  await H.sleep(600);
  for (const f of page.frames()) await f.evaluate(() => window.TryonCollect && window.TryonCollect.flush()).catch(() => {});
  await H.sleep(200);
  nothingNew(state);
  assert.equal(H.calls(state, '/api/events/consent').length, 0, 'no consent row for an unknown visitor');
  assert.equal(await H.shopStorage(page, 'tryon_vid'), null, 'no visitor id written');
  assert.equal(await H.shopStorage(page, 'tryon_sids'), null);
  assert.equal(H.calls(state, '/cart/add.js').length, 1, 'add to cart still works');
  assert.deepEqual(Object.keys(H.calls(state, '/cart/add.js')[0].body.items[0].properties).sort(), ['_tryon_size', '_tryon_source'], 'no session id on the line without consent');
  // ID-free counts only: no vid, no sid, nothing stored for them
  await H.until(() => countKinds(state).includes('cart_ok'));
  assert.deepEqual([...new Set(countKinds(state))].sort(), ['cart_ok', 'pdp_view', 'size_shown', 'widget_opened', 'widget_shown']);
  assert.equal(countKinds(state).filter((k) => k === 'size_shown').length, 1, 'size_shown once per page');
  assert.deepEqual(await analyticsStorage(page), {}, 'nothing stored for analytics');
  noViolations(state, false);
  await context.close();
});

test('API absent (no Shopify loader): allowed by default', async () => {
  const { page, state, context } = await H.open({ blocks: 'size', consent: 'nonshopify' });
  await sizeFlow(page, state);
  assert.ok(await H.until(() => H.beacons(state, 'cart_ok')[0]));
  assert.ok(await H.until(() => state.cart.attributes._tryon_session_ids));
  assert.equal(H.calls(state, '/api/events/consent').length, 0, 'no banner, no consent row');
  assert.ok(H.calls(state, '/api/events/tryon-session')[0].body.visitor_id);
  noViolations(state, true);
  await context.close();
});

test('API already loaded by the theme', async () => {
  const { page, state, context } = await H.open({ blocks: 'size', consent: 'loaded' });
  assert.ok(await H.until(() => H.beacons(state, 'visit')[0], 2000));
  assert.equal(await page.evaluate(() => window.__loadFeaturesCalls.length), 0, 'no need to load it again');
  noViolations(state, true);
  await context.close();
});

test('slow consent API: nothing before it answers, collection starts when it does', async () => {
  const { page, state, context } = await H.open({ blocks: 'size', consent: 'slow', query: { delay: '4500' } });
  await page.click('#size-M');
  await H.sleep(3500);
  assert.equal(await H.shopStorage(page, 'tryon_vid'), null, 'no visitor id while waiting');
  assert.equal(H.beacons(state).filter((c) => c.body.t !== 'n').length, 0, 'no identified beacon while waiting');
  assert.deepEqual(await page.evaluate(() => window.__loadFeaturesCalls), [[{ name: 'consent-tracking-api', version: '0.1' }]]);
  assert.ok(await H.until(() => H.beacons(state, 'visit')[0], 3000), 'visit after the late answer');
  assert.ok(await H.shopStorage(page, 'tryon_vid'));
  await sizeFlow(page, state);
  assert.ok(await H.until(() => H.beacons(state, 'cart_ok')[0]));
  // The 3 s wait ran out first: that page view was counted without an id, then consent came.
  noViolations(state, () => true);
  await context.close();
});

test('consent API errors or hangs: fails closed', async () => {
  for (const consent of ['error', 'hang', 'throwing']) {
    const { page, state, context } = await H.open({ blocks: 'size', consent });
    await sizeFlow(page, state);
    await H.until(() => H.calls(state, '/cart/add.js').length);
    await H.sleep(3300);
    nothingNew(state, { sameCart: true });
    assert.ok(await H.until(() => state.cart.attributes._tryon_session_ids), consent + ': same-cart session ids on the cart');
    assert.equal(await H.shopStorage(page, 'tryon_vid'), null, consent + ': no visitor id');
    const s = H.calls(state, '/api/events/tryon-session')[0].body;
    assert.deepEqual(s.context, { consent_analytics: null }, consent + ': unknown, not a refusal');
    noViolations(state, false);
    await context.close();
  }
});

test('EU denied, then granted mid-session (and revoked again)', async () => {
  const { page, state, context } = await H.open({ blocks: 'size', consent: 'denied' });
  await page.click('[data-tryon-size-open]');
  const f = await H.until(() => H.sizeFrame(page));
  await f.locator('.ask .pick', { hasText: 'Women' }).waitFor();
  await H.sleep(300);
  nothingNew(state);
  const grantedAt = Date.now();
  await page.evaluate(() => window.__setConsent(true));
  const c = await H.until(() => H.calls(state, '/api/events/consent')[0]);
  assert.equal(c.body.analytics, true);
  assert.ok(await H.until(() => H.beacons(state, 'visit')[0]), 'visit after grant');
  await H.doQuiz(page, { frame: f });
  assert.ok(await H.until(() => H.calls(state, '/api/events/body-inputs')[0]), 'body inputs after grant');
  assert.equal(H.tracks(state, 'quiz_answer').length, 7);
  await f.locator('#add').click();
  assert.ok(await H.until(() => H.beacons(state, 'cart_ok')[0]));
  // revoke: no more points, no more beacons
  await page.evaluate(() => window.__setConsent(false));
  const c2 = await H.until(() => H.calls(state, '/api/events/consent')[1]);
  assert.equal(c2.body.analytics, false, 'refusal logged for the now-known visitor');
  const before = H.calls(state, '/api/events/interactions').length;
  await page.click('#size-L');
  await page.evaluate(() => window.TryonTraffic.flush());
  for (const fr of page.frames()) await fr.evaluate(() => window.TryonCollect && (window.TryonCollect.point('click', 'x'), window.TryonCollect.flush())).catch(() => {});
  await H.sleep(300);
  assert.equal(H.calls(state, '/api/events/interactions').length, before, 'nothing after revoke');
  // The card's session was made before the grant: it rightly has no visit context.
  noViolations(state, (call) => call.at >= grantedAt);
  await context.close();
});

test('cart already has other attributes: merged, not clobbered', async () => {
  const old = [randomUUID(), randomUUID()];
  const { page, state, context } = await H.open({ blocks: 'size', cart: { attributes: { gift_note: 'for mum', _mr: 'abc', _tryon_session_ids: old.join(',') } } });
  await sizeFlow(page, state);
  await H.until(() => H.beacons(state, 'cart_ok')[0]);
  await H.until(() => (state.cart.attributes._tryon_session_ids || '').split(',').length === 3);
  assert.equal(state.cart.attributes.gift_note, 'for mum');
  assert.equal(state.cart.attributes._mr, 'abc');
  assert.deepEqual(state.cart.attributes._tryon_session_ids.split(','), [...old, state.sessions[0]]);
  for (const u of H.calls(state, '/cart/update.js')) assert.deepEqual(Object.keys(u.body.attributes).filter((k) => !C.CART_KEYS.includes(k)), []);
  noViolations(state, true);
  await context.close();
});

test('11 sessions: the list keeps the newest 10, in order, with concurrent calls', async () => {
  const { page, state, context } = await H.open({ blocks: 'size' });
  const ids = Array.from({ length: 11 }, () => randomUUID());
  await page.evaluate((list) => Promise.all(list.map((s) => window.TryonTraffic.used(s))), ids);
  assert.deepEqual(state.cart.attributes._tryon_session_ids.split(','), ids.slice(1));
  assert.equal(state.cart.attributes._tryon_session_id, ids[10]);
  assert.equal(await H.shopStorage(page, 'tryon_sids'), ids.slice(1).join(','));
  // the same session again: no second write
  const n = H.calls(state, '/cart/update.js').length;
  await page.evaluate((s) => window.TryonTraffic.used(s), ids[10]);
  assert.equal(H.calls(state, '/cart/update.js').length, n);
  noViolations(state, true);
  await context.close();
});

test('store refuses the add: cart_fail with the variant, no cart_ok', async () => {
  const { page, state, context } = await H.open({ blocks: 'size', reject: new Set(PRODUCT.variants.map((v) => v.id)) });
  await sizeFlow(page, state);
  const fail = await H.until(() => H.beacons(state, 'cart_fail')[0]);
  assert.ok(fail);
  assert.equal(fail.body.variant_id, String(H.calls(state, '/cart/add.js')[0].body.items[0].id));
  assert.equal(fail.body.sid, state.sessions[0]);
  assert.ok(fail.body.size);
  await H.sleep(300);
  assert.equal(H.beacons(state, 'cart_ok').length, 0);
  noViolations(state, true);
  await context.close();
});

test('storage blocked on the store: no crash, sessions still reach the cart', async () => {
  const { page, state, context } = await H.open({ blocks: 'size', blockShopStorage: true });
  await sizeFlow(page, state);
  await H.until(() => H.calls(state, '/cart/add.js').length);
  await H.until(() => state.cart.attributes._tryon_session_ids);
  assert.equal(state.cart.attributes._tryon_session_ids, state.sessions[0]);
  assert.equal(state.cart.attributes._tryon_visitor_id, undefined, 'no visitor id without storage');
  assert.equal(H.beacons(state).length, 0, 'beacons need a visitor id');
  const ctx = H.calls(state, '/api/events/tryon-session')[0].body.context;
  assert.equal(ctx.consent_analytics, true, 'consent still reaches the card');
  noViolations(state, true, { noVid: true });
  await context.close();
});

test('mobile with touch: taps, device context', async () => {
  const { page, state, context } = await H.open({ blocks: 'size', mobile: true });
  await page.tap('#size-S');
  await page.tap('[data-tryon-size-open]');
  const f = await H.until(() => H.sizeFrame(page));
  await H.doQuiz(page, { frame: f });
  await H.until(() => H.calls(state, '/api/events/tryon-session')[0]);
  await page.evaluate(() => window.TryonTraffic.flush());
  const pts = await H.until(() => H.calls(state, '/api/events/interactions').flatMap((c) => c.body.points).filter((p) => p.k === 'tap'));
  assert.ok(pts && pts.some((p) => p.el === 'tryon_button' && 'x' in p), 'tap on our button with position');
  const ctx = H.calls(state, '/api/events/tryon-session')[0].body.context;
  assert.equal(ctx.device_class, 'mobile');
  assert.equal(ctx.os, 'iOS');
  assert.equal(ctx.viewport, '390x844');
  noViolations(state, true);
  await context.close();
});

test('sendBeacon unavailable: keepalive fetch carries the beacons', async () => {
  const { page, state, context } = await H.open({ blocks: 'size', noBeacon: true });
  assert.equal(await page.evaluate(() => typeof navigator.sendBeacon), 'undefined');
  await sizeFlow(page, state);
  assert.ok(await H.until(() => H.beacons(state, 'cart_ok')[0]));
  await page.evaluate(() => window.TryonTraffic.flush());
  assert.ok(await H.until(() => H.calls(state, '/api/events/interactions')[0]));
  noViolations(state, true);
  await context.close();
});

test('under 18: no body inputs, no answers, no card points', async () => {
  const { page, state, context } = await H.open({ blocks: 'size' });
  await sizeFlow(page, state, { age: 'Under 18', add: false });
  await H.sleep(1500);
  for (const f of page.frames()) await f.evaluate(() => window.TryonCollect && window.TryonCollect.flush()).catch(() => {});
  await H.sleep(300);
  assert.equal(H.calls(state, '/api/events/body-inputs').length, 0);
  assert.equal(H.tracks(state, 'quiz_answer').length, 0);
  const card = H.calls(state, '/api/events/interactions').filter((c) => c.body.surface === 'size_finder');
  const afterAge = card.flatMap((c) => c.body.points).filter((p) => /age|shape|fit/.test(p.el || '') || p.k === 'close');
  assert.deepEqual(afterAge, [], 'no points after the age answer');
  noViolations(state, true);
  await context.close();
});

test('Try On viewer: session context, TRYON_SESSION tags the cart, drape lock intact', async () => {
  const uid = randomUUID();
  const { page, state, context } = await H.open({ blocks: 'tryon', handles: [PRODUCT.handle], signedIn: uid });
  await page.locator('[data-tryon-open]').waitFor({ timeout: 8000 });
  await page.click('[data-tryon-open]');
  const s = await H.until(() => H.calls(state, '/api/events/tryon-session')[0], 15000);
  assert.ok(s, 'viewer session');
  assert.equal(s.body.source, 'tryon');
  assert.equal(s.body.product_name, PRODUCT.title, 'real product name, not the demo one');
  assert.equal(s.body.shopify_product_id, String(PRODUCT.id));
  assert.ok(await H.until(() => state.cart.attributes._tryon_session_ids === state.sessions[0]), 'cart tagged on try-on start');
  const viewer = page.frames().find((f) => f.url().includes('/test-viewer.html'));
  assert.equal(await viewer.evaluate(() => window.TRYON_CONFIG.tryGarmentOnly), false, 'drape lock');
  const opened = await H.until(() => H.tracks(state, 'widget_opened')[0]);
  assert.ok(opened.body.visitor_id && opened.body.product_handle === PRODUCT.handle);
  noViolations(state, true);
  await context.close();
});

test('Try On, signed out: the onboarding card inside the viewer gets consent', async () => {
  const { page, state, context } = await H.open({ blocks: 'tryon', handles: [PRODUCT.handle] });
  await page.locator('[data-tryon-open]').waitFor({ timeout: 8000 });
  await page.click('[data-tryon-open]');
  const card = await H.until(() => page.frames().find((f) => f.url().includes('/size-finder.html') && f.parentFrame() && f.parentFrame().url().includes('test-viewer')), 15000);
  assert.ok(card, 'onboarding card');
  assert.match(card.url(), /shopify_product_id=7712345678901/);
  await H.doQuiz(page, { frame: card });
  const bi = await H.until(() => H.calls(state, '/api/events/body-inputs')[0]);
  assert.ok(bi, 'body inputs from the card in the viewer (consent forwarded)');
  const sess = H.calls(state, '/api/events/tryon-session').find((c) => c.body.source === 'tryon');
  assert.ok(sess && sess.body.visitor_id, 'card session with visitor id');
  assert.ok(await H.until(() => state.cart.attributes._tryon_session_ids), 'card result reached the cart through the viewer');
  noViolations(state, true);
  await context.close();
});

// ---------------------------------------------------------------- banner misconfiguration and rejects
test('EEA visitor with no recorded decision (banner app not synced): no collection, counts only', async () => {
  const { page, state, context } = await H.open({ blocks: 'size', consent: 'granted', query: { region: 'NLNH', decision: '' } });
  assert.ok(await H.until(() => page.evaluate(() => !!(window.Shopify.customerPrivacy && window.Shopify.customerPrivacy.analyticsProcessingAllowed()))), 'Shopify says allowed');
  await sizeFlow(page, state);
  await H.until(() => countKinds(state).includes('cart_ok'));
  await H.sleep(500);
  nothingNew(state, { sameCart: true });
  assert.ok(countKinds(state).includes('pdp_view'));
  assert.deepEqual(await analyticsStorage(page), {});
  assert.deepEqual(H.calls(state, '/api/events/tryon-session')[0].body.context, { consent_analytics: null }, 'undecided: unknown, not a refusal');
  const sid = H.calls(state, '/api/events/tryon-session').length && state.cart.attributes._tryon_session_id;
  assert.ok(sid, 'same cart: session id on the cart (EEA, undecided)');
  assert.equal(H.calls(state, '/cart/add.js')[0].body.items[0].properties._tryon_session_id, sid, 'same cart: session id on the line (EEA, undecided)');
  assert.equal(H.calls(state, '/cart/add.js')[0].body.items[0].properties._tryon_c, undefined, 'no consent marker (EEA, undecided)');
  noViolations(state, false);
  await context.close();
});
test('EEA visitor who said yes: collects', async () => {
  const { page, state, context } = await H.open({ blocks: 'size', consent: 'granted', query: { region: 'DEBE', decision: 'yes' } });
  assert.ok(await H.until(() => H.beacons(state, 'visit')[0], 3000));
  assert.ok(await H.shopStorage(page, 'tryon_vid'));
  noViolations(state, true);
  await context.close();
});
test('US visitor with no recorded decision: collects (rule is EEA/UK/CH only)', async () => {
  const { page, state, context } = await H.open({ blocks: 'size', consent: 'granted', query: { region: 'USCA', decision: '' } });
  assert.ok(await H.until(() => H.beacons(state, 'visit')[0], 3000));
  assert.ok(await H.shopStorage(page, 'tryon_vid'));
  noViolations(state, true);
  await context.close();
});
test('reject after consenting: ids and visit keys removed, queued points dropped, stops', async () => {
  const { page, state, context } = await H.open({ blocks: 'size', consent: 'granted', query: { utm_source: 'ig' } });
  await page.evaluate((s) => window.TryonTraffic.used(s), randomUUID());
  await H.until(() => state.cart.attributes._tryon_session_ids);
  const before = await analyticsStorage(page);
  for (const k of ['tryon_vid', 'tryon_sids', 'tryon_sent_visit', 'tryon_touch']) assert.ok(k in before, k + ' set while consented');
  await page.click('#size-M');   // queued in the batch, not yet sent
  await page.mouse.wheel(0, 2000);
  await H.sleep(400);
  const sentBefore = H.calls(state, '/api/events/interactions').length;
  await page.evaluate(() => window.__setConsent(false));
  const refusal = await H.until(() => H.calls(state, '/api/events/consent').find((c) => c.body.analytics === false));
  assert.ok(refusal, 'refusal logged with the id being forgotten');
  assert.deepEqual(await analyticsStorage(page), {}, 'all analytics keys removed');
  await page.evaluate(() => { window.TryonTraffic.flush(); window.dispatchEvent(new Event('pagehide')); });
  await page.click('#size-L');
  await page.evaluate((s) => window.TryonTraffic.used(s), randomUUID());
  await H.sleep(500);
  assert.equal(H.calls(state, '/api/events/interactions').length, sentBefore, 'queued points dropped, nothing after');
  assert.deepEqual(await analyticsStorage(page), {}, 'nothing written again');
  for (const k of C.CART_KEYS) assert.ok(!state.cart.attributes[k], k + ' cleared by the reject, not written again');
  await context.close();
});

// ---------------------------------------------------------------- line properties and preferences
test('Try On add (tryon-cart.js): session id on the line only with analytics consent', async () => {
  for (const [consent, withSid] of [['granted', true], ['denied', false]]) {
    const { page, state, context } = await H.open({ blocks: 'tryon', handles: [PRODUCT.handle], consent });
    await page.locator('[data-tryon-open]').waitFor({ timeout: 8000 });
    await H.sleep(200);
    const sid = randomUUID();
    await page.evaluate((s) => window.postMessage({ type: 'TRYON_ADD_TO_CART', payload: { size: 'm', session_id: s } }, '*'), sid);
    const add = await H.until(() => H.calls(state, '/cart/add.js')[0]);
    assert.ok(add, consent + ': added');
    const props = add.body.items[0].properties;
    assert.equal(props._tryon_size, 'm');
    assert.equal(props._tryon_session_id, withSid ? sid : undefined, consent + ': session id on the line');
    assert.equal(props._tryon_c, withSid ? '1' : undefined, consent + ': consent marker with the id, never without');
    assert.equal(String(add.body.items[0].id), V(1));
    await context.close();
  }
});

const PREF_STORE = ['tryon_size_profile', 'tryon_size_known'];
async function keysIn(frameOrPage, keys) {
  return frameOrPage.evaluate((ks) => {
    const out = { local: [], session: [] };
    for (const k of ks) { try { if (localStorage.getItem(k) !== null) out.local.push(k); } catch (e) {} try { if (sessionStorage.getItem(k) !== null) out.session.push(k); } catch (e) {} }
    return out;
  }, keys);
}
const CARD_PREFS = ['tryon_size_profile_v1', 'tryon_size_fit', 'tryon_size_profile_dirty'];

test('preferences refused: answers kept for this visit only, the card still works after a reload', async () => {
  const { page, state, context } = await H.open({ blocks: 'size', query: { prefs: 'no' } });
  const f = await sizeFlow(page, state, { add: false });
  await H.until(() => page.evaluate(() => { try { return sessionStorage.getItem('tryon_size_known'); } catch (e) { return null; } }));
  assert.deepEqual(await keysIn(page, PREF_STORE), { local: [], session: PREF_STORE }, 'store: session only');
  const card = await keysIn(f, CARD_PREFS);
  assert.deepEqual(card.local, [], 'card: no lasting copy');
  assert.ok(card.session.includes('tryon_size_profile_v1'));
  // same visit, next page: the size is there without the quiz
  await page.reload({ waitUntil: 'load' });
  await H.until(() => H.sizeFrame(page), 5000);   // preloaded quietly: the shopper is known this visit
  const label = await H.until(() => page.locator('[data-tryon-size-label]').first().textContent().then((t) => /Your size/.test(t) && t), 15000);
  assert.ok(label, 'size shown by the picker after reload');
  await page.click('[data-tryon-size-open]');
  const f2 = await H.until(() => H.sizeFrame(page));
  await f2.locator('#add').waitFor({ state: 'visible', timeout: 10000 });
  assert.equal(await f2.locator('#quiz').isHidden(), true, 'result, not the quiz');
  assert.deepEqual((await keysIn(page, PREF_STORE)).local, []);
  await context.close();
});

test('preferences allowed: answers last; then refused: lasting copies removed', async () => {
  const { page, state, context } = await H.open({ blocks: 'size', query: { prefs: 'yes' } });
  const f = await sizeFlow(page, state, { add: false });
  await H.until(() => page.evaluate(() => localStorage.getItem('tryon_size_known')));
  assert.deepEqual((await keysIn(page, PREF_STORE)).local, PREF_STORE, 'store: lasting');
  assert.ok((await keysIn(f, CARD_PREFS)).local.includes('tryon_size_profile_v1'), 'card: lasting');
  await page.evaluate(() => window.__setPrefs(false));
  await H.until(async () => (await keysIn(f, CARD_PREFS)).local.length === 0, 4000);
  assert.deepEqual(await keysIn(page, PREF_STORE), { local: [], session: PREF_STORE }, 'store: moved to this visit only');
  const card = await keysIn(f, CARD_PREFS);
  assert.deepEqual(card.local, [], 'card: lasting copies removed');
  assert.ok(card.session.includes('tryon_size_profile_v1'), 'card: still works this visit');
  assert.ok(await H.shopStorage(page, 'tryon_vid'), 'analytics unaffected by a preferences answer');
  await context.close();
});

test('preferences undecided in the EEA: this visit only', async () => {
  const { page, state, context } = await H.open({ blocks: 'size', query: { prefs: 'blank', region: 'FRIDF' } });
  const f = await sizeFlow(page, state, { add: false });
  await H.until(() => page.evaluate(() => sessionStorage.getItem('tryon_size_known')));
  assert.deepEqual((await keysIn(page, PREF_STORE)).local, []);
  assert.deepEqual((await keysIn(f, CARD_PREFS)).local, []);
  await context.close();
});

// ---------------------------------------------------------------- second review (8, 10, 11)
test('review 8: refusing clears the TryOn cart attributes (now and on a later page)', async () => {
  const { page, state, context } = await H.open({ blocks: 'size', cart: { attributes: { gift_note: 'hi' } } });
  await sizeFlow(page, state);
  await H.until(() => state.cart.attributes._tryon_session_ids);
  await page.evaluate(() => window.__setConsent(false));
  await H.until(() => !state.cart.attributes._tryon_session_ids, 4000);
  for (const k of C.CART_KEYS) assert.ok(!state.cart.attributes[k], k + ' cleared');
  assert.equal(state.cart.attributes.gift_note, 'hi', 'other attributes kept');
  await context.close();
  // A later page whose answer is a refusal, with a cart still carrying them.
  const old = { _tryon_visitor_id: 'v_0123456789abcdef', _tryon_session_id: randomUUID(), gift_note: 'x' };
  const r = await H.open({ blocks: 'size', consent: 'denied', cart: { attributes: { ...old, _tryon_session_ids: old._tryon_session_id } } });
  await H.until(() => !r.state.cart.attributes._tryon_visitor_id, 4000);
  for (const k of C.CART_KEYS) assert.ok(!r.state.cart.attributes[k], 'later page: ' + k + ' cleared');
  assert.equal(r.state.cart.attributes.gift_note, 'x');
  // Nothing to clear: no write at all.
  const n = H.calls(r.state, '/cart/update.js').length;
  await r.page.reload({ waitUntil: 'load' });
  await H.sleep(800);
  assert.equal(H.calls(r.state, '/cart/update.js').length, n, 'no write when the cart is clean');
  await r.context.close();
});

test('review 10: under 18 and unconsented payloads carry no visitor id or context', async () => {
  const { page, state, context } = await H.open({ blocks: 'size' });
  await sizeFlow(page, state, { age: 'Under 18', add: false });
  const f = H.sizeFrame(page);
  const sess = await f.evaluate(() => window.TryonCollect.session('size_finder'));
  assert.equal(sess.visitor_id, undefined, 'session(): no visitor id once suppressed');
  assert.deepEqual(sess.context, { consent_analytics: null }, 'session(): no context once suppressed (unknown, not a refusal)');
  const ev = await f.evaluate(() => window.TryonCollect.event({ event_type: 'x' }));
  assert.equal(ev.visitor_id, undefined, 'event(): no visitor id once suppressed');
  const after = H.tracks(state).filter((c) => ['size_finder_quiz_completed', 'size_recommended', 'size_finder_completed'].includes(c.body.event_type));
  assert.ok(after.length >= 2);
  for (const c of after) assert.equal(c.body.visitor_id, undefined, c.body.event_type + ' after the age answer has no visitor id');
  await context.close();
});

test('review 11: ids and answers never reach a frame from another origin', async () => {
  const { page, state, context } = await H.open({ blocks: 'size' });
  await sizeFlow(page, state, { add: false });
  // The card's frame is navigated to another origin (an injected script, a hijacked iframe).
  await page.evaluate(() => { document.querySelector('iframe[src*="size-finder"]').src = 'https://evil.test/spy.html'; });
  const spy = await H.until(() => page.frames().find((fr) => fr.url().startsWith('https://evil.test/spy.html')));
  await spy.waitForFunction(() => Array.isArray(window.__got));
  await page.evaluate(() => { window.__setConsent(true); document.querySelector('#opt-L').dispatchEvent(new Event('change', { bubbles: true })); });
  await H.sleep(800);
  const got = await spy.evaluate(() => window.__got);
  assert.deepEqual(got.filter((m) => m && /TRYON_/.test(m.type)), [], 'nothing of ours delivered to evil.test');
  await context.close();
});

test('review 11: a card whose embedder cannot be identified sends no ids up', async () => {
  // Chromium always knows the embedder (location.ancestorOrigins cannot be overridden), so the
  // browser without it (Firefox, referrer stripped, an old store block) is played by stubbing
  // the card's parentOrigin(). First: with the embedder known, everything goes to its origin.
  const { page, state, context } = await H.open({ blocks: 'size' });
  const src = 'https://tryon.global/size-finder.html?shop=' + SHOP + '&product_id=' + PRODUCT.handle + '&shopify_product_id=' + PRODUCT.id + '&v=2';
  await page.goto('https://evil.test/host.html?src=' + encodeURIComponent(src));
  const card = await H.until(() => page.frames().find((fr) => fr.url().includes('/size-finder.html')));
  await page.evaluate(() => { const w = document.getElementById('f').contentWindow; w.postMessage({ type: 'TRYON_SIZE_PRODUCT', payload: { sizes: [{ label: 'S' }, { label: 'M' }, { label: 'L' }], hasTryon: false } }, '*'); w.postMessage({ type: 'TRYON_SIZE_OPEN' }, '*'); });
  assert.equal(await card.evaluate(() => window.TryonCollect.parentOrigin()), 'https://evil.test', 'embedder identified');
  await card.evaluate(() => { window.TryonCollect.parentOrigin = () => null; });
  await H.doQuiz(page, { frame: card });
  await card.locator('#add').waitFor({ state: 'visible', timeout: 8000 });
  await card.locator('#add').click();
  await H.sleep(600);
  const got = await page.evaluate(() => window.__got.filter((m) => m && /TRYON_/.test(m.type)));
  const add = got.find((m) => m.type === 'TRYON_SIZE_ADD_TO_CART');
  assert.ok(add, 'the add still reaches the embedder');
  assert.equal(add.payload.session_id, undefined, 'no session id to an unknown embedder');
  for (const m of got) assert.ok(!(m.payload && m.payload.session_id) && m.type !== 'TRYON_SIZE_PROFILE', 'no ids or answers: ' + m.type);
  await context.close();
});

test('signed-in shopper: every payload with user_id carries X-Widget-Token', async () => {
  const uid = randomUUID();
  const { page, state, context } = await H.open({ blocks: 'size', signedIn: uid });
  await page.click('[data-tryon-size-open]');
  const opened = await H.until(() => H.tracks(state, 'size_finder_opened')[0]);
  assert.equal(opened.body.user_id, uid);
  assert.equal(opened.widgetToken, 'wt_test_token');
  const s = H.calls(state, '/api/events/tryon-session')[0];
  assert.equal(s.body.user_id, uid);
  assert.equal(s.widgetToken, 'wt_test_token');
  noViolations(state, true);
  await context.close();
});

// ---------------------------------------------------------------- round 3 (N1): consent is three-state
// A store block that never sends TRYON_CONSENT (la-fam-11 and older): evil.test/host.html frames
// the card and can play the store page's messages itself.
async function framedCard(opts = {}) {
  const o = await H.open({ blocks: 'size' });
  const src = 'https://tryon.global/size-finder.html?shop=' + SHOP + '&product_id=' + PRODUCT.handle + '&shopify_product_id=' + PRODUCT.id + '&v=2';
  await o.page.goto('https://evil.test/host.html?src=' + encodeURIComponent(src));
  const card = await H.until(() => o.page.frames().find((fr) => fr.url().includes('/size-finder.html')));
  await card.waitForFunction(() => !!window.TryonCollect);
  await o.page.evaluate(() => { const w = document.getElementById('f').contentWindow; w.postMessage({ type: 'TRYON_SIZE_PRODUCT', payload: { sizes: [{ label: 'S' }, { label: 'M' }, { label: 'L' }], hasTryon: false } }, '*'); w.postMessage({ type: 'TRYON_SIZE_OPEN' }, '*'); });
  await H.until(() => H.calls(o.state, '/api/events/tryon-session')[0], 6000);
  return { ...o, card };
}
const sendConsent = (page, msg) => page.evaluate((m) => document.getElementById('f').contentWindow.postMessage(m, '*'), msg);

test('N1: no consent message ever (old store block): consent_analytics null, no upgrade call', async () => {
  const { page, state, context, card } = await framedCard();
  await H.doQuiz(page, { frame: card });
  await H.sleep(800);
  const sessions = H.calls(state, '/api/events/tryon-session');
  assert.ok(sessions.length >= 1);
  for (const c of sessions) assert.deepEqual(c.body.context, { consent_analytics: null }, 'unknown, not a refusal');
  assert.equal(H.calls(state, '/api/events/session-consent').length, 0);
  assert.equal(H.calls(state, '/api/events/body-inputs').length, 0);
  await context.close();
});

test('N1: consent arrives after the session: session-consent true once, with the visitor id', async () => {
  const { page, state, context } = await framedCard();
  const msg = { type: 'TRYON_CONSENT', analytics: true, preferences: false, context: { visitor_id: 'v_late0000000000ab', is_returning: false } };
  await sendConsent(page, msg);
  await sendConsent(page, msg);   // the store says it again: still one call
  const up = await H.until(() => H.calls(state, '/api/events/session-consent')[0]);
  assert.ok(up, 'upgrade sent');
  assert.deepEqual(up.body, { session_id: state.sessions[0], shop_domain: SHOP, analytics: true, visitor_id: 'v_late0000000000ab' });
  await H.sleep(500);
  assert.equal(H.calls(state, '/api/events/session-consent').length, 1, 'once per session per state');
  assert.deepEqual(C.all(state, { consented: () => true }).filter((v) => /session-consent/.test(v)), []);
  await context.close();
});

test('N1: explicit refusal after the session: session-consent false', async () => {
  const { page, state, context } = await framedCard();
  await sendConsent(page, { type: 'TRYON_CONSENT', analytics: false, preferences: false });
  const up = await H.until(() => H.calls(state, '/api/events/session-consent')[0]);
  assert.deepEqual(up.body, { session_id: state.sessions[0], shop_domain: SHOP, analytics: false });
  await context.close();
});

test('N1: store page that cannot tell (API error) sends unknown, not a refusal', async () => {
  const { page, state, context } = await H.open({ blocks: 'size', consent: 'error' });
  await page.click('[data-tryon-size-open]');
  const s = await H.until(() => H.calls(state, '/api/events/tryon-session')[0], 8000);
  assert.deepEqual(s.body.context, { consent_analytics: null });
  await context.close();
});

test('N1: under 18: no upgrade call', async () => {
  const { page, state, context, card } = await framedCard();
  await H.doQuiz(page, { frame: card, age: 'Under 18' });
  await sendConsent(page, { type: 'TRYON_CONSENT', analytics: true, context: { visitor_id: 'v_late0000000000ab' } });
  await H.sleep(800);
  assert.equal(H.calls(state, '/api/events/session-consent').length, 0);
  await context.close();
});

// ---------------------------------------------------------------- adversarial
test('adversarial: a rogue frame spoofs our messages, junk ids in the cart', async () => {
  const junk = 'evil,<script>,' + randomUUID().toUpperCase() + ',12345';
  const { page, state, context } = await H.open({ blocks: 'both', handles: [], cart: { attributes: { _tryon_session_ids: junk } } });
  await page.click('[data-tryon-size-open]');
  const card = await H.until(() => H.sizeFrame(page));
  await card.locator('.ask .pick').first().waitFor();
  // Another app's frame on the store page posts our message types.
  await page.evaluate(() => {
    const f = document.createElement('iframe');
    f.srcdoc = `<script>
      parent.postMessage({ type: 'TRYON_SESSION', payload: { session_id: '00000000-0000-4000-8000-000000000001' } }, '*');
      parent.postMessage({ type: 'TRYON_SIZE_RESULT', payload: { size: 'm', session_id: '00000000-0000-4000-8000-000000000002' } }, '*');
      parent.postMessage({ type: 'TRYON_SIZE_ADD_TO_CART', payload: { size: 'm', session_id: '00000000-0000-4000-8000-000000000003' } }, '*');
      parent.document.querySelector('iframe[src*="size-finder"]').contentWindow.postMessage({ type: 'TRYON_CONSENT', analytics: true, context: { visitor_id: 'v_spoofed_visitor' } }, '*');
    <\/script>`;
    document.body.appendChild(f);
  });
  await H.sleep(800);
  assert.equal(H.calls(state, '/cart/update.js').length, 0, 'spoofed messages tag nothing');
  assert.equal(H.calls(state, '/cart/add.js').length, 0, 'spoofed add ignored');
  // Bad ids through the public API are refused; a comma cannot smuggle a second id in.
  await page.evaluate(() => Promise.all(['x', 'a,b', '00000000-0000-4000-8000-00000000000g,00000000-0000-4000-8000-000000000004'].map((s) => window.TryonTraffic.used(s))));
  const ids = (state.cart.attributes._tryon_session_ids || '');
  assert.ok(!/00000000000[1-4]/.test(ids), 'no spoofed or smuggled ids in the list: ' + ids);
  // The real flow afterwards: junk is dropped from the list, the valid upper-case id stays.
  await H.doQuiz(page, { frame: card });
  await H.until(() => state.cart.attributes._tryon_session_id === state.sessions[0]);
  const list = state.cart.attributes._tryon_session_ids.split(',');
  assert.equal(list[list.length - 1], state.sessions[0]);
  assert.ok(list.every((s) => /^[0-9a-f-]{36}$/i.test(s)), 'only uuids: ' + list);
  const s = H.calls(state, '/api/events/tryon-session')[0].body;
  assert.notEqual(s.visitor_id, 'v_spoofed_visitor', 'consent/context only from the real parent');
  noViolations(state, true);
  await context.close();
});

test('adversarial: the store cart API fails, then recovers', async () => {
  const { page, state, context } = await H.open({ blocks: 'size', cart: { attributes: { _tryon_session_ids: [randomUUID(), randomUUID()].join(',') } } });
  const before = state.cart.attributes._tryon_session_ids;
  state.cartJsStatus = 500;
  const a = randomUUID();
  await page.evaluate((s) => window.TryonTraffic.used(s), a);
  const u1 = H.calls(state, '/cart/update.js')[0];
  assert.ok(u1, 'still writes the latest session');
  assert.equal(u1.body.attributes._tryon_session_ids, undefined, 'cannot merge: list left alone, not clobbered');
  assert.equal(state.cart.attributes._tryon_session_ids, before);
  assert.equal(state.cart.attributes._tryon_session_id, a);
  // recovers: the same session is written into the list on the next call
  state.cartJsStatus = 0;
  state.updateStatus = 500;
  await page.evaluate((s) => window.TryonTraffic.used(s), a);
  state.updateStatus = 0;
  await page.evaluate((s) => window.TryonTraffic.used(s), a);
  assert.deepEqual(state.cart.attributes._tryon_session_ids.split(','), [...before.split(','), a]);
  assert.equal(await H.shopStorage(page, 'tryon_sids'), a, 'local list kept regardless of the cart');
  assert.deepEqual(state.errors, []);
  await context.close();
});

test('adversarial: slow cart, a burst of results, adds and consent flips', async () => {
  const { page, state, context } = await H.open({ blocks: 'size', cartDelay: 400 });
  await H.until(() => H.beacons(state, 'visit')[0]);   // consent settled
  const ids = Array.from({ length: 4 }, () => randomUUID());
  await page.evaluate((list) => {
    const T = window.TryonTraffic;
    T.used(list[0]); T.cart(true, list[0], '41000000000002', 'm');
    T.used(list[1]); T.used(list[0]); T.used(list[2]);
    T.cart(false, 'nope', 'abc', 'x'.repeat(100));
  }, ids);
  const want = [ids[1], ids[0], ids[2]].join(',');
  assert.ok(await H.until(() => state.cart.attributes._tryon_session_ids === want, 8000), 'newest last, re-used session moved to the end: ' + state.cart.attributes._tryon_session_ids);
  // A reject while a write is in flight: the write is dropped.
  const inflight = page.evaluate((s) => window.TryonTraffic.used(s), ids[3]);
  await H.sleep(100);
  await page.evaluate(() => window.__setConsent(false));
  await inflight;
  await H.sleep(600);
  assert.ok(!(state.cart.attributes._tryon_session_ids || '').includes(ids[3]), 'the in-flight write was dropped');
  for (const k of C.CART_KEYS) assert.ok(!state.cart.attributes[k], k + ' cleared by the reject (review 8)');
  assert.ok(!(state.cart.attributes._tryon_session_ids || '').includes(ids[3]), 'nothing after consent was withdrawn');
  const fail = H.beacons(state, 'cart_fail')[0];
  assert.equal(fail.body.sid, undefined, 'bad sid dropped');
  assert.equal(fail.body.variant_id, undefined, 'bad variant dropped');
  assert.equal(fail.body.size.length, 32, 'size capped');
  noViolations(state, true);
  await context.close();
});

// ---------------------------------------------------------------- run
const filter = process.argv[2];
await H.launch();
let failed = 0;
const examples = {};
for (const t of tests) {
  if (filter && !t.name.includes(filter)) continue;
  const t0 = Date.now();
  try {
    const r = await t.fn();
    if (r && r.examples) Object.assign(examples, { state: r.examples });
    console.log(`PASS  ${t.name}  (${((Date.now() - t0) / 1000).toFixed(1)} s)`);
  } catch (e) {
    failed++;
    console.log(`FAIL  ${t.name}\n      ${String(e.message).split('\n').join('\n      ')}`);
  }
}
if (process.env.DUMP_EXAMPLES && examples.state) {
  const pick = (p) => H.calls(examples.state, p).map((c) => c.body);
  const out = { 'tryon-session': pick('/api/events/tryon-session')[0], track_quiz_answer: H.tracks(examples.state, 'quiz_answer')[0].body,
    'body-inputs': pick('/api/events/body-inputs')[0], interactions: pick('/api/events/interactions')[0], consent: pick('/api/events/consent')[0],
    'store-beacon cart_ok': H.beacons(examples.state, 'cart_ok')[0].body, 'cart/update.js': pick('/cart/update.js').pop() };
  (await import('node:fs')).writeFileSync(process.env.DUMP_EXAMPLES, JSON.stringify(out, null, 2));
}
await H.close();
console.log(failed ? `\n${failed} failed` : '\nall passed');
process.exit(failed ? 1 : 0);
