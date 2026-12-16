// Unit test for the checkout pixel (shopify_app/extensions/tryon-pixel/src/handler.js) with a
// stubbed Shopify analytics / browser API.   node pixel.test.mjs
import assert from 'node:assert/strict';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const { tryonPixel, ENDPOINT, LINK_ENDPOINT } = await import(pathToFileURL(path.resolve(here, '../../../shopify_app/extensions/tryon-pixel/src/handler.js')));
const S1 = '11111111-2222-4333-8444-555555555555', S2 = 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee';

async function run({ store = {}, event, init = { data: { shop: { myshopifyDomain: 'Test-Store.myshopify.com' } } }, settings = {}, failFetch = false, throwStorage = false, on = 'checkout_completed' }) {
  const subs = {}, sent = [];
  globalThis.fetch = async (url, opts) => { sent.push({ url, opts }); if (failFetch) throw new Error('offline'); return { ok: true }; };
  tryonPixel({
    analytics: { subscribe: (name, fn) => { subs[name] = fn; } },
    browser: { localStorage: {
      getItem: async (k) => { if (throwStorage) throw new Error('denied'); return store[k] ?? null; },
      setItem: async (k, v) => { if (throwStorage) throw new Error('denied'); store[k] = String(v); },
    } },
    init, settings,
  });
  assert.deepEqual(Object.keys(subs).sort(), ['checkout_completed', 'page_viewed']);
  await subs[on](event);
  return sent;
}
const ev = (order = { id: 'gid://shopify/OrderIdentity/5551234' }) => ({ name: 'checkout_completed', data: { checkout: { token: 'ck_abc', order } } });
let n = 0;
const t = async (name, fn) => { await fn(); n++; console.log('PASS  pixel: ' + name); };

