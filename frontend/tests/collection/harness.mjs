// Test harness for consent-gated collection: a fake Shopify product page with the real blocks
// (render-blocks.mjs), the real widget pages from frontend/public served as https://tryon.global,
// Shopify's cart endpoints mocked, and every TryOn API call recorded and answered locally.
// Nothing leaves the machine: any other request is aborted and recorded in `blocked`.
import { readFileSync, existsSync } from 'node:fs';
import { randomUUID } from 'node:crypto';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { renderBlock, PRODUCT, ASSET_BASE } from './render-blocks.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const PUBLIC = path.resolve(here, '../../public');
const ASSETS = path.resolve(here, '../../../shopify_app/extensions/tryon-widget/assets');
const THREE = process.env.THREE_DIR || path.resolve(here, '../../node_modules/three');
const PW = process.env.PLAYWRIGHT_CORE || '/Volumes/SanDisk/fravash/node_modules/playwright-core/index.mjs';
const CHROME = process.env.CHROME_BIN || path.join(process.env.HOME, 'Library/Caches/ms-playwright/chromium_headless_shell-1248/chrome-headless-shell-mac-x64/chrome-headless-shell');
const { chromium } = await import(PW);

export { PRODUCT };
export const SHOP = 'test-store.myshopify.com';
export const PDP = 'https://shop.test' + PRODUCT.url;

const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript', '.json': 'application/json', '.css': 'text/css' };
const page = (blocks) => readFileSync(path.join(here, 'storefront.html'), 'utf8').replace('{{BLOCKS}}', () => blocks);

