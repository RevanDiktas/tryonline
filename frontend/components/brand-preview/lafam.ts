// La Fam's real figures, read from production on 8 Dec 2026, for the dev-only /brand/preview page.
// Not imported by any production route.
export const SIZES = ['XS', 'S', 'M', 'L', 'XL', 'XXL'] as const;
export type SizeMap = Partial<Record<(typeof SIZES)[number], number>>;

export const WINDOWS = [
  { id: '7d', label: '7 days', short: '7D' },
  { id: '1m', label: '30 days', short: '30D' },
  { id: '3m', label: '90 days', short: '90D' },
  { id: '6m', label: '6 months', short: '6M' },
  { id: '1y', label: '1 year', short: '1Y' },
] as const;
export type WindowId = (typeof WINDOWS)[number]['id'];

export const HEADLINE: Record<WindowId, { returns: number; orders: number; volume: number; units: number; sizeUses: number }> = {
  '7d': { returns: 6, orders: 140, volume: 15769, units: 191, sizeUses: 153 },
  '1m': { returns: 24, orders: 1217, volume: 116854, units: 1754, sizeUses: 1080 },
  '3m': { returns: 27, orders: 1869, volume: 189257, units: 2710, sizeUses: 2063 },
  '6m': { returns: 27, orders: 1869, volume: 189257, units: 2710, sizeUses: 2073 },
  '1y': { returns: 27, orders: 1869, volume: 189257, units: 2710, sizeUses: 2073 },
};
export const ORDERS_SINCE = '9 Oct 2026';

export const WEEKLY = [
  { wk: '5 Oct', orders: 141, eur: 19299, returns: 6, sizeUses: 387, note: 'orders from 9 Oct' },
  { wk: '12 Oct', orders: 138, eur: 13189, returns: 5, sizeUses: 126 },
  { wk: '19 Oct', orders: 145, eur: 15456, returns: 5, sizeUses: 130 },
  { wk: '26 Oct', orders: 83, eur: 8975, returns: 0, sizeUses: 88 },
  { wk: '2 Nov', orders: 146, eur: 15564, returns: 2, sizeUses: 216 },
  { wk: '9 Nov', orders: 261, eur: 32926, returns: 5, sizeUses: 284 },
  { wk: '16 Nov', orders: 111, eur: 13874, returns: 2, sizeUses: 124 },
  { wk: '23 Nov', orders: 672, eur: 51448, returns: 2, sizeUses: 481, note: 'Black Friday week' },
  { wk: '30 Nov', orders: 150, eur: 16618, returns: 0, sizeUses: 134 },
  { wk: '7 Dec', orders: 22, eur: 1908, returns: 0, sizeUses: 40, note: '2 days so far' },
];

