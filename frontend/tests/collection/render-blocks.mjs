// Renders the real theme app blocks (shopify_app/extensions/tryon-widget/blocks/*.liquid) with
// liquidjs and a fake product, so the tests run the block's own markup and inline script.
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const DEPS = process.env.COLLECTION_DEPS || '/Volumes/SanDisk/.cache/collection-test-deps';
const require = createRequire(path.join(DEPS, 'package.json'));
const { Liquid } = require('liquidjs');
export const BLOCKS = path.resolve(here, '../../../shopify_app/extensions/tryon-widget/blocks');
export const ASSET_BASE = 'https://shop.test/cdn/shop/t/1/assets/';

export const PRODUCT = (() => {
  const sizes = ['S', 'M', 'L', 'XL'];
  const variants = sizes.map((s, i) => ({
    id: 41000000000001 + i, title: 'Black / ' + s, option1: 'Black', option2: s, options: ['Black', s],
    available: s !== 'XL', price: 4900, featured_image: null,
  }));
  return {
    id: 7712345678901, handle: 'miss-b-t-shirt-black', title: 'Miss B T-shirt Black', type: 'T-Shirt',
    url: '/products/miss-b-t-shirt-black', price: 4900, featured_image: 'tee.jpg', options: ['Color', 'Size'],
    options_with_values: [{ name: 'Color', values: ['Black'] }, { name: 'Size', values: sizes }],
    variants, selected_or_first_available_variant: variants[0], 'gift_card?': false,
  };
})();

function engine() {
  const e = new Liquid({ strictFilters: true });
  e.registerFilter('asset_url', (n) => ASSET_BASE + n);
  e.registerFilter('image_url', () => 'https://shop.test/cdn/shop/files/tee.jpg?width=400');
  e.registerFilter('money_without_currency', (v) => (Number(v) / 100).toFixed(2));
  return e;
}

export function renderBlock(file, settings = {}) {
  let src = readFileSync(path.join(BLOCKS, file), 'utf8');
  const schema = JSON.parse(src.match(/{%\s*schema\s*%}([\s\S]*?){%\s*endschema\s*%}/)[1]);
  src = src.replace(/{%\s*schema\s*%}[\s\S]*?{%\s*endschema\s*%}/, '');
  const defaults = {};
  for (const s of schema.settings) if (s.id) defaults[s.id] = s.default ?? '';
  const ctx = {
    template: { name: 'product' }, product: PRODUCT, customer: null,
    shop: { permanent_domain: 'test-store.myshopify.com', name: 'Test Store', url: 'https://shop.test' },
    localization: { country: { iso_code: 'NL' } },
    block: { id: file.replace(/\W/g, '').slice(0, 12), shopify_attributes: '', settings: { ...defaults, ...settings } },
  };
  return engine().parseAndRenderSync(src, ctx);
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  for (const f of ['tryon-button.liquid', 'find-my-size.liquid']) {
    const html = renderBlock(f);
    console.log(f, html.length, (html.match(/shopify_product_id=\d+|"shopifyProductId": \d+|data-product="\d+"/g) || []).join(' | '));
  }
}