let browser = null;
export async function launch() { browser = await chromium.launch({ executablePath: CHROME, headless: true, args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'] }); return browser; }
export async function close() { if (browser) await browser.close(); }

/**
 * opts: blocks 'size' | 'tryon' | 'both'; consent (storefront ?consent=); cart {attributes, items};
 * reject: Set of variant ids the store refuses; signedIn: viewer user; mobile; noBeacon;
 * blockShopStorage; handles: 3D product handles; query: extra page query.
 */
export async function open(opts = {}) {
  const state = {
    calls: [], blocked: [], errors: [],
    cart: { token: 'c1', attributes: { ...(opts.cart && opts.cart.attributes) }, items: [...((opts.cart && opts.cart.items) || [])], item_count: 0 },
    sessions: [],
  };
  // Shopify adds a block schema's "javascript" asset (tryon-button: tryon-cart.js) to the page itself.
  const cartJs = `<script src="${ASSET_BASE}tryon-cart.js" defer></script>`;
  const blocks = opts.blocks === 'tryon' ? renderBlock('tryon-button.liquid') + cartJs
    : opts.blocks === 'both' ? renderBlock('find-my-size.liquid') + renderBlock('tryon-button.liquid') + cartJs
    : renderBlock('find-my-size.liquid');
  const ctxOpts = opts.mobile
    ? { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 3,
        userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1' }
    : { viewport: { width: 1280, height: 800 } };
  const context = await browser.newContext({ ...ctxOpts, locale: 'nl-NL', timezoneId: 'Europe/Amsterdam' });
  await context.addInitScript(({ noBeacon, blockShopStorage, signedIn }) => {
    if (noBeacon) { try { Object.defineProperty(Navigator.prototype, 'sendBeacon', { value: undefined, configurable: true }); } catch (e) {} }
    if (blockShopStorage && location.host === 'shop.test') {
      const deny = { get() { throw new DOMException('The operation is insecure.', 'SecurityError'); } };
      Object.defineProperty(window, 'localStorage', deny);
      Object.defineProperty(window, 'sessionStorage', deny);
    }
    if (signedIn && location.host === 'tryon.global') {
      try { localStorage.setItem('tryon_user_id', signedIn); localStorage.setItem('tryon_user_name', 'Tess'); localStorage.setItem('tryon_widget_token', 'wt_test_token'); } catch (e) {}
    }
  }, { noBeacon: !!opts.noBeacon, blockShopStorage: !!opts.blockShopStorage, signedIn: opts.signedIn || null });

  const fulfillFile = (route, file) => {
    if (!existsSync(file)) return route.fulfill({ status: 404, body: 'not found' });
    return route.fulfill({ status: 200, contentType: TYPES[path.extname(file)] || 'application/octet-stream', body: readFileSync(file) });
  };
  const json = (route, status, body) => route.fulfill({ status, contentType: 'application/json', headers: { 'Access-Control-Allow-Origin': '*' }, body: JSON.stringify(body) });

  await context.route('**/*', async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const p = url.pathname;
    try {
      // ---- the store
      if (url.host === 'shop.test') {
        if (p === PRODUCT.url) return route.fulfill({ status: 200, contentType: 'text/html', body: page(blocks) });
        if (p.startsWith('/cdn/shop/files/')) return route.fulfill({ status: 404, body: '' });
        if (req.url().startsWith(ASSET_BASE)) return fulfillFile(route, path.join(ASSETS, path.basename(p)));
        if (p === '/cart.js') {
          state.calls.push({ at: Date.now(), host: 'shop', path: p, method: req.method() });
          if (opts.cartDelay) await new Promise((r) => setTimeout(r, opts.cartDelay));
          if (state.cartJsStatus) return json(route, state.cartJsStatus, { status: state.cartJsStatus });
          return json(route, 200, state.cart);
        }
        if (p === '/cart/update.js') {
          const body = JSON.parse(req.postData() || '{}');
          state.calls.push({ at: Date.now(), host: 'shop', path: p, method: req.method(), body });
          if (state.updateStatus) return json(route, state.updateStatus, { status: state.updateStatus });
          // Shopify merges posted attributes into the cart's own; '' or null removes one.
          for (const [k, v] of Object.entries(body.attributes || {})) { if (v === '' || v == null) delete state.cart.attributes[k]; else state.cart.attributes[k] = String(v); }
          return json(route, 200, state.cart);
        }
        if (p === '/cart/add.js') {
          const body = JSON.parse(req.postData() || '{}');
          state.calls.push({ at: Date.now(), host: 'shop', path: p, method: req.method(), body });
          const item = body.items && body.items[0];
          if (!item || (opts.reject && opts.reject.has(Number(item.id)))) return json(route, 422, { status: 422, message: 'Cart Error', description: 'Sold out' });
          state.cart.items.push(item); state.cart.item_count += 1;
          return json(route, 200, { items: [item] });
        }
        state.blocked.push(req.url());
        return route.fulfill({ status: 404, body: '' });
      }
      // ---- TryOn
      if (url.host === 'tryon.global') {
        if (p.startsWith('/api/') || p === '/widget-config' || p === '/auth/me') {
          const raw = req.postData();
          let body = null;
          try { body = raw ? JSON.parse(raw) : null; } catch (e) { body = { __unparsed: raw }; }
          const call = { at: Date.now(), host: 'tryon', path: p, method: req.method(), query: Object.fromEntries(url.searchParams), ct: req.headers()['content-type'] || '', widgetToken: req.headers()['x-widget-token'] || '', size: raw ? Buffer.byteLength(raw) : 0, body, frame: req.frame() ? req.frame().url() : '' };
          state.calls.push(call);
          if (p === '/widget-config') return json(route, 200, { geo: { country: 'NL', city: 'Amsterdam' } });
          if (p === '/auth/me') return json(route, 401, {});
          if (p === '/api/events/tryon-session') { const id = randomUUID(); state.sessions.push(id); return json(route, 200, { session_id: id, session_token: 't' }); }
          if (p === '/api/events/track') return json(route, 200, { success: true, event_id: randomUUID(), message: 'ok' });
          if (p.startsWith('/api/events/')) return route.fulfill({ status: 204, headers: { 'Access-Control-Allow-Origin': '*' }, body: '' });
          if (p === '/api/products/tryon-handles') return json(route, 200, { handles: opts.handles || [] });
          if (p.endsWith('/tryon-config')) {
            if (!(opts.handles || []).includes(PRODUCT.handle)) return json(route, 404, { detail: 'no garment' });
            return json(route, 200, { model_urls: { s: '/fake/s.glb', m: '/fake/m.glb', l: '/fake/l.glb', xl: '/fake/xl.glb' }, size_chart: {}, model_type: 'combined', category: 'tops', fit_type: 'regular', draping_available: false });
          }
          if (p.startsWith('/api/avatar/')) return json(route, 200, { avatar_url: 'https://tryon.global/fake/avatar.glb', status: 'completed', gender: 'female', measurements: { height: 170, chest: 92, waist: 74, hips: 98 } });
          if (p === '/api/size-charts/resolve') return json(route, 200, { size_chart: {} });
          return json(route, 404, { detail: 'not mocked' });
        }
        if (p.startsWith('/fake/')) return route.fulfill({ status: 404, body: '' });
        return fulfillFile(route, path.join(PUBLIC, p));
      }
      // A hostile origin for the postMessage tests: spy.html records what it receives, host.html
      // frames ?src= with no referrer (an embedder we cannot identify).
      if (url.host === 'evil.test') {
        const spy = '<script>window.__got=[];addEventListener("message",function(e){window.__got.push(e.data)});</script>';
        if (p === '/spy.html') return route.fulfill({ status: 200, contentType: 'text/html', body: '<!doctype html>' + spy });
        if (p === '/host.html') return route.fulfill({ status: 200, contentType: 'text/html', body: '<!doctype html><meta name="referrer" content="no-referrer">' + spy + '<iframe id="f" referrerpolicy="no-referrer" style="width:400px;height:700px" src="' + url.searchParams.get('src').replace(/"/g, '') + '"></iframe>' });
      }
      // Page fonts and product images: answered empty, no network.
      if (/^fonts\.(googleapis|gstatic)\.com$/.test(url.host)) return route.fulfill({ status: 200, contentType: 'text/css', body: '' });
      // three.js from the local install (the pages' import map points at unpkg 0.160.0)
      if (url.host === 'unpkg.com' && p.startsWith('/three@0.160.0/')) return fulfillFile(route, path.join(THREE, p.replace('/three@0.160.0/', '')));
      state.blocked.push(req.url());
      return route.abort();
    } catch (e) {
      state.errors.push('route: ' + e.message);
      try { await route.abort(); } catch (e2) {}
    }
  });

  const pg = await context.newPage();
  // The size card's View Transitions (morph()) can time out in a headless renderer; that is the
  // card's existing animation, not the collector, and the card falls back to a plain swap.
  pg.on('pageerror', (e) => { if (!/Transition was aborted/.test(e.message)) state.errors.push('pageerror: ' + e.message); });
  pg.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource|net::ERR|404|401|422|THREE\.|GLTFLoader|WebGL/i.test(m.text())) state.errors.push('console: ' + m.text().slice(0, 300)); });
  const q = new URLSearchParams({ consent: opts.consent || 'granted', ...(opts.query || {}) });
  await pg.goto(PDP + '?' + q.toString(), { waitUntil: 'load' });
  return { page: pg, context, state };
}

export const calls = (state, p) => state.calls.filter((c) => c.path === p);
export const tracks = (state, type) => calls(state, '/api/events/track').filter((c) => !type || c.body.event_type === type);
export const beacons = (state, t) => calls(state, '/api/events/store-beacon').filter((c) => !t || c.body.t === t);
export async function until(fn, ms = 8000, step = 50) {
  const end = Date.now() + ms;
  for (;;) {
    let v = null;
    try { v = await fn(); } catch (e) { v = null; }
    if (v) return v;
    if (Date.now() > end) return null;
    await new Promise((r) => setTimeout(r, step));
  }
}
export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
export async function shopStorage(pg, key) { return pg.evaluate((k) => { try { return localStorage.getItem(k); } catch (e) { return '__blocked__'; } }, key); }
export function sizeFrame(pg) { return pg.frames().find((f) => f.url().includes('/size-finder.html') && f.parentFrame() === pg.mainFrame()); }

/** Answers the size quiz in the open size card. age: the band to pick. */
export async function doQuiz(pg, { age = '25-34', frame } = {}) {
  const f = frame || await until(() => sizeFrame(pg));
  if (!f) throw new Error('size card frame not found');
  const step = async (sel, text) => {
    const loc = text ? f.locator('.ask ' + sel, { hasText: text }) : f.locator('.ask ' + sel);
    await loc.first().waitFor({ state: 'visible', timeout: 8000 });
    await loc.first().click();
    await sleep(500);
  };
  await step('.pick', 'Women');
  await step('.ok');            // height
  await step('.ok');            // weight
  await step('.pick', age);
  await step('.fig:nth-child(2)'); // bust: average
  await step('.fig:nth-child(3)'); // hips: wider
  await step('.ok');            // fit
  return f;
}