export type Country = { name: string; orders: number; units: number; eur: number; returns: number; sizeUses: number; given?: SizeMap; bought?: SizeMap };
export const COUNTRIES: Country[] = [
  { name: 'Netherlands', orders: 689, units: 1041, eur: 69242, returns: 21, sizeUses: 889, given: { XS: 31, S: 101, M: 182, L: 282, XL: 173, XXL: 50 }, bought: { XS: 38, S: 126, M: 224, L: 144, XL: 63, XXL: 28 } },
  { name: 'France', orders: 320, units: 472, eur: 33673, returns: 1, sizeUses: 379, given: { XS: 20, S: 72, M: 105, L: 88, XL: 17, XXL: 14 }, bought: { XS: 25, S: 101, M: 104, L: 59, XL: 11, XXL: 7 } },
  { name: 'Germany', orders: 71, units: 113, eur: 8548, returns: 0, sizeUses: 138, given: { XS: 12, S: 31, M: 52, L: 23, XL: 13, XXL: 6 }, bought: { XS: 6, S: 18, M: 31, L: 11, XL: 9, XXL: 10 } },
  { name: 'United Kingdom', orders: 70, units: 101, eur: 8066, returns: 0, sizeUses: 78, given: { XS: 2, S: 7, M: 16, L: 26, XL: 9, XXL: 6 }, bought: { XS: 9, S: 19, M: 26, L: 11, XL: 2, XXL: 1 } },
  { name: 'Belgium', orders: 54, units: 88, eur: 6142, returns: 1, sizeUses: 52, given: { XS: 5, S: 6, M: 22, L: 9, XL: 1, XXL: 4 }, bought: { XS: 6, S: 11, M: 19, L: 11, XL: 5, XXL: 2 } },
  { name: 'Denmark', orders: 45, units: 61, eur: 4053, returns: 0, sizeUses: 67, given: { XS: 2, S: 13, M: 11, L: 21, XL: 14, XXL: 6 }, bought: { XS: 7, S: 9, M: 13, L: 2, XL: 2, XXL: 4 } },
  { name: 'Italy', orders: 39, units: 65, eur: 5230, returns: 0, sizeUses: 67, given: { XS: 6, S: 15, M: 26, L: 27, XL: 1, XXL: 1 }, bought: { XS: 4, S: 14, M: 11, L: 10, XL: 6, XXL: 1 } },
  { name: 'Spain', orders: 32, units: 49, eur: 3565, returns: 0, sizeUses: 76, given: { XS: 1, S: 19, M: 20, L: 18, XL: 6, XXL: 2 } },
  { name: 'Poland', orders: 32, units: 53, eur: 3934, returns: 0, sizeUses: 60, given: { XS: 1, S: 14, M: 9, L: 12, XL: 3, XXL: 4 } },
  { name: 'United States', orders: 30, units: 39, eur: 3030, returns: 0, sizeUses: 98, given: { XS: 8, S: 25, M: 16, L: 19, XL: 11, XXL: 6 } },
  { name: 'Switzerland', orders: 29, units: 41, eur: 2945, returns: 0, sizeUses: 48, given: { XS: 0, S: 17, M: 10, L: 11, XL: 1, XXL: 2 } },
  { name: 'Japan', orders: 9, units: 14, eur: 1009, returns: 0, sizeUses: 37, given: { XS: 5, S: 13, M: 16, L: 3, XL: 0, XXL: 0 } },
];
export const NO_COUNTRY_ORDERS = 395;
export const CITIES: [string, number][] = [['Amsterdam', 172], ['Paris', 63], ['Rotterdam', 39], ['Utrecht', 27], ['London', 25], ['Haarlem', 17], ['Groningen', 15], ['Berlin', 11]];

export const SIZES_BOUGHT: SizeMap = { XS: 144, S: 399, M: 598, L: 376, XL: 140, XXL: 62 };
export const FIT_ASKED = { Loose: 615, Regular: 1152, Slim: 117 };
export const FIT_SOLD = { Regular: 855, Slim: 161, Relaxed: 153, Oversized: 107, Boxy: 0, 'No fit tag': 1434 };
export const LOOSE_WEEKLY: [string, number, number][] = [
  ['5 Oct', 111, 309], ['12 Oct', 49, 127], ['19 Oct', 37, 111], ['26 Oct', 38, 78], ['2 Nov', 67, 208],
  ['9 Nov', 95, 286], ['16 Nov', 32, 107], ['23 Nov', 149, 494], ['30 Nov', 31, 122],
];
export const FUNNEL = [
  { step: 'Opened the size button', n: 2161 },
  { step: 'Got a size', n: 1991 },
  { step: 'Added to cart', n: 147 },
  { step: 'Bought, traced to a visit', n: 104 },
];
export const LINKED = { items: 104, matched: 87, returned: 2, otherItems: 2586, otherReturned: 25 };
export const CATEGORIES = [
  { name: 'Tops', units: 1507 }, { name: 'Accessories', units: 895 }, { name: 'Uncategorised', units: 154 },
  { name: 'Bottoms', units: 78 }, { name: 'Outerwear', units: 62 }, { name: 'Knitwear', units: 14 },
];

