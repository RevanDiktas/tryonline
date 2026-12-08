// Payload checks against docs/plans/2026-12-05_PIPELINE_CONTRACTS.md (sections 0, 1 and 5).
// Each returns a list of problems; [] = matches the contract.
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const VID = /^[A-Za-z0-9_-]{8,64}$/;
const DIGITS = /^\d+$/;

function keys(obj, allowed, where, out) {
  for (const k of Object.keys(obj || {})) if (!allowed.includes(k)) out.push(`${where}: unexpected key "${k}"`);
}
const is = (cond, msg, out) => { if (!cond) out.push(msg); };

export const COUNT_KINDS = ['pdp_view', 'widget_shown', 'widget_opened', 'size_shown', 'cart_ok', 'cart_fail'];
export function storeBeacon(c) {
  const b = c.body || {}, out = [];
  is(/^text\/plain/.test(c.ct), 'store-beacon: content-type ' + c.ct, out);
  if (b.t === 'n') {   // count without consent: no identifier of any kind
    keys(b, ['t', 'shop', 'k', 'product_id'], 'store-beacon n', out);
    is(COUNT_KINDS.includes(b.k), 'store-beacon n: k ' + b.k, out);
    is(DIGITS.test(b.product_id || ''), 'store-beacon n: product_id', out);
    return out;
  }
  keys(b, ['t', 'shop', 'vid', 'product_id', 'sid', 'variant_id', 'size'], 'store-beacon', out);
  is(['visit', 'used', 'cart_ok', 'cart_fail'].includes(b.t), 'store-beacon: t ' + b.t, out);
  is(VID.test(b.vid || ''), 'store-beacon: vid', out);
  is(DIGITS.test(b.product_id || ''), 'store-beacon: product_id not numeric ' + b.product_id, out);
  if (b.sid !== undefined) is(UUID.test(b.sid), 'store-beacon: sid', out);
  if (b.variant_id !== undefined) is(DIGITS.test(b.variant_id), 'store-beacon: variant_id', out);
  if (b.t === 'used' || b.t === 'visit') is(b.variant_id === undefined && b.size === undefined, 'store-beacon: cart fields on ' + b.t, out);
  return out;
}

export function consent(c) {
  const b = c.body || {}, out = [];
  is(/^text\/plain/.test(c.ct), 'consent: content-type', out);
  keys(b, ['shop', 'vid', 'analytics', 'marketing', 'preferences', 'sale_of_data', 'region'], 'consent', out);
  is(typeof b.shop === 'string' && b.shop, 'consent: shop', out);
  is(VID.test(b.vid || ''), 'consent: vid', out);
  is(typeof b.analytics === 'boolean', 'consent: analytics', out);
  for (const k of ['marketing', 'preferences', 'sale_of_data']) if (k in b) is(typeof b[k] === 'boolean', 'consent: ' + k, out);
  return out;
}

const KINDS = ['click', 'tap', 'hover', 'scroll', 'dwell', 'rotate', 'zoom', 'open', 'close', 'size_chart_view'];
export function interactions(c) {
  const b = c.body || {}, out = [];
  is(/^text\/plain/.test(c.ct), 'interactions: content-type ' + c.ct, out);
  is(c.size <= 32 * 1024, 'interactions: over 32 KB', out);
  keys(b, ['shop', 'sid', 'vid', 'product_id', 'surface', 'points'], 'interactions', out);
  is(['pdp', 'size_finder', 'viewer', 'ar'].includes(b.surface), 'interactions: surface ' + b.surface, out);
  is(Array.isArray(b.points) && b.points.length >= 1 && b.points.length <= 200, 'interactions: points length', out);
  if (b.sid !== undefined) is(UUID.test(b.sid), 'interactions: sid', out);
  if (b.vid !== undefined) is(VID.test(b.vid), 'interactions: vid', out);
  for (const p of b.points || []) {
    keys(p, ['k', 'el', 'x', 'y', 'v', 't'], 'point', out);
    is(KINDS.includes(p.k), 'point: kind ' + p.k, out);
    for (const a of ['x', 'y']) if (a in p) is(typeof p[a] === 'number' && p[a] >= 0 && p[a] <= 1, 'point: ' + a + ' ' + p[a], out);
    is(('x' in p) === ('y' in p), 'point: x without y', out);
    if ('v' in p) is(typeof p.v === 'number' && isFinite(p.v), 'point: v', out);
    if ('t' in p) is(typeof p.t === 'number' && p.t >= 0, 'point: t', out);
  }
  return out;
}

