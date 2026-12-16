/*
  TryOn checkout pixel. Buy it now, Shop Pay and other accelerated checkouts skip the cart, so
  the cart attributes written by tryon-traffic.js never reach the order. On checkout_completed
  this reads the widget's visitor id (tryon_vid) and recent session ids (tryon_sids), which
  tryon-traffic.js keeps in the store's localStorage, plus the cart attributes on the checkout
  (_tryon_visitor_id, _tryon_session_ids) for checkouts on another domain, and tells TryOn which
  order they belong to.

  Shopify's own visitor id (event.clientId, Shopify's analytics cookie) is a second key that
  outlives ours: Safari clears script-written storage after 7 days without a visit. On every
  store page where tryon_vid exists, page_viewed reports the pair {vid, cid} once a day
  (LINK_ENDPOINT); checkout_completed always sends cid, so the server can find the widget
  visitor of a checkout whose storage no longer has tryon_vid.

  Gated by Shopify on analytics consent (customer_privacy in shopify.extension.toml).
  Plain JavaScript, no Liquid, no imports: unit-tested with stubbed analytics / browser.
*/
export const ENDPOINT = 'https://tryon.global/api/events/checkout-pixel';
export const LINK_ENDPOINT = 'https://tryon.global/api/events/client-link';
const VID_RE = /^[A-Za-z0-9_-]{8,64}$/;
const CID_RE = /^[A-Za-z0-9._:-]{8,128}$/;
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

// "gid://shopify/OrderIdentity/123" or "123" -> "123"
function numericId(v) {
  const m = String(v == null ? '' : v).match(/(\d+)$/);
  return m ? m[1] : null;
}

function post(url, body) {
  return fetch(url, { method: 'POST', keepalive: true, mode: 'no-cors', headers: { 'Content-Type': 'text/plain;charset=UTF-8' }, body: JSON.stringify(body) });
}

export function tryonPixel({ analytics, browser, init, settings }) {
  const shopOf = () => String((init && init.data && init.data.shop && init.data.shop.myshopifyDomain) || (settings && settings.shop) || '').toLowerCase();
  const cidOf = (event) => (event && CID_RE.test(String(event.clientId || '')) ? String(event.clientId) : null);

  // A widget visitor on any store page: pair our id with Shopify's, once a day per pair.
  analytics.subscribe('page_viewed', async (event) => {
    try {
      const shop = shopOf(), cid = cidOf(event);
      if (!shop || !cid) return;
      let vid = null;
      try { vid = await browser.localStorage.getItem('tryon_vid'); } catch (e) { vid = null; }
      if (!VID_RE.test(String(vid || ''))) return;
      const key = `${vid}|${cid}|${new Date().toISOString().slice(0, 10)}`;
      let last = null;
      try { last = await browser.localStorage.getItem('tryon_cid_sent'); } catch (e) { last = null; }
      if (last === key) return;
      await post(LINK_ENDPOINT, { shop, vid, cid });
      try { await browser.localStorage.setItem('tryon_cid_sent', key); } catch (e) {}
    } catch (e) { /* never surfaces on the store */ }
  });

  analytics.subscribe('checkout_completed', async (event) => {
    try {
      const checkout = (event && event.data && event.data.checkout) || {};
      const shop = shopOf();
      if (!shop) return;
      const cid = cidOf(event);
      let vid = null;
      let sids = [];
      try { vid = await browser.localStorage.getItem('tryon_vid'); } catch (e) { vid = null; }
      try { sids = String((await browser.localStorage.getItem('tryon_sids')) || '').split(','); } catch (e) { sids = []; }
      // The pixel's storage is the checkout page's own (Shopify runs browser.localStorage in the
      // top frame). A checkout on another domain than the store (headless, custom checkout
      // domain) has none of it: the cart attributes written by tryon-traffic.js travel with the
      // checkout and are consent-gated the same way.
      const attrs = {};
      for (const a of (checkout.attributes || [])) if (a && typeof a.key === 'string') attrs[a.key] = String(a.value == null ? '' : a.value);
      vid = VID_RE.test(String(vid || '')) ? String(vid) : (VID_RE.test(attrs._tryon_visitor_id || '') ? attrs._tryon_visitor_id : null);
      const seen = new Set();
      sids = [...String(attrs._tryon_session_ids || '').split(','), ...sids]
        .filter((s) => UUID_RE.test(s) && !seen.has(s.toLowerCase()) && seen.add(s.toLowerCase())).slice(-10);
      // With only Shopify's id the server looks up whether it belongs to a widget visitor.
      if (!vid && !sids.length && !cid) return;
      const body = { shop, vid: vid || undefined, cid: cid || undefined, sids, checkout_token: checkout.token || undefined, order_id: numericId(checkout.order && checkout.order.id) || undefined };
      await post(ENDPOINT, body);
    } catch (e) { /* a pixel failure must never surface in checkout */ }
  });
}