export type Garment = { title: string; category: string; fit: string | null; sizes: number; price: number; units: number; returns: number; eur: number; has3d?: boolean };
export const GARMENTS: Garment[] = [
  { title: 'striped wsaewtf longsleeve green on green', category: 'Tops', fit: 'Regular', sizes: 6, price: 79, units: 248, returns: 4, eur: 18790 },
  { title: 'checkered brown cap', category: 'Accessories', fit: null, sizes: 0, price: 59, units: 187, returns: 3, eur: 10030 },
  { title: 'Polka dot cap brown/pink', category: 'Accessories', fit: null, sizes: 0, price: 59, units: 178, returns: 0, eur: 9867 },
  { title: 'striped wsaewtf longsleeve white/blue', category: 'Tops', fit: 'Regular', sizes: 6, price: 79, units: 161, returns: 3, eur: 12533 },
  { title: 'STRIPED LA FAM LONGSLEEVE pink/yellow', category: 'Tops', fit: 'Regular', sizes: 6, price: 79, units: 123, returns: 2, eur: 9132 },
  { title: 'Knit striped hoodie pink', category: 'Tops', fit: null, sizes: 6, price: 109, units: 114, returns: 2, eur: 11670 },
  { title: 'wsaewtf slogan tee blue/red', category: 'Tops', fit: 'Slim', sizes: 6, price: 59, units: 112, returns: 0, eur: 6157 },
  { title: 'knit striped hoodie baby blue/purple', category: 'Tops', fit: null, sizes: 6, price: 109, units: 103, returns: 0, eur: 11050 },
  { title: 'knit striped hoodie green/burgundy', category: 'Tops', fit: null, sizes: 6, price: 109, units: 88, returns: 0, eur: 9112 },
  { title: 'striped wsaewtf longsleeve blue on blue', category: 'Tops', fit: 'Regular', sizes: 6, price: 79, units: 75, returns: 0, eur: 5835 },
  { title: 'Just be rico chain', category: 'Accessories', fit: null, sizes: 0, price: 65, units: 67, returns: 0, eur: 3140 },
  { title: 'Colored striped logo cap', category: 'Accessories', fit: null, sizes: 0, price: 59, units: 66, returns: 0, eur: 3226 },
  { title: 'Polka dot cap black/grey', category: 'Accessories', fit: null, sizes: 0, price: 59, units: 63, returns: 0, eur: 3531 },
  { title: 'Checkered F denim red', category: 'Bottoms', fit: 'Relaxed', sizes: 6, price: 139, units: 58, returns: 2, eur: 7220 },
];
export const CATALOGUE = { products: 190, noFitTag: 136, sizeCharts: 0, in3d: 44 };

export const share = (m: SizeMap = {}) => {
  const t = SIZES.reduce((a, s) => a + (m[s] ?? 0), 0);
  return { total: t, pct: Object.fromEntries(SIZES.map((s) => [s, t ? (m[s] ?? 0) / t : 0])) as Record<string, number> };
};
export const topSize = (m: SizeMap = {}) => SIZES.reduce((b, s) => ((m[s] ?? 0) > (m[b] ?? 0) ? s : b), 'M' as (typeof SIZES)[number]);
export const GIVEN_ALL: SizeMap = SIZES.reduce((acc, s) => ({ ...acc, [s]: COUNTRIES.reduce((a, c) => a + (c.given?.[s] ?? 0), 0) }), {} as SizeMap);