const CTX = ['device_class', 'os', 'browser', 'viewport', 'connection_type', 'locale', 'timezone', 'local_hour', 'local_weekday', 'referrer_host', 'utm', 'is_returning', 'consent_analytics'];
export function session(c, { consented, noVid }) {
  const b = c.body || {}, out = [];
  keys(b, ['user_id', 'shop_domain', 'product_id', 'product_name', 'variant_id', 'brand_id', 'visitor_id', 'product_handle', 'shopify_product_id', 'source', 'context'], 'tryon-session', out);
  is(['size_finder', 'tryon', 'ar'].includes(b.source), 'tryon-session: source ' + b.source, out);
  is(DIGITS.test(b.shopify_product_id || ''), 'tryon-session: shopify_product_id', out);
  is(typeof b.product_handle === 'string' && b.product_handle, 'tryon-session: product_handle', out);
  const ctx = b.context || {};
  keys(ctx, CTX, 'context', out);
  if (consented) {
    if (noVid) is(b.visitor_id === undefined, 'tryon-session: visitor_id without storage', out);
    else is(VID.test(b.visitor_id || ''), 'tryon-session: visitor_id missing with consent', out);
    is(ctx.consent_analytics === true, 'context: consent_analytics', out);
    is(['mobile', 'tablet', 'desktop'].includes(ctx.device_class), 'context: device_class', out);
    is(/^\d+x\d+$/.test(ctx.viewport || ''), 'context: viewport', out);
    is(Number.isInteger(ctx.local_hour) && ctx.local_hour >= 0 && ctx.local_hour <= 23, 'context: local_hour', out);
    is(Number.isInteger(ctx.local_weekday) && ctx.local_weekday >= 0 && ctx.local_weekday <= 6, 'context: local_weekday', out);
    is(typeof ctx.is_returning === 'boolean', 'context: is_returning', out);
    is(typeof ctx.locale === 'string' && typeof ctx.timezone === 'string', 'context: locale/timezone', out);
    if (ctx.utm) keys(ctx.utm, ['source', 'medium', 'campaign', 'content', 'term'], 'utm', out);
  } else {
    // Tri-state: false only after an explicit refusal, null while unknown (no answer yet).
    is(b.visitor_id === undefined, 'tryon-session: visitor_id without consent', out);
    is(['{"consent_analytics":false}', '{"consent_analytics":null}'].includes(JSON.stringify(ctx)), 'context without consent: ' + JSON.stringify(ctx), out);
  }
  return out;
}

const TRACK_KEYS = ['event_type', 'user_id', 'session_id', 'brand_id', 'shop_domain', 'product_id', 'variant_id', 'country', 'city', 'preferred_fit', 'metadata', 'timestamp', 'visitor_id', 'product_handle'];
export function track(c, { consented }) {
  const b = c.body || {}, out = [];
  keys(b, TRACK_KEYS, 'track', out);
  is(!['cart_add_confirmed', 'cart_add_failed'].includes(b.event_type), 'track: dropped event ' + b.event_type, out);
  is(DIGITS.test((b.metadata || {}).shopify_product_id || ''), 'track: metadata.shopify_product_id ' + b.event_type, out);
  is(b.product_handle === b.product_id, 'track: product_handle', out);
  if (!consented) {
    is(b.visitor_id === undefined, 'track: visitor_id without consent', out);
    is(b.event_type !== 'quiz_answer', 'track: quiz_answer without consent', out);
  }
  return out;
}

export function sessionConsent(c) {
  const b = c.body || {}, out = [];
  is(/^application\/json/.test(c.ct), 'session-consent: content-type', out);
  keys(b, ['session_id', 'shop_domain', 'analytics', 'visitor_id'], 'session-consent', out);
  is(UUID.test(b.session_id || ''), 'session-consent: session_id', out);
  is(typeof b.shop_domain === 'string' && b.shop_domain, 'session-consent: shop_domain', out);
  is(typeof b.analytics === 'boolean', 'session-consent: analytics', out);
  if ('visitor_id' in b) is(b.analytics === true && VID.test(b.visitor_id), 'session-consent: visitor_id only with a yes', out);
  return out;
}