await t('widget shopper: one text/plain POST with vid, sids, token, numeric order id', async () => {
  const sent = await run({ store: { tryon_vid: 'v_0123456789abcdef', tryon_sids: `${S1},bogus,${S2}` }, event: ev() });
  assert.equal(sent.length, 1);
  assert.equal(sent[0].url, ENDPOINT);
  assert.equal(sent[0].opts.method, 'POST');
  assert.equal(sent[0].opts.keepalive, true);
  assert.match(sent[0].opts.headers['Content-Type'], /^text\/plain/);
  assert.deepEqual(JSON.parse(sent[0].opts.body), { shop: 'test-store.myshopify.com', vid: 'v_0123456789abcdef', sids: [S1, S2], checkout_token: 'ck_abc', order_id: '5551234' });
});
await t('not a widget shopper: nothing sent', async () => { assert.equal((await run({ event: ev() })).length, 0); });
await t('sessions only (storage had no vid)', async () => {
  const b = JSON.parse((await run({ store: { tryon_sids: S1 }, event: ev() }))[0].opts.body);
  assert.equal(b.vid, undefined); assert.deepEqual(b.sids, [S1]);
});
await t('order not yet created: token only', async () => {
  const b = JSON.parse((await run({ store: { tryon_vid: 'v_0123456789abcdef' }, event: ev(null) }))[0].opts.body);
  assert.equal(b.order_id, undefined); assert.equal(b.checkout_token, 'ck_abc');
});
await t('shop from settings when init has none', async () => {
  const b = JSON.parse((await run({ store: { tryon_vid: 'v_0123456789abcdef' }, event: ev(), init: {}, settings: { shop: 'x.myshopify.com' } }))[0].opts.body);
  assert.equal(b.shop, 'x.myshopify.com');
});
await t('no shop at all: nothing sent', async () => { assert.equal((await run({ store: { tryon_vid: 'v_0123456789abcdef' }, event: ev(), init: {} })).length, 0); });
await t('storage throws, fetch fails, junk event: never throws', async () => {
  await run({ event: ev(), throwStorage: true });
  await run({ store: { tryon_vid: 'v_0123456789abcdef' }, event: ev(), failFetch: true });
  await run({ store: { tryon_vid: 'v_0123456789abcdef' }, event: null });
  await run({ store: { tryon_vid: '<script>', tryon_sids: 'x'.repeat(5000) }, event: ev() }).then((s) => assert.equal(s.length, 0));
});
await t('more than 10 sids: the newest 10', async () => {
  const ids = Array.from({ length: 12 }, (_, i) => `00000000-0000-4000-8000-${String(i).padStart(12, '0')}`);
  const b = JSON.parse((await run({ store: { tryon_sids: ids.join(',') }, event: ev() }))[0].opts.body);
  assert.deepEqual(b.sids, ids.slice(2));
});
await t('review 12: checkout on another domain, localStorage empty: cart attributes are used', async () => {
  const e = ev();
  e.data.checkout.attributes = [{ key: 'gift_note', value: 'x' }, { key: '_tryon_visitor_id', value: 'v_fromcart000000' }, { key: '_tryon_session_ids', value: `${S1},${S2}` }, { key: '_tryon_session_id', value: S2 }];
  const b = JSON.parse((await run({ store: {}, event: e }))[0].opts.body);
  assert.equal(b.vid, 'v_fromcart000000');
  assert.deepEqual(b.sids, [S1, S2]);
});
await t('review 12: both present: local vid wins, session lists merged without duplicates', async () => {
  const e = ev();
  e.data.checkout.attributes = [{ key: '_tryon_visitor_id', value: 'v_fromcart000000' }, { key: '_tryon_session_ids', value: S1 }];
  const b = JSON.parse((await run({ store: { tryon_vid: 'v_0123456789abcdef', tryon_sids: `${S1},${S2}` }, event: e }))[0].opts.body);
  assert.equal(b.vid, 'v_0123456789abcdef');
  assert.deepEqual(b.sids, [S1, S2]);
});
const CID = 'c1f2e3d4-aaaa-4bbb-8ccc-0123456789ab';
await t('checkout with only Shopify\'s client id: sent with cid, no vid', async () => {
  const sent = await run({ event: { ...ev(), clientId: CID } });
  assert.equal(sent.length, 1);
  const b = JSON.parse(sent[0].opts.body);
  assert.equal(b.cid, CID); assert.equal(b.vid, undefined); assert.deepEqual(b.sids, []);
});
await t('checkout of a widget shopper carries cid next to vid', async () => {
  const b = JSON.parse((await run({ store: { tryon_vid: 'v_0123456789abcdef' }, event: { ...ev(), clientId: CID } }))[0].opts.body);
  assert.equal(b.vid, 'v_0123456789abcdef'); assert.equal(b.cid, CID);
});
await t('junk client id is not sent', async () => {
  assert.equal((await run({ event: { ...ev(), clientId: '<x>' } })).length, 0);
});
await t('page_viewed: widget visitor pairs vid with cid once a day', async () => {
  const store = { tryon_vid: 'v_0123456789abcdef' };
  const pv = { name: 'page_viewed', clientId: CID };
  const sent = await run({ store, event: pv, on: 'page_viewed' });
  assert.equal(sent.length, 1);
  assert.equal(sent[0].url, LINK_ENDPOINT);
  assert.deepEqual(JSON.parse(sent[0].opts.body), { shop: 'test-store.myshopify.com', vid: 'v_0123456789abcdef', cid: CID });
  assert.equal((await run({ store, event: pv, on: 'page_viewed' })).length, 0);   // same day: not again
});
await t('page_viewed: no tryon_vid, or no client id: nothing sent', async () => {
  assert.equal((await run({ event: { clientId: CID }, on: 'page_viewed' })).length, 0);
  assert.equal((await run({ store: { tryon_vid: 'v_0123456789abcdef' }, event: {}, on: 'page_viewed' })).length, 0);
  await run({ event: null, on: 'page_viewed', throwStorage: true });
});

console.log(`\n${n} pixel tests passed`);
