/*
  TryOn: store traffic, cart attribution and consent, on the store's own page. Loaded by both
  blocks on product pages.

  - visit(): once per visitor per day, a shopper saw a product page that has our button. With
    analytics allowed, every visit also tags the cart with _tryon_visitor_id (once per page,
    a moment after load), so an order from a shopper who used the widget on an earlier visit,
    or who saw the button and never clicked, still names the visitor. The server only calls an
    order a widget order when that visitor has a real widget session; a visitor id alone
    attributes nothing (attribution.py, "visitor").
  - used(sessionId): the widget showed this shopper a size or the 3D try-on, or added to cart.
    Counts the shopper once per day and tags the cart with _tryon_visitor_id,
    _tryon_session_id (latest) and _tryon_session_ids (last 10, newest last). Cart attributes
    survive line edits, so the order is linked whichever Add to cart button they use.
  - Same cart without consent (Revan, 2026-12-16): a shopper who has not answered the banner
    (or a store with none, e.g. La Fam) still gets the session ids on the cart they are using,
    and nothing else: no visitor id, nothing in this device's storage, no beacon. The order
    from that cart links to the size finder they used; a later visit in a new cart does not.
    An explicit refusal still gets nothing and clears the cart's ids. sameCart() says whether
    the widget may put its session id on the line.
  - cart(ok, sessionId, variantId, size): the store accepted or refused the widget's add.
  - count(kind): without consent, an aggregate count only ({t:'n', shop, k, product_id}): no
    id, no storage, no dedupe. Kinds: pdp_view, widget_shown, widget_opened, size_shown,
    cart_ok, cart_fail.
  - prefGet / prefSet: the size card's answers (tryon_size_profile, tryon_size_known) last past
    this visit only with preferences consent; otherwise they live in sessionStorage.
  - On a refusal the visitor id, session list and visit keys are removed from this device.
  - tell(iframe): TRYON_CONSENT {analytics, context} for our frames, which collect nothing new
    until told. Sent again when the shopper answers the store's cookie banner.
  - The recent session list is also kept in localStorage (tryon_sids) for the checkout pixel
    (extensions/tryon-pixel), which covers Buy it now / Shop Pay where the cart is skipped.
  - While analytics are allowed: product page scroll depth, dwell and taps on the size picker,
    gallery, size chart, Add to cart and our button, sent in batches every 10 s.

  The visitor id is a random id kept in this store's localStorage: no account, no cookie,
  nothing personal. Consent fails closed: nothing is sent or written until Shopify's Customer
  Privacy API (loaded through Shopify.loadFeatures, at most 3 s) says analytics are allowed,
  apart from a consent log row for a visitor we already know. Only a page with no Shopify
  loader at all (not a Shopify store) counts as allowed by default. Every entry point is wrapped: a failure here never breaks the page.
*/
(function () {
  if (window.TryonTraffic) return;
  var script = document.currentScript;
  function attr(n, d) { return (script && script.getAttribute(n)) || d; }
  var SHOP = attr('data-shop', '');
  var PRODUCT = attr('data-product', '');
  var BASE = attr('data-base', 'https://tryon.global');
  // Our frames' origin: consent and visitor context are posted to it and nowhere else.
  var FRAME_ORIGIN = (function () { try { return new URL(BASE).origin; } catch (e) { return 'https://tryon.global'; } })();
  var VID_KEY = 'tryon_vid';
  var FIRST_KEY = 'tryon_vid_first';
  var VID_RE = /^[A-Za-z0-9_-]{8,64}$/;
  var UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  var T0 = Date.now();
  function noop() {}
  // s: 'session' for sessionStorage. Resolved inside the try: with storage blocked even reading
  // window.localStorage throws (Safari, strict privacy settings).
  function store(s) { return s === 'session' ? window.sessionStorage : window.localStorage; }
  function get(k, s) { try { return store(s).getItem(k); } catch (e) { return null; } }
  function set(k, v, s) { try { store(s).setItem(k, v); return true; } catch (e) { return false; } }
  function root() { return (window.Shopify && window.Shopify.routes && window.Shopify.routes.root) || '/'; }
  function api() { try { return window.Shopify && window.Shopify.customerPrivacy; } catch (e) { return null; } }

  // Consent fails closed. On Shopify the Customer Privacy API exists only once
  // Shopify.loadFeatures('consent-tracking-api') has called back: until then, or if it errors,
  // nothing new is collected and no visitor id is written. Allowed by default only on a page
  // with no Shopify loader at all (not a Shopify store, e.g. our own demo).
  function loader() { return !!(window.Shopify && typeof window.Shopify.loadFeatures === 'function'); }
  // A banner app not synced to Shopify (seen live: Cookiebot) leaves Shopify answering
  // "allowed" for an EU visitor who has decided nothing. In the EEA, UK and Switzerland a
  // blank decision is therefore a no, whatever analyticsProcessingAllowed() says.
  var EEA = ' AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE IS LI NO GB CH ';
  function undecidedInEea(cp, field) {
    if (typeof cp.getRegion !== 'function' || typeof cp.currentVisitorConsent !== 'function') return false;
    var cc = String(cp.getRegion() || '').slice(0, 2).toUpperCase();
    if (cc.length !== 2 || EEA.indexOf(' ' + cc + ' ') < 0) return false;
    var c = cp.currentVisitorConsent();
    var v = c && c[field || 'analytics'];
    return v !== 'yes' && v !== 'no';
  }
  function allowed() {
    try {
      var cp = api();
      if (cp && typeof cp.analyticsProcessingAllowed === 'function') return cp.analyticsProcessingAllowed() === true && !undecidedInEea(cp, 'analytics');
      return !cp && !loader();
    } catch (e) { return false; }
  }
  // What the shopper answered, for our frames: true, false (an explicit refusal) or null (no
  // answer, or the API cannot tell: still loading, failed, undecided in the EEA).
  function analyticsState() {
    if (allowed()) return true;
    try {
      var cp = api();
      if (!cp || typeof cp.analyticsProcessingAllowed !== 'function') return null;
      if (undecidedInEea(cp, 'analytics')) return null;
      if (typeof cp.currentVisitorConsent === 'function') {
        var c = cp.currentVisitorConsent();
        return c && c.analytics === 'no' ? false : null;
      }
      return cp.analyticsProcessingAllowed() === false ? false : null;
    } catch (e) { return null; }
  }
  // Preferences (keeping the shopper's size answers past this visit): the same rules.
  function prefsAllowed() {
    try {
      var cp = api();
      if (cp && typeof cp.preferencesProcessingAllowed === 'function') return cp.preferencesProcessingAllowed() === true && !undecidedInEea(cp, 'preferences');
      return !cp && !loader();
    } catch (e) { return false; }
  }

  // The size card's answers on the store's own site. With preferences consent they last
  // (localStorage); without it only for this visit (sessionStorage).
  var PREF_KEYS = ['tryon_size_profile', 'tryon_size_known'];
  function prefGet(k) { var v = get(k, 'session'); return v != null ? v : get(k); }
  function prefSet(k, v) {
    if (settled && prefsAllowed()) { set(k, v); try { store('session').removeItem(k); } catch (e) {} }
    else set(k, v, 'session');
  }
  // Consent answered or changed: move the answers to where they now belong.
  function syncPrefs() {
    var keep = prefsAllowed();
    if (!keep && !api()) return;   // no answer from the API: leave what is there
    PREF_KEYS.forEach(function (k) {
      try {
        if (keep) { var s = get(k, 'session'); if (s != null) { set(k, s); store('session').removeItem(k); } }
        else { var l = get(k); if (l != null) { set(k, l, 'session'); store().removeItem(k); } }
      } catch (e) {}
    });
  }
  var settled = false, queue = [];
  // Runs fn once the consent API has answered (or 3 s have passed: then it is refused until it answers).
  function whenSettled(fn) { if (settled) { try { fn(); } catch (e) {} } else queue.push(fn); }
  function settle() {
    if (settled) return;
    settled = true;
    queue.splice(0).forEach(function (fn) { try { fn(); } catch (e) {} });
  }

  // A visitor who already had an id 30 minutes before this page is a returning one.
  var returning = VID_RE.test(get(VID_KEY) || '') && !(Date.now() - (+get(FIRST_KEY) || 0) < 1800000);

  function visitorId(create) {
    var v = get(VID_KEY);
    if (v && VID_RE.test(v)) return v;
    if (!create) return null;
    try {
      var bytes = new Uint8Array(16);
      (window.crypto || window.msCrypto).getRandomValues(bytes);
      v = 'v_' + Array.prototype.map.call(bytes, function (b) { return ('0' + b.toString(16)).slice(-2); }).join('');
    } catch (e) { return null; }
    if (!set(VID_KEY, v)) return null;   // storage blocked: this shopper is not counted
    set(FIRST_KEY, String(Date.now()));
    return v;
  }

  // text/plain keeps it a "simple" request: no CORS preflight. Beacon first, keepalive fetch after.
  function beacon(path, obj) {
    var body = JSON.stringify(obj), url = BASE + path, ok = false;
    try { if (navigator.sendBeacon) ok = navigator.sendBeacon(url, new Blob([body], { type: 'text/plain;charset=UTF-8' })); } catch (e) {}
    if (!ok) {
      try { fetch(url, { method: 'POST', mode: 'no-cors', keepalive: true, headers: { 'Content-Type': 'text/plain;charset=UTF-8' }, body: body }).catch(noop); ok = true; } catch (e) {}
    }
    return ok;
  }

  // visit / used: once per type per day. cart_ok / cart_fail: every time.
  function send(type, extra) {
    if (!SHOP || !allowed()) return false;
    var vid = visitorId(true);
    if (!vid) return false;
    var daily = type === 'visit' || type === 'used';
    var dayKey = 'tryon_sent_' + type, today = new Date().toISOString().slice(0, 10);
    if (daily && get(dayKey) === today) return true;
    var body = { t: type, shop: SHOP, vid: vid, product_id: PRODUCT };
    for (var k in extra) if (extra[k] != null && extra[k] !== '') body[k] = extra[k];
    var ok = beacon('/api/events/store-beacon', body);
    if (ok && daily) set(dayKey, today);
    return ok;
  }

  // ---- counts without consent: an aggregate count, no identifier, nothing stored on the device,
  // no dedupe. Only when analytics are not allowed: consented visitors are counted by the
  // beacons above, so nothing is counted twice.
  var COUNT_KINDS = ' pdp_view widget_shown widget_opened size_shown cart_ok cart_fail ';
  var counted = {};
  function count(k, oncePerPage) {
    if (!SHOP || allowed() || COUNT_KINDS.indexOf(' ' + k + ' ') < 0) return;
    if (oncePerPage) { if (counted[k]) return; counted[k] = 1; }
    beacon('/api/events/store-beacon', { t: 'n', shop: SHOP, k: k, product_id: PRODUCT });
  }

  // Analytics not allowed: forget them on this device and stop. The cart's session ids stay
  // unless the shopper explicitly refused (they are the same-cart link, see the header).
  var STORED = ['tryon_vid', 'tryon_vid_first', 'tryon_sids', 'tryon_sent_visit', 'tryon_sent_used', 'tryon_consent_sent'];
  function forget() {
    STORED.forEach(function (k) { try { store().removeItem(k); } catch (e) {} });
    try { store('session').removeItem('tryon_touch'); } catch (e) {}
    lastTag = ''; latestSid = null;
    clearCart(refused());
  }
  // ...and on the cart, so an order placed after the refusal is not linked. Line properties
  // already in the cart stay (removing them means re-adding lines); the server ignores them
  // for a visitor whose latest answer is no.
  var CART_ATTRS = ['_tryon_visitor_id', '_tryon_session_id', '_tryon_session_ids'];
  function clearCart(all) {
    chain = chain.then(function () {
      return fetch(root() + 'cart.js', { credentials: 'same-origin', headers: { Accept: 'application/json' } })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (cart) {
          var a = (cart && cart.attributes) || {}, want = {};
          (all ? CART_ATTRS : CART_ATTRS.slice(0, 1)).forEach(function (k) { if (a[k]) want[k] = ''; });
          if (!Object.keys(want).length) return;
          return fetch(root() + 'cart/update.js', {
            method: 'POST', credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
            body: JSON.stringify({ attributes: want })
          });
        });
    }).catch(noop);
  }

  // ---- cart attributes. One write at a time, so two quick calls cannot drop a session.
  // The same list in the store's localStorage, for the checkout pixel: Buy it now and Shop Pay
  // skip the cart, and with it the cart attributes.
  function keepSid(sid) {
    var list = String(get('tryon_sids') || '').split(',').filter(function (s) { return UUID_RE.test(s) && s !== sid; });
    list.push(sid);
    set('tryon_sids', list.slice(-10).join(','));
  }

  var chain = Promise.resolve();
  var lastTag = '';
  var latestSid = null;
  // Without consent (and no explicit refusal) only the session ids go on: no visitor id, nothing
  // kept on the device.
  function tagCart(sid) {
    var consented = allowed();
    if (!consented && (!sid || !sameCart())) return chain;
    var vid = consented ? visitorId(true) : null;   // null when storage is blocked: the session ids still go on
    if (sid && consented) keepSid(sid);
    if (!vid && !sid) return chain;
    var key = vid + '|' + sid;
    if (key === lastTag) return chain;
    chain = chain.then(function () {
      if (key === lastTag) return;
      return fetch(root() + 'cart.js', { credentials: 'same-origin', headers: { Accept: 'application/json' } })
        .then(function (r) { return r.ok ? r.json() : null; })
        .catch(function () { return null; })
        .then(function (cart) {
          var a = (cart && cart.attributes) || {};
          var want = {};
          if (vid && a._tryon_visitor_id !== vid) want._tryon_visitor_id = vid;
          if (sid) {
            if (a._tryon_session_id !== sid) want._tryon_session_id = sid;
            // Without the cart's own list there is nothing to merge with: leave the list alone.
            if (cart) {
              var list = String(a._tryon_session_ids || '').split(',').filter(function (s) { return UUID_RE.test(s) && s !== sid; });
              list.push(sid);
              var joined = list.slice(-10).join(',');
              if (a._tryon_session_ids !== joined) want._tryon_session_ids = joined;
            }
          }
          if (!Object.keys(want).length) { lastTag = key; return; }
          if (consented ? !allowed() : !sameCart()) return;   // consent changed while we were reading the cart
          // Only our own keys: Shopify merges them into the cart's other attributes.
          return fetch(root() + 'cart/update.js', {
            method: 'POST', credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
            body: JSON.stringify({ attributes: want })
          }).then(function (r) { if (r.ok && cart) lastTag = key; });
        });
    }).catch(noop);
    return chain;
  }

  // An explicit no from the shopper (not "no answer"). With no banner, or undecided, this is false.
  function refused() { return analyticsState() === false; }
  // The session id may go on the cart this shopper is using: allowed, or not refused.
  function sameCart() { return !refused(); }

  // ---- consent: Shopify's banner, our frames, and a log row when the answer changes.
  function consentState() {
    var s = { analytics: allowed() };
    try {
      var cp = api();
      if (cp) {
        if (typeof cp.marketingAllowed === 'function') s.marketing = !!cp.marketingAllowed();
        if (typeof cp.preferencesProcessingAllowed === 'function') s.preferences = !!cp.preferencesProcessingAllowed();
        if (typeof cp.saleOfDataAllowed === 'function') s.sale_of_data = !!cp.saleOfDataAllowed();
        if (typeof cp.getRegion === 'function') { var r = cp.getRegion(); if (r) s.region = String(r).slice(0, 16); }
      }
    } catch (e) {}
    return s;
  }
  function logConsent() {
    if (!SHOP || !api()) return;   // no banner: nothing was asked
    var s = consentState();
    var vid = visitorId(s.analytics);   // a refusal is logged only for a visitor we already know
    if (!vid) return;
    var key = JSON.stringify(s);
    if (get('tryon_consent_sent') === key) return;
    s.shop = SHOP; s.vid = vid;
    if (beacon('/api/events/consent', s)) set('tryon_consent_sent', key);
  }

  // Where this visit came from: the first outside referrer and UTM tags of the browsing session.
  function firstTouch() {
    var t = null;
    try { t = JSON.parse(get('tryon_touch', 'session') || 'null'); } catch (e) {}
    if (t) return t;
    t = {};
    try {
      var p = new URLSearchParams(location.search), utm = {};
      ['source', 'medium', 'campaign', 'content', 'term'].forEach(function (k) { var v = p.get('utm_' + k); if (v) utm[k] = v.slice(0, 200); });
      if (Object.keys(utm).length) t.utm = utm;
      var ref = document.referrer ? new URL(document.referrer).hostname : '';
      if (ref && ref !== location.hostname) t.referrer_host = ref.slice(0, 255);
    } catch (e) {}
    set('tryon_touch', JSON.stringify(t), 'session');
    return t;
  }

  var frames = [];
  function consentMessage() {
    var msg = { type: 'TRYON_CONSENT', analytics: analyticsState(), preferences: prefsAllowed() };
    if (msg.analytics === true) {
      var t = firstTouch(), c = { is_returning: returning };
      var vid = visitorId(true);
      if (vid) c.visitor_id = vid;
      if (t.referrer_host) c.referrer_host = t.referrer_host;
      if (t.utm) c.utm = t.utm;
      msg.context = c;
    }
    return msg;
  }
  function tell(iframe) {
    try {
      if (iframe && frames.indexOf(iframe) < 0) frames.push(iframe);
      var msg = consentMessage();
      (iframe ? [iframe] : frames).forEach(function (f) { try { f.contentWindow.postMessage(msg, FRAME_ORIGIN); } catch (e) {} });
    } catch (e) {}
  }

  // ---- product page interactions (analytics allowed only)
  var pts = [], on = false, bound = false, depth = 0, scrollTimer = 0, lastPointer = 'mouse';
  var visibleMs = 0, sentDwell = -1, visibleFrom = document.visibilityState === 'hidden' ? 0 : Date.now();
  function point(k, el, x, y, v) {
    if (!on) return;
    var p = { k: k, t: Date.now() - T0 };
    if (el) p.el = el;
    if (x != null && y != null) { p.x = Math.round(x * 1000) / 1000; p.y = Math.round(y * 1000) / 1000; }
    if (v != null) p.v = Math.round(v);
    pts.push(p);
    if (pts.length >= 200) flush();
  }
  function flush() {
    if (!pts.length) return;
    if (!on || !allowed() || !SHOP) { pts = []; return; }
    var body = { shop: SHOP, surface: 'pdp', points: pts.splice(0, 200) };
    var vid = visitorId(true);
    if (latestSid) body.sid = latestSid;
    if (vid) body.vid = vid;
    if (PRODUCT) body.product_id = PRODUCT;
    beacon('/api/events/interactions', body);
  }
  var SIZE_WORD = /size|maat|taille|talla|gr(ö|oe|ss)e/i;
  var CHART_WORD = /size ?(chart|guide)|sizing|maattabel|guide des tailles|gr(ö|oe)(ß|ss)entabelle|gu[ií]a de tallas/i;
  function classify(t) {
    var n = t.closest('[data-tryon-btn],[data-tryon-size-open],[data-tryon-open]');
    if (n) return { el: 'tryon_button', node: n };
    n = t.closest('form[action*="/cart/add"] [type="submit"], form[action*="/cart/add"] button[name="add"]');
    if (n) return { el: 'add_to_cart', node: n };
    n = t.closest('a,button,summary,[role="button"]');
    if (n && CHART_WORD.test((n.textContent || '').slice(0, 80))) return { el: 'size_chart', node: n };
    n = t.closest('variant-selects label, variant-radios label, variant-selects input, variant-radios input, form[action*="/cart/add"] label, form[action*="/cart/add"] select, [data-option-value], [role="radio"]');
    if (n) {
      var box = n.closest('fieldset'), legend = box && box.querySelector('legend');
      var name = (n.getAttribute('name') || '') + ' ' + (n.getAttribute('for') || '') + ' ' + (legend ? legend.textContent : '');
      return { el: SIZE_WORD.test(name) ? 'size_option' : 'variant_option', node: n };
    }
    n = t.closest('media-gallery, .product__media-wrapper, .product__media-list, .product-gallery, .product-single__media, [data-product-media], [data-media-id]');
    if (n) return { el: 'gallery', node: n };
    return null;
  }
  function onPointer(e) { lastPointer = e.pointerType || 'mouse'; }
  function onClick(e) {
    try {
      if (!on || !e.target || !e.target.closest) return;
      var hit = classify(e.target);
      if (!hit) return;
      var x = null, y = null;
      if (e.clientX || e.clientY) {   // 0,0 = keyboard
        var r = hit.node.getBoundingClientRect();
        if (r.width && r.height) {
          x = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
          y = Math.min(1, Math.max(0, (e.clientY - r.top) / r.height));
        }
      }
      point(lastPointer === 'touch' ? 'tap' : 'click', hit.el, x, y);
      if (hit.el === 'size_chart') point('size_chart_view', 'size_chart');
    } catch (err) {}
  }
  function onScroll() {
    if (!on || scrollTimer) return;
    scrollTimer = setTimeout(function () {
      scrollTimer = 0;
      try {
        var h = document.documentElement.scrollHeight;
        var d = h ? (window.scrollY + window.innerHeight) / h : 0;
        [25, 50, 75, 100].forEach(function (m) { if (m > depth && d >= m / 100 - 0.01) { depth = m; point('scroll', 'page', null, null, m); } });
      } catch (e) {}
    }, 250);
  }
  function onHidden() {
    try {
      if (visibleFrom) { visibleMs += Date.now() - visibleFrom; visibleFrom = 0; }
      if (visibleMs !== sentDwell) { sentDwell = visibleMs; point('dwell', 'page', null, null, visibleMs); }
      flush();
    } catch (e) {}
  }
  function onVisibility() {
    if (document.visibilityState === 'hidden') onHidden();
    else if (!visibleFrom) visibleFrom = Date.now();
  }
  function start() {
    if (on || !SHOP || !allowed()) return;
    on = true;
    if (!bound) {
      bound = true;
      document.addEventListener('pointerdown', onPointer, { passive: true, capture: true });
      document.addEventListener('click', onClick, { passive: true, capture: true });
      window.addEventListener('scroll', onScroll, { passive: true });
      document.addEventListener('visibilitychange', onVisibility, { passive: true });
      window.addEventListener('pagehide', onHidden, { passive: true });
      setInterval(flush, 10000);
    }
    onScroll();
  }
  function stop() { on = false; pts = []; depth = 0; }

  // The shopper answered the banner, or the API arrived late: act on the new answer.
  function onConsentChange() {
    try {
      if (!settled) { settle(); return; }
      logConsent();   // a refusal is logged with the id we are about to forget
      if (allowed()) { send('visit'); firstTouch(); start(); tagVisitor(); } else { stop(); if (api()) forget(); }
      syncPrefs();
      tell();
    } catch (e) {}
  }

  // Every consented product-page visit puts the visitor id on the cart, a moment after load so
  // the page is not slowed. tagCart writes nothing when the cart already carries it.
  var visitorTagTimer = 0;
  function tagVisitor() {
    if (!allowed() || visitorTagTimer) return;
    visitorTagTimer = setTimeout(function () { visitorTagTimer = 0; if (allowed()) tagCart(null); }, 1200);
  }

  function sidOf(v) { return UUID_RE.test(String(v || '')) ? String(v) : null; }
  window.TryonTraffic = {
    visit: function () { whenSettled(function () { send('visit'); tagVisitor(); }); },
    used: function (sid) {
      sid = sidOf(sid);
      return new Promise(function (res) {
        whenSettled(function () {
          if (sid && allowed()) latestSid = sid;
          send('visit'); send('used', { sid: sid });
          tagCart(sid).then(res, res);
        });
      });
    },
    count: function (k, oncePerPage) { whenSettled(function () { count(k, oncePerPage); }); },
    cart: function (ok, sid, variantId, size) {
      whenSettled(function () {
        count(ok ? 'cart_ok' : 'cart_fail');
        var v = /^\d+$/.test(String(variantId || '')) ? String(variantId) : null;
        send(ok ? 'cart_ok' : 'cart_fail', { sid: sidOf(sid), variant_id: v, size: size ? String(size).slice(0, 32) : null });
      });
    },
    tell: function (iframe) {
      if (iframe && frames.indexOf(iframe) < 0) frames.push(iframe);
      whenSettled(function () { tell(iframe); });
    },
    allowed: function () { return settled && allowed(); },
    sameCart: function () { return settled && sameCart(); },
    prefs: function () { return settled && prefsAllowed(); },
    prefGet: prefGet,
    prefSet: prefSet,
    flush: flush
  };

  function boot() {
    whenSettled(function () {
      send('visit'); count('pdp_view'); logConsent(); start(); syncPrefs();
      if (allowed()) { firstTouch(); tagVisitor(); }   // the landing page's UTM / referrer, before the shopper browses on
      if (!allowed() && api()) forget();   // refused (or undecided in the EEA) on an earlier page
    });
    try {
      if (api() && typeof api().analyticsProcessingAllowed === 'function') { settle(); return; }
      if (!loader()) { settle(); return; }
      setTimeout(settle, 3000);
      window.Shopify.loadFeatures([{ name: 'consent-tracking-api', version: '0.1' }], function () {
        if (settled) onConsentChange(); else settle();   // an error leaves the API missing: refused
      });
    } catch (e) { settle(); }
  }
  try { document.addEventListener('visitorConsentCollected', onConsentChange); } catch (e) {}
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