// ---- consumer behaviour (analytics_events, Europe/Amsterdam time)
// [isoDow 1=Mon..7=Sun, hour, size-button opens]
export const HEAT: [number, number, number][] = [[1,1,8],[4,13,17],[1,11,38],[1,5,3],[3,0,12],[2,18,29],[6,11,15],[6,6,2],[4,3,1],[2,0,8],[3,10,14],[2,5,2],[5,16,14],[1,21,18],[5,9,5],[6,21,9],[7,23,29],[1,4,2],[1,10,19],[4,19,24],[3,2,2],[2,8,7],[6,1,7],[4,22,21],[5,19,16],[3,1,4],[3,11,13],[7,22,21],[2,22,18],[5,14,7],[1,15,9],[3,14,18],[5,6,7],[2,10,10],[2,7,1],[2,17,12],[1,3,3],[4,6,3],[7,5,1],[6,20,6],[1,23,14],[7,0,14],[7,1,6],[4,5,1],[7,20,32],[4,12,20],[1,6,4],[5,8,9],[5,0,8],[2,11,24],[3,18,21],[7,10,8],[1,14,17],[6,14,40],[6,16,11],[5,15,21],[6,3,1],[2,23,29],[7,21,36],[6,0,20],[4,17,32],[4,18,15],[5,1,12],[4,16,13],[4,11,17],[3,16,6],[5,18,18],[5,13,17],[7,8,3],[3,22,27],[6,23,12],[6,12,19],[3,4,3],[5,2,9],[1,7,1],[1,20,9],[1,18,16],[7,13,18],[3,3,4],[2,19,80],[2,4,4],[1,17,14],[6,2,1],[6,9,8],[5,22,22],[7,7,2],[7,17,27],[2,12,21],[1,0,8],[1,19,10],[5,3,2],[3,7,4],[4,0,8],[4,8,5],[5,4,4],[3,9,23],[3,17,22],[2,21,13],[4,23,17],[3,21,10],[1,2,7],[1,16,17],[1,22,24],[7,16,16],[1,8,2],[3,15,25],[1,9,13],[2,2,5],[7,11,15],[4,10,11],[2,14,24],[6,13,18],[7,15,20],[5,10,12],[1,12,16],[4,20,23],[3,12,16],[6,15,5],[5,20,15],[5,5,4],[6,10,12],[5,23,13],[3,20,7],[2,1,3],[5,7,6],[5,17,11],[7,14,13],[3,13,13],[5,12,12],[5,11,26],[6,5,2],[4,21,7],[2,9,5],[4,15,20],[3,6,3],[6,4,6],[7,18,35],[4,1,3],[6,19,4],[6,8,8],[2,16,16],[6,17,13],[2,20,48],[5,21,17],[7,19,48],[2,15,12],[2,13,17],[3,23,15],[6,22,6],[7,4,7],[1,13,21],[4,14,12],[7,3,2],[7,12,11],[6,18,15],[4,9,1],[4,7,1],[6,7,3],[4,4,5],[3,5,8],[3,19,22],[7,9,8],[3,8,10]];
export const BUY_HOURS = [56,32,22,13,6,6,13,19,33,60,89,164,211,276,292,261,273,308,271,153,118,117,133,115];
// size the button gave was sold out, so it offered the next size
export const SOLD_OUT: SizeMap = { XS: 21, S: 50, M: 113, L: 57, XL: 19, XXL: 29 };
export const SOLD_OUT_TOTAL = 304; // incl. 15 numeric sizes
export const OVERRIDES = 132; // shopper picked another size than the one given
export const QUIZ_STEPS = [
  { step: 'Start', n: 1429 }, { step: 'Height', n: 1187 }, { step: 'Age', n: 1168 }, { step: 'Body', n: 1177 }, { step: 'Fit', n: 1172 }, { step: 'Done', n: 1306 },
];
export const CONFIDENCE = [{ b: 'Under 40', n: 5 }, { b: '40–60', n: 593 }, { b: '60–80', n: 736 }, { b: '80–100', n: 537 }];
export const BRACKETED = { orders: 28, of: 3041 };
export const PASSPORT_CLICKS = 252;
export const MEASURED = { measured: 79, estimate: 1805 };
export const AVG_ITEM_EUR = 189257 / 2710;
