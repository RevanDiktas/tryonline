/*
  TryOn collector, shared by the widget pages (size-finder.html, test-viewer.html, ar-tryon.html).

  Consent: nothing new is collected until the store page says the shopper allows analytics
  (TRYON_CONSENT {analytics, context} from the parent frame, sent by tryon-traffic.js from
  Shopify's Customer Privacy API). Default: not allowed. Opened outside a frame: not allowed.

  - session(source): extra fields for POST /api/events/tryon-session (join keys always; visitor
    id and device / visit context only with consent).
  - event(body): join keys for POST /api/events/track (visitor id only with consent).
  - point(...) / clicks(...): interaction points, sent to /api/events/interactions every 10 s
    and when the page is hidden (beacon, text/plain), at most 200 points per batch.
  - bodyInputs(headers, obj): POST /api/events/body-inputs, only with consent.
  - consent_analytics is three-state: true, false only after the store page's explicit refusal,
    null while unknown. A late answer upgrades this frame's session (/api/events/session-consent).
  - prefs() / onPrefs(fn): the store page's preferences answer (keep answers past this visit).
  - suppress(): the shopper may be under 18; no visitor id, context, interaction or body data
    from here on.
  - postUp(msg): a message to the store page, to its origin only; never ids or answers to '*'.

  Every entry point is wrapped: a collector failure never breaks the widget.
*/
(function () {
  if (window.TryonCollect) return;
  var inFrame = false;
  try { inFrame = window.self !== window.top; } catch (e) { inFrame = true; }
  var VID_RE = /^[A-Za-z0-9_-]{8,64}$/;
  var T0 = Date.now();
  var cfg = { api: '', shop: '', handle: '', spid: '', surface: '' };
  // analytics: allowed (true) or not. tri: what the store page said: true, false (an explicit
  // refusal) or null (no answer yet, or the page cannot tell). Older store blocks never answer.
  var st = { known: !inFrame, analytics: false, tri: null, prefs: false, ctx: {} };
  var sessionState = {};   // session id -> consent state the server has for it (null until told)
  var waiters = [], listeners = [], prefListeners = [], pts = [], sid = null, bound = false;
  var off = false;
  var told = false;   // a TRYON_CONSENT has arrived   // suppress(): a shopper who may be under 18, nothing more is linked to them
  function noop() {}
  try {
    var q = new URLSearchParams(location.search);
    var spid = q.get('shopify_product_id') || '';
    if (/^\d{1,20}$/.test(spid)) cfg.spid = spid;
  } catch (e) {}

  function str(v, n) { return typeof v === 'string' && v ? v.slice(0, n) : undefined; }
  // What the store page told us about the visit; anything unexpected is dropped.
  function cleanCtx(c) {
    var o = {};
    if (!c || typeof c !== 'object') return o;
    if (VID_RE.test(String(c.visitor_id || ''))) o.visitor_id = c.visitor_id;
    if (typeof c.is_returning === 'boolean') o.is_returning = c.is_returning;
    if (str(c.referrer_host, 255)) o.referrer_host = str(c.referrer_host, 255);
    if (c.utm && typeof c.utm === 'object') {
      var u = {};
      ['source', 'medium', 'campaign', 'content', 'term'].forEach(function (k) { if (str(c.utm[k], 200)) u[k] = str(c.utm[k], 200); });
      if (Object.keys(u).length) o.utm = u;
    }
    return o;
  }

  window.addEventListener('message', function (e) {
    try {
      if (!inFrame || e.source !== window.parent || !e.data || e.data.type !== 'TRYON_CONSENT') return;
      var was = st.analytics, wasPrefs = st.prefs;
      st.known = true;
      st.parentOrigin = e.origin;   // the store page itself said this: the surest origin to answer
      st.analytics = e.data.analytics === true;
      st.tri = e.data.analytics === true ? true : e.data.analytics === false ? false : null;
      st.prefs = e.data.preferences === true;
      st.ctx = st.analytics ? cleanCtx(e.data.context) : {};
      if (!st.analytics) pts = [];
      upgradeSession();
      waiters.splice(0).forEach(function (fn) { try { fn(); } catch (err) {} });
      if (was !== st.analytics) listeners.forEach(function (fn) { try { fn(st.analytics); } catch (err) {} });
      var first = !told; told = true;   // the first answer always applies (old copies may be there)
      if (first || wasPrefs !== st.prefs) prefListeners.forEach(function (fn) { try { fn(st.prefs); } catch (err) {} });
    } catch (err) {}
  });

  function consent() { return st.analytics; }
  // Resolves once the store page has answered, or after ms (older store blocks never answer).
  function whenKnown(ms) {
    if (st.known) return Promise.resolve(st.analytics);
    return new Promise(function (res) {
      var done = false;
      function fin() { if (!done) { done = true; res(st.analytics); } }
      waiters.push(fin);
      setTimeout(fin, ms == null ? 1200 : ms);
    });
  }

  function device() {
    var ua = navigator.userAgent || '', c = {};
    var uad = navigator.userAgentData;
    var touchMac = /Macintosh/.test(ua) && navigator.maxTouchPoints > 1;   // iPadOS asks for the desktop site
    var mobile = uad && typeof uad.mobile === 'boolean' ? uad.mobile : /Mobi|iPhone|iPod|Android.*Mobile/i.test(ua);
    var tablet = !mobile && (/iPad|Tablet|Android/i.test(ua) || touchMac);
    c.device_class = mobile ? 'mobile' : tablet ? 'tablet' : 'desktop';
    c.os = /iPhone|iPad|iPod/.test(ua) || touchMac ? 'iOS' : /Android/.test(ua) ? 'Android' : /CrOS/.test(ua) ? 'ChromeOS'
      : /Windows/.test(ua) ? 'Windows' : /Mac OS X|Macintosh/.test(ua) ? 'macOS' : /Linux/.test(ua) ? 'Linux' : undefined;
    c.browser = /Edg\//.test(ua) ? 'Edge' : /OPR\/|Opera/.test(ua) ? 'Opera' : /SamsungBrowser/.test(ua) ? 'Samsung Internet'
      : /FxiOS|Firefox\//.test(ua) ? 'Firefox' : /CriOS|Chrome\//.test(ua) ? 'Chrome' : /Safari\//.test(ua) ? 'Safari' : undefined;
    return c;
  }

  // The visit and device, for the session row. Only with consent.
  function context() {
    // false only after the store page's explicit refusal; unknown (and under 18) stays null.
    if (off) return { consent_analytics: null };
    if (!st.analytics) return { consent_analytics: st.tri === false ? false : null };
    var c = device(), now = new Date();
    try { c.viewport = Math.round(window.innerWidth) + 'x' + Math.round(window.innerHeight); } catch (e) {}
    try { var conn = navigator.connection; if (conn && conn.effectiveType) c.connection_type = String(conn.effectiveType).slice(0, 16); } catch (e) {}
    try { c.locale = str(navigator.language, 35); } catch (e) {}
    try { c.timezone = str(Intl.DateTimeFormat().resolvedOptions().timeZone, 64); } catch (e) {}
    c.local_hour = now.getHours();
    c.local_weekday = now.getDay();
    if (st.ctx.referrer_host) c.referrer_host = st.ctx.referrer_host;
    if (st.ctx.utm) c.utm = st.ctx.utm;
    if (typeof st.ctx.is_returning === 'boolean') c.is_returning = st.ctx.is_returning;
    c.consent_analytics = true;
    Object.keys(c).forEach(function (k) { if (c[k] === undefined) delete c[k]; });
    return c;
  }

  function vid() { return st.analytics && !off ? st.ctx.visitor_id : undefined; }

  // The origin of the page that framed us: from its consent message, else the browser's
  // ancestorOrigins, else a same-origin parent, else the referrer (when it is not ourselves).
  function parentOrigin() {
    if (st.parentOrigin) return st.parentOrigin;
    try { var a = location.ancestorOrigins; if (a && a.length) return a[0]; } catch (e) {}
    try { if (window.parent.location.href) return location.origin; } catch (e) {}
    try { if (document.referrer) { var o = new URL(document.referrer).origin; if (o !== location.origin) return o; } } catch (e) {}
    return null;
  }
  // A message up to the store page: to its origin only. With no known origin, the ids and
  // answers are taken out and the rest goes (an Add to cart still works, unlinked).
  var ANSWERS = { TRYON_SIZE_PROFILE: 1, TRYON_PROFILE: 1 };
  function postUp(msg) {
    try {
      if (!inFrame || !msg) return;
      // Looked up through the public object so a test can play a browser without ancestorOrigins.
      var o = window.TryonCollect.parentOrigin();
      if (o) { window.parent.postMessage(msg, o); return; }
      if (ANSWERS[msg.type]) return;
      var m = JSON.parse(JSON.stringify(msg));
      ['session_id', 'visitor_id', 'user_id', 'profile'].forEach(function (k) { delete m[k]; if (m.payload) delete m.payload[k]; });
      window.parent.postMessage(m, '*');
    } catch (e) {}
  }

  function session(source) {
    lastCreatedTri = off ? null : st.analytics ? true : st.tri === false ? false : null;
    var o = { source: source || cfg.surface || undefined, context: context() };
    if (cfg.handle) o.product_handle = cfg.handle;
    if (cfg.spid) o.shopify_product_id = cfg.spid;
    if (vid()) o.visitor_id = vid();
    return o;
  }

  // Join keys for an analytics event. product_id stays as the page sends it (the handle);
  // the server moves a handle to product_handle and takes metadata.shopify_product_id.
  function event(body) {
    try {
      if (vid()) body.visitor_id = vid();
      if (cfg.handle) body.product_handle = cfg.handle;
      if (cfg.spid) body.metadata = Object.assign({}, body.metadata || {}, { shopify_product_id: cfg.spid });
    } catch (e) {}
    return body;
  }

  function beacon(path, obj) {
    var body = JSON.stringify(obj), url = cfg.api + path, ok = false;
    try { if (navigator.sendBeacon) ok = navigator.sendBeacon(url, new Blob([body], { type: 'text/plain;charset=UTF-8' })); } catch (e) {}
    if (!ok) {
      try { fetch(url, { method: 'POST', keepalive: true, headers: { 'Content-Type': 'text/plain;charset=UTF-8' }, body: body }).catch(noop); ok = true; } catch (e) {}
    }
    return ok;
  }

  function point(k, el, x, y, v) {
    try {
      if (!st.analytics || off || !cfg.shop) return;
      var p = { k: k, t: Date.now() - T0 };
      if (el) p.el = String(el).slice(0, 64);
      if (x != null && y != null && isFinite(x) && isFinite(y)) {
        p.x = Math.round(Math.min(1, Math.max(0, x)) * 1000) / 1000;
        p.y = Math.round(Math.min(1, Math.max(0, y)) * 1000) / 1000;
      }
      if (v != null && isFinite(v)) p.v = Math.round(v * 100) / 100;
      pts.push(p);
      if (pts.length >= 200) flush();
    } catch (e) {}
  }
  function flush() {
    try {
      if (!pts.length) return;
      if (!st.analytics || off || !cfg.shop) { pts = []; return; }
      var body = { shop: cfg.shop, surface: cfg.surface, points: pts.splice(0, 200) };
      if (sid) body.sid = sid;
      if (vid()) body.vid = vid();
      if (cfg.spid || cfg.handle) body.product_id = cfg.spid || cfg.handle;
      beacon('/api/events/interactions', body);
    } catch (e) {}
  }

  // Clicks and taps on the elements `name(target)` names, with the position inside the element.
  function clicks(root, name) {
    var pointer = 'mouse';
    root.addEventListener('pointerdown', function (e) { pointer = e.pointerType || 'mouse'; }, { passive: true, capture: true });
    root.addEventListener('click', function (e) {
      try {
        if (!st.analytics || !e.target || !e.target.closest) return;
        var hit = name(e.target);
        if (!hit) return;
        var x = null, y = null;
        if (e.clientX || e.clientY) {
          var r = hit.node.getBoundingClientRect();
          if (r.width && r.height) { x = (e.clientX - r.left) / r.width; y = (e.clientY - r.top) / r.height; }
        }
        point(pointer === 'touch' ? 'tap' : 'click', hit.el, x, y);
      } catch (err) {}
    }, { passive: true, capture: true });
  }

  // headers: the page's proof of the signed-in shopper (X-Widget-Token), when obj has a user_id.
  // The store page answered after this frame's session was made: tell the server once per
  // session per state (it only moves an unknown session to true / false).
  var lastCreatedTri = null;
  function upgradeSession() {
    try {
      if (!sid || off || st.tri === null || !cfg.shop) return;
      if (sessionState[sid] === st.tri) return;
      sessionState[sid] = st.tri;
      var body = { session_id: sid, shop_domain: cfg.shop, analytics: st.tri };
      if (st.tri === true && vid()) body.visitor_id = vid();
      fetch(cfg.api + '/api/events/session-consent', {
        method: 'POST', keepalive: true, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
      }).catch(noop);
    } catch (e) {}
  }

  function bodyInputs(headers, obj) {
    try {
      if (!st.analytics || off || !obj || !obj.session_id) return Promise.resolve(false);
      if (vid()) obj.visitor_id = vid();
      obj.consent_analytics = true;
      return fetch(cfg.api + '/api/events/body-inputs', {
        method: 'POST', keepalive: true, headers: Object.assign({}, headers || {}, { 'Content-Type': 'application/json' }), body: JSON.stringify(obj)
      }).then(function (r) { return r.ok; }).catch(function () { return false; });
    } catch (e) { return Promise.resolve(false); }
  }

  function init(o) {
    try {
      if (o) {
        if (o.api != null) cfg.api = String(o.api);
        if (o.shop) cfg.shop = String(o.shop);
        if (o.handle) cfg.handle = String(o.handle).slice(0, 255);
        if (o.surface) cfg.surface = o.surface;
        if (o.shopifyProductId && /^\d{1,20}$/.test(String(o.shopifyProductId))) cfg.spid = String(o.shopifyProductId);
      }
      if (bound) return;
      bound = true;
      setInterval(flush, 10000);
      document.addEventListener('visibilitychange', function () { if (document.visibilityState === 'hidden') flush(); }, { passive: true });
      window.addEventListener('pagehide', flush, { passive: true });
    } catch (e) {}
  }

  window.TryonCollect = {
    init: init, consent: consent, whenKnown: whenKnown,
    onConsent: function (fn) { listeners.push(fn); },
    // Preferences consent from the store page: may the shopper's answers outlast this visit?
    prefs: function () { return st.prefs; },
    onPrefs: function (fn) { prefListeners.push(fn); },
    session: function (s) { try { return session(s); } catch (e) { return {}; } },
    event: event, point: point, clicks: clicks, flush: flush, bodyInputs: bodyInputs,
    // s: the new session's id. Its consent state is the one session() just sent; if the store
    // page has answered since, the upgrade goes now.
    setSession: function (s) { if (!s) return; sid = String(s); if (!(sid in sessionState)) sessionState[sid] = lastCreatedTri; upgradeSession(); },
    postUp: postUp, parentOrigin: parentOrigin,
    suppress: function () { off = true; pts = []; },
    suppressed: function () { return off; },
    vid: vid
  };
})();