export function bodyInputs(c) {
  const b = c.body || {}, out = [];
  is(/^application\/json/.test(c.ct), 'body-inputs: content-type', out);
  keys(b, ['session_id', 'shop_domain', 'visitor_id', 'user_id', 'gender', 'height_cm', 'weight_kg', 'age_band', 'shape', 'fit_preference', 'estimate', 'source', 'consent_analytics'], 'body-inputs', out);
  is(UUID.test(b.session_id || ''), 'body-inputs: session_id', out);
  is(typeof b.shop_domain === 'string' && b.shop_domain, 'body-inputs: shop_domain', out);
  is(b.consent_analytics === true, 'body-inputs: consent_analytics', out);
  is(['quiz', 'passport', 'measure'].includes(b.source), 'body-inputs: source', out);
  if ('gender' in b) is(['female', 'male', 'other'].includes(b.gender), 'body-inputs: gender', out);
  if ('height_cm' in b) is(b.height_cm >= 120 && b.height_cm <= 230, 'body-inputs: height_cm', out);
  if ('weight_kg' in b) is(b.weight_kg >= 30 && b.weight_kg <= 250, 'body-inputs: weight_kg', out);
  if ('age_band' in b) is(['18-24', '25-34', '35-44', '45-54', '55-64', '65+'].includes(b.age_band), 'body-inputs: age_band ' + b.age_band, out);
  if (b.shape) { keys(b.shape, ['chest', 'belly', 'hips'], 'shape', out); for (const v of Object.values(b.shape)) is([-1, 0, 1].includes(v), 'shape value', out); }
  if ('fit_preference' in b) is(['tight', 'regular', 'loose'].includes(b.fit_preference), 'body-inputs: fit_preference', out);
  if (b.estimate) keys(b.estimate, ['chest_cm', 'waist_cm', 'hips_cm'], 'estimate', out);
  if ('visitor_id' in b) is(VID.test(b.visitor_id), 'body-inputs: visitor_id', out);
  return out;
}

export const CART_KEYS = ['_tryon_visitor_id', '_tryon_session_id', '_tryon_session_ids'];
export function cartUpdate(c) {
  const out = [];
  const a = (c.body || {}).attributes || {};
  keys(c.body, ['attributes'], 'cart/update', out);
  keys(a, CART_KEYS, 'cart/update attributes', out);
  if (a._tryon_session_id) is(UUID.test(a._tryon_session_id), 'cart: _tryon_session_id', out);
  if (a._tryon_session_ids) {
    const l = a._tryon_session_ids.split(',');
    is(l.length <= 10 && l.every((s) => UUID.test(s)), 'cart: _tryon_session_ids', out);
  }
  if (a._tryon_visitor_id) is(VID.test(a._tryon_visitor_id), 'cart: _tryon_visitor_id', out);
  return out;
}

/** Every recorded call checked against its contract. */
export function all(state, opts) {
  const out = [];
  for (const c of state.calls) {
    // The backend keeps user_id only when the widget token proves it.
    if (c.host === 'tryon' && c.body && c.body.user_id && /^\/api\/events\//.test(c.path) && !c.widgetToken) out.push(`${c.path}: user_id without X-Widget-Token`);
    // consented: a boolean, or a function of the call (consent changed mid-session)
    const consented = typeof opts.consented === 'function' ? opts.consented(c) : opts.consented;
    if (c.path === '/api/events/store-beacon') out.push(...storeBeacon(c));
    if (c.path === '/api/events/consent') out.push(...consent(c));
    if (c.path === '/api/events/interactions') out.push(...interactions(c));
    if (c.path === '/api/events/tryon-session') out.push(...session(c, { consented, noVid: opts.noVid }));
    if (c.path === '/api/events/track') out.push(...track(c, { consented }));
    if (c.path === '/api/events/body-inputs') out.push(...bodyInputs(c));
    if (c.path === '/api/events/session-consent') out.push(...sessionConsent(c));
    if (c.path === '/cart/update.js') out.push(...cartUpdate(c));
  }
  return [...new Set(out)];
}
