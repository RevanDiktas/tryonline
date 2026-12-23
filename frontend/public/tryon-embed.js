/*
  TryOn size finder for any store platform: Salesforce Commerce Cloud, custom or headless.
  The Shopify blocks (tryon-size.js) do the same job on Shopify; this file needs no Shopify.

  The store adds, once per page:
    <script src="https://tryon.global/tryon-embed.js" async></script>

  On a product page, where the size help should sit:
    <tryon-size shop-id="the-sting" product-identifier="436313-BLW.L"
                product-name="Gestreept oxford overhemd" brand="The Sting" locale="nl"
                product-img="https://…" country="NL" button="none"></tryon-size>
  button="none": the store shows its own button and calls TryOn.open(); otherwise the
  element shows a plain text button the store's CSS can style (.tryon-size__btn).

  And tells us the product, the same way it would for any size widget:
    window._tryon = {
      id: '436313-BLW.L',                                   // = product-identifier
      variants: [{ id, sku, size, available, price, currencyCode?, color?, imageUrl? }],
      addToCart: function (variantId) { return Promise },   // reject when it fails
      onResult: function (result) {},                        // optional: { size, variantId, productId, score }
      onButtonShow: function (productId) {},                 // optional: the size help is ready
      sizeChart: [{ label: 'W30/31', waist: '84-87', hips: '96-99' }]  // optional: the store's chart,
                                                             // body cm per size; jeans sold as W/L need it
    };

  The store's cookie banner says what the shopper allowed (until then nothing is stored or sent
  that needs consent):
    TryOn.consent({ analytics: true | false | null, preferences: true | false });

  Events on document: 'tryon:result', 'tryon:added', 'tryon:add-failed' (detail = the result).
  The size card itself runs in an iframe from tryon.global and only talks to this page's origin.
*/
(function () {
  if (window.TryOn && window.TryOn.__embed) return;

  var SCRIPT = document.currentScript;
  var BASE = (function () {
    try { var u = new URL(SCRIPT && SCRIPT.src ? SCRIPT.src : 'https://tryon.global/tryon-embed.js'); return u.origin; } catch (e) { return 'https://tryon.global'; }
  })();
  var API = SCRIPT ? (SCRIPT.getAttribute('data-api') || '') : '';
  var VERSION = '2';
  var PROFILE_KEY = 'tryon_size_profile';
  var RESULT_KEY = 'tryon_size_results';

  var TEXT = {
    en: { find: 'Find my size', yours: 'Your size: ' },
    nl: { find: 'Wat is mijn maat?', yours: 'Mijn maat is ' },
    de: { find: 'Meine Größe finden', yours: 'Deine Größe: ' },
    fr: { find: 'Trouver ma taille', yours: 'Votre taille : ' }
  };

  var state = {
    consent: { analytics: null, preferences: false, known: false },
    iframe: null, ready: false, isOpen: false, wantOpen: false, el: null
  };

  // ---------------------------------------------------------------- storage
  // Past this visit only with preferences consent; otherwise for this visit only.
  function store() {
    try { return state.consent.preferences ? window.localStorage : window.sessionStorage; } catch (e) { return null; }
  }
  function get(k) {
    try { return window.sessionStorage.getItem(k) || (state.consent.preferences ? window.localStorage.getItem(k) : null); } catch (e) { return null; }
  }
  function set(k, v) {
    var s = store();
    try { if (s) s.setItem(k, v); } catch (e) {}
  }
  function readJson(k) { try { return JSON.parse(get(k) || 'null'); } catch (e) { return null; } }

  // ---------------------------------------------------------------- the product
  function product() { return window._tryon || {}; }
  function attr(name) { return state.el ? (state.el.getAttribute(name) || '') : ''; }
  function shopId() { return attr('shop-id'); }
  function productId() { return attr('product-identifier') || String(product().id || ''); }
  function locale() { var l = (attr('locale') || document.documentElement.lang || 'en').slice(0, 2).toLowerCase(); return TEXT[l] ? l : 'en'; }

  // One entry per size, in the store's order; a size is available when any of its variants is.
  function sizes() {
    var out = [], byKey = {};
    (product().variants || []).forEach(function (v) {
      var label = String(v.size || '').trim();
      var key = label.toLowerCase();
      if (!key) return;
      if (!byKey[key]) { byKey[key] = { label: label, available: false, variantId: v.id }; out.push(byKey[key]); }
      if (v.available) { byKey[key].available = true; byKey[key].variantId = v.id; }
    });
    return out;
  }
  function image() {
    var a = attr('product-img');
    if (a) return a;
    var v = (product().variants || []).filter(function (x) { return x.imageUrl; })[0];
    return v ? v.imageUrl : '';
  }

  // ---------------------------------------------------------------- the card (iframe)
  function post(type, payload) {
    if (!state.iframe || !state.iframe.contentWindow) return;
    try { state.iframe.contentWindow.postMessage(payload ? { type: type, payload: payload } : { type: type }, BASE); } catch (e) {}
  }
  function tellConsent() {
    if (!state.iframe || !state.iframe.contentWindow) return;
    var c = state.consent;
    var msg = { type: 'TRYON_CONSENT', analytics: c.analytics, preferences: !!c.preferences };
    if (c.analytics === true) msg.context = { referrer_host: (function () { try { return document.referrer ? new URL(document.referrer).hostname : ''; } catch (e) { return ''; } })() };
    try { state.iframe.contentWindow.postMessage(msg, BASE); } catch (e) {}
  }
  function sendProduct() {
    post('TRYON_SIZE_PRODUCT', {
      sizes: sizes().map(function (s) { return { label: s.label, available: s.available }; }),
      image: image(),
      hasTryon: false,
      sizeChart: Array.isArray(product().sizeChart) ? product().sizeChart : undefined,
      profile: readJson(PROFILE_KEY) || undefined
    });
  }
  function src() {
    var p = new URLSearchParams({
      shop: shopId(), product_id: productId(), product_name: attr('product-name'),
      brand_name: attr('brand'), product_image: image(), country: attr('country'),
      return_url: location.href, v: VERSION
    });
    if (API) p.set('api_url', API);
    return BASE + '/size-finder.html?' + p.toString();
  }
  function ensureFrame() {
    if (state.iframe) return;
    var f = document.createElement('iframe');
    f.title = TEXT[locale()].find;
    f.setAttribute('allowtransparency', 'true');
    f.style.cssText = 'display:none;position:fixed;inset:0;width:100%;height:100%;z-index:2147483000;border:none;background:transparent;';
    document.body.appendChild(f);   // on <body>, so position:fixed escapes any transformed parent
    f.src = src();
    state.iframe = f;
  }
  function show() {
    state.isOpen = true;
    state.iframe.style.display = 'block';
    document.documentElement.style.overflow = 'hidden';
    sendProduct();
    post('TRYON_SIZE_OPEN');
  }
  function hide(fromCard) {
    state.isOpen = false; state.wantOpen = false;
    if (state.iframe) state.iframe.style.display = 'none';
    document.documentElement.style.overflow = '';
    if (!fromCard) post('TRYON_SIZE_HIDE');
  }
  function open() {
    if (!state.el) return;
    ensureFrame();
    if (state.ready) show(); else state.wantOpen = true;
  }

  // ---------------------------------------------------------------- results and cart
  function fire(name, detail) { try { document.dispatchEvent(new CustomEvent(name, { detail: detail })); } catch (e) {} }
  function variantFor(size) {
    var want = String(size || '').toLowerCase().trim();
    var hit = null;
    sizes().forEach(function (s) { if (s.label.toLowerCase() === want) hit = s; });
    return hit;
  }
  function label(size) {
    var text = size ? TEXT[locale()].yours + String(size).toUpperCase() : TEXT[locale()].find;
    Array.prototype.forEach.call(document.querySelectorAll('tryon-size .tryon-size__btn'), function (b) { b.textContent = text; });
  }
  function onResult(p) {
    // The size to put forward on the page: in stock (the card's `buy`), else the best size.
    // `recommended` is the best size even when it is sold out.
    var size = p.buy || p.size;
    var s = variantFor(size);
    var r = { size: size, recommended: p.size, variantId: s ? s.variantId : null, available: s ? s.available : false, productId: productId(),
      score: (p.buy ? p.buy_score : p.score) || null };
    var all = readJson(RESULT_KEY) || {};
    all[shopId() + '|' + productId()] = { size: size, at: Date.now() };
    set(RESULT_KEY, JSON.stringify(all));
    label(size);
    try { if (typeof product().onResult === 'function') product().onResult(r); } catch (e) {}
    fire('tryon:result', r);
  }
  function addToCart(p) {
    var s = variantFor(p.size);
    var r = { size: p.size, variantId: s ? s.variantId : null, productId: productId() };
    if (!s || !s.available || typeof product().addToCart !== 'function') { fire('tryon:add-failed', r); return; }
    Promise.resolve()
      .then(function () { return product().addToCart(s.variantId); })
      .then(function () {
        fire('tryon:added', r);
        // The shopper may have picked another size than the one put forward: the page follows the bag.
        var known = (readJson(RESULT_KEY) || {})[shopId() + '|' + productId()];
        if (!known || known.size !== p.size) onResult({ size: p.size });
      }, function (err) { r.error = String(err && err.message || err || ''); fire('tryon:add-failed', r); });
  }

  window.addEventListener('message', function (e) {
    if (!state.iframe || e.source !== state.iframe.contentWindow || e.origin !== BASE || !e.data) return;
    var d = e.data;
    if (d.type === 'TRYON_SIZE_READY') {
      state.ready = true;
      tellConsent();   // consent first: the card collects nothing until told
      sendProduct();
      if (state.wantOpen || state.isOpen) { state.wantOpen = false; show(); }
    }
    if (d.type === 'TRYON_SIZE_CLOSE') hide(true);
    if (d.type === 'TRYON_SIZE_RESULT' && d.payload) onResult(d.payload);
    if (d.type === 'TRYON_SIZE_PROFILE' && d.payload && d.payload.profile) set(PROFILE_KEY, JSON.stringify(d.payload.profile));
    if (d.type === 'TRYON_SIZE_ADD_TO_CART' && d.payload) { hide(true); addToCart(d.payload); }
  });

  // ---------------------------------------------------------------- <tryon-size>
  function mount(el) {
    if (el.__tryon) return;
    el.__tryon = true;
    // A page can carry the element in several places (size modal, under the sizes); the first
    // one names the product, every one gets a button.
    var first = !state.el;
    if (first) state.el = el;
    if (el.getAttribute('button') !== 'none') {
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'tryon-size__btn';
      b.textContent = TEXT[locale()].find;
      b.addEventListener('click', open);
      el.appendChild(b);
    }
    var known = (readJson(RESULT_KEY) || {})[shopId() + '|' + productId()];
    if (known && known.size) label(known.size);
    if (!first) return;
    try { if (typeof product().onButtonShow === 'function') product().onButtonShow(productId()); } catch (e) {}
    fire('tryon:ready', { productId: productId(), size: known ? known.size : null });
    // A size found earlier for this product: hand it to the store again so its page shows it.
    if (known && known.size) {
      var s = variantFor(known.size);
      var r = { size: known.size, variantId: s ? s.variantId : null, available: s ? s.available : false, productId: productId(), score: null, remembered: true };
      try { if (typeof product().onResult === 'function') product().onResult(r); } catch (e) {}
      fire('tryon:result', r);
    }
  }
  if (window.customElements && !window.customElements.get('tryon-size')) {
    window.customElements.define('tryon-size', class extends HTMLElement {
      connectedCallback() { var self = this; setTimeout(function () { mount(self); }, 0); }
    });
  }

  window.TryOn = {
    __embed: true,
    open: open,
    close: function () { hide(false); },
    consent: function (c) {
      c = c || {};
      state.consent = { analytics: c.analytics === true ? true : c.analytics === false ? false : null, preferences: c.preferences === true, known: true };
      tellConsent();
    },
    lastSize: function () { var k = (readJson(RESULT_KEY) || {})[shopId() + '|' + productId()]; return k ? k.size : null; }
  };
})();
