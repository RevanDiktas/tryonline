/*
  TryOn checkout pixel. Buy it now, Shop Pay and other accelerated checkouts skip the cart, so
  the cart attributes written by tryon-traffic.js never reach the order. On checkout_completed
  this reads the widget's visitor id (tryon_vid) and recent session ids (tryon_sids), which
  tryon-traffic.js keeps in the store's localStorage, plus the cart attributes on the checkout
  (_tryon_visitor_id, _tryon_session_ids) for checkouts on another domain, and tells TryOn which
  order they belong to.

  Gated by Shopify on analytics consent (customer_privacy in shopify.extension.toml).
  Plain JavaScript, no Liquid, no imports: unit-tested with stubbed analytics / browser.
*/
export const ENDPOINT = 'https://tryon.global/api/events/checkout-pixel';
const VID_RE = /^[A-Za-z0-9_-]{8,64}$/;
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

// "gid://shopify/OrderIdentity/123" or "123" -> "123"
function numericId(v) {
  const m = String(v == null ? '' : v).match(/(\d+)$/);
  return m ? m[1] : null;
}

export function tryonPixel({ analytics, browser, init, settings }) {
  analytics.subscribe('checkout_completed', async (event) => {
    try {
      const checkout = (event && event.data && event.data.checkout) || {};
      const shop = String((init && init.data && init.data.shop && init.data.shop.myshopifyDomain) || (settings && settings.shop) || '').toLowerCase();
      if (!shop) return;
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
      if (!vid && !sids.length) return;   // not a widget shopper: nothing to say
      const body = { shop, vid: vid || undefined, sids, checkout_token: checkout.token || undefined, order_id: numericId(checkout.order && checkout.order.id) || undefined };
      await fetch(ENDPOINT, { method: 'POST', keepalive: true, mode: 'no-cors', headers: { 'Content-Type': 'text/plain;charset=UTF-8' }, body: JSON.stringify(body) });
    } catch (e) { /* a pixel failure must never surface in checkout */ }
  });
}
