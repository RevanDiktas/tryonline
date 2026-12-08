'use client';

import React, { useEffect, useMemo, useState } from 'react';
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { IntelligenceAction, IntelligenceProduct, IntelligenceSegment, IntelligenceSizeCurve } from '@/lib/api';
import type { IntelligenceSource } from './source';
import { EmptyRow, ErrorRow, FONT, LoadingRow, pct, type Palette } from './kit';
import { int } from './copy';

type Load<T> = { state: 'loading' } | { state: 'error'; message: string } | { state: 'ready'; data: T };

const SIZE_ORDER = ['XXS', 'XS', 'S', 'M', 'L', 'XL', 'XXL', '2XL', '3XL', 'XXXL'];
function sizeSort(a: string, b: string) {
  const na = Number(a), nb = Number(b);
  if (Number.isFinite(na) && Number.isFinite(nb)) return na - nb;
  const ia = SIZE_ORDER.indexOf(a.toUpperCase()), ib = SIZE_ORDER.indexOf(b.toUpperCase());
  if (ia !== -1 && ib !== -1) return ia - ib;
  return a.localeCompare(b);
}

type Series = { key: string; label: string; short: string };
type Row = { size: string } & Record<string, number | string | null>;

/** Grouped bars of shares by size, a legend in bar order, and the same numbers as a table. */
function ShareBars({ C, rows, series, mobile, extraCol, footnote }: {
  C: Palette; rows: Row[]; series: Series[]; mobile: boolean;
  extraCol?: { label: string; short: string; cell: (r: Row) => React.ReactNode };
  footnote?: string;
}) {
  const colorOf = (i: number) => C.series[i % C.series.length];
  const tip = {
    contentStyle: { background: C.ink, border: 'none', borderRadius: 0, padding: '8px 12px', fontFamily: FONT, fontSize: 12 },
    labelStyle: { color: C.bg, fontWeight: 600, marginBottom: 2 },
    itemStyle: { color: C.bg, padding: 0 },
    cursor: { fill: C.grid },
    formatter: (v: unknown) => pct(typeof v === 'number' ? v : null),
    labelFormatter: (l: unknown) => `Size ${String(l)}`,
  };
  const cell: React.CSSProperties = { padding: mobile ? '7px 5px' : '7px 8px', textAlign: 'right', fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' };
  return (
    <div style={{ border: `1px solid ${C.line}`, background: C.surface, padding: mobile ? '14px 8px 10px' : '18px 18px 12px', minWidth: 0 }}>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px 16px', fontFamily: FONT, fontSize: 12.5, color: C.ink, margin: '0 4px 12px' }}>
        {series.map((s, i) => (
          <span key={s.key} style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            <span aria-hidden style={{ width: 10, height: 10, background: colorOf(i) }} />{s.label}
          </span>
        ))}
      </div>
      <div style={{ width: '100%', height: mobile ? 210 : 240 }}>
        <ResponsiveContainer>
          <BarChart data={rows} margin={{ top: 4, right: 4, bottom: 0, left: mobile ? -6 : -8 }} barGap={2} barCategoryGap={mobile ? '18%' : '24%'}>
            <CartesianGrid vertical={false} stroke={C.grid} />
            <XAxis dataKey="size" tickLine={false} axisLine={{ stroke: C.line }} tick={{ fontSize: 12, fill: C.tick, fontFamily: FONT }} />
            <YAxis tickLine={false} axisLine={false} width={44} tick={{ fontSize: 11, fill: C.tick, fontFamily: FONT }}
              tickFormatter={(v: number) => `${Math.round(v * 100)}%`} />
            <Tooltip {...tip} />
            {series.map((s, i) => (
              <Bar key={s.key} dataKey={s.key} name={s.label} fill={colorOf(i)} radius={[3, 3, 0, 0]} maxBarSize={28} isAnimationActive={false} />
            ))}
          </BarChart>
        </ResponsiveContainer>
      </div>
      <div style={{ overflowX: 'auto', marginTop: 8 }}>
        <table style={{ width: '100%', borderCollapse: 'collapse', fontFamily: FONT, fontSize: 12.5, color: C.ink }}>
          <thead>
            <tr style={{ color: C.mute, borderBottom: `1px solid ${C.line}` }}>
              <th style={{ ...cell, textAlign: 'left', fontWeight: 600 }}>Size</th>
              {series.map((s) => <th key={s.key} style={{ ...cell, fontWeight: 600 }}>{mobile ? s.short : s.label}</th>)}
              {extraCol && <th style={{ ...cell, fontWeight: 600 }}>{mobile ? extraCol.short : extraCol.label}</th>}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.size} style={{ borderBottom: `1px solid ${C.line}` }}>
                <td style={{ ...cell, textAlign: 'left', fontWeight: 600 }}>{r.size}</td>
                {series.map((s) => <td key={s.key} style={cell}>{pct(r[s.key] as number | null)}</td>)}
                {extraCol && <td style={cell}>{extraCol.cell(r)}</td>}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {footnote && <p style={{ fontFamily: FONT, fontSize: 12, color: C.mute, margin: '10px 4px 0', lineHeight: 1.5 }}>{footnote}</p>}
    </div>
  );
}

// ------------------------------------------------------------------ size curve (GET /size-curve)

const CURVE_SERIES: Series[] = [
  { key: 'demand', label: 'Shoppers it fits', short: 'Fits' },
  { key: 'sold', label: 'Sold', short: 'Sold' },
  { key: 'stocked', label: 'In stock', short: 'Stock' },
  { key: 'next', label: 'Suggested next run', short: 'Next run' },
];
const BASIS_WORDS: Record<string, string> = {
  body_inputs: 'size checks',
  corrected_sales: 'kept sales, with size returns moved to the size that was needed',
};

export function SizeCurveChart({ C, curve, mobile }: { C: Palette; curve: IntelligenceSizeCurve; mobile: boolean }) {
  const rows = useMemo(() => {
    const sizes = [...(curve.sizes ?? [])].sort((a, b) => sizeSort(a.size, b.size));
    const stockTotal = sizes.reduce((s, r) => s + (r.stock ?? 0), 0);
    return sizes.map((r) => ({
      size: r.size,
      demand: r.demand_share,
      sold: r.sold_share,
      stocked: stockTotal > 0 && r.stock != null ? r.stock / stockTotal : null,
      next: r.recommended_buy_share,
      returned: r.return_rate,
      sizeReturned: r.size_return_rate,
    }));
  }, [curve]);
  const series = CURVE_SERIES.filter((s) => rows.some((r) => r[s.key as keyof typeof r] != null));
  if (!rows.length || !series.length) {
    return <EmptyRow C={C} text="Not enough size checks or orders on this product yet to draw its size curve." />;
  }
  const hasReturns = rows.some((r) => r.returned != null);
  const basis = curve.basis ? BASIS_WORDS[curve.basis] ?? curve.basis : null;
  return (
    <ShareBars
      C={C} rows={rows as Row[]} series={series} mobile={mobile}
      extraCol={hasReturns ? {
        label: 'Returned (size reasons)', short: 'Returned',
        cell: (r) => <>{pct(r.returned as number | null)}{!mobile && r.sizeReturned != null && <span style={{ color: C.mute }}> ({pct(r.sizeReturned as number)})</span>}</>,
      } : undefined}
      footnote={`Each column adds up to 100% across sizes.${curve.n > 0 ? ` From ${int(curve.n)} ${basis ?? 'records'}.` : ''}`}
    />
  );
}

function useSizeCurve(source: IntelligenceSource, productId: string | null) {
  const [s, setS] = useState<Load<IntelligenceSizeCurve> | null>(null);
  useEffect(() => {
    if (!productId) { setS(null); return; }
    let cancelled = false;
    setS({ state: 'loading' });
    source.getSizeCurve(productId)
      .then((data) => { if (!cancelled) setS({ state: 'ready', data }); })
      .catch((e) => { if (!cancelled) setS({ state: 'error', message: e instanceof Error ? e.message : 'Request failed' }); });
    return () => { cancelled = true; };
  }, [source, productId]);
  return s;
}

// ------------------------------------------------------------------ shopper groups (GET /segments)

/** Shares, whatever the scale sent. */
function asShares(obj: Record<string, number> | null | undefined): [string, number][] {
  const entries = Object.entries(obj ?? {}).filter(([, v]) => typeof v === 'number' && v > 0);
  const total = entries.reduce((s, [, v]) => s + v, 0);
  return total > 0 ? entries.map(([k, v]) => [k, v / total] as [string, number]) : [];
}

const STYLE_GROUP_WORDS: Record<string, string> = { colour_family: 'colours', pattern: 'patterns', category: 'items', fit: 'fits' };

export function SegmentCard({ C, seg }: { C: Palette; seg: IntelligenceSegment }) {
  const mix = asShares(seg.size_mix).sort((a, b) => sizeSort(a[0], b[0]));
  const styles = Object.entries(seg.top_styles ?? {})
    .map(([group, vals]) => [group, Object.entries(vals ?? {}).sort((a, b) => b[1] - a[1]).slice(0, 3).map(([k]) => k)] as const)
    .filter(([, vals]) => vals.length > 0);
  return (
    <div style={{ border: `1px solid ${C.line}`, background: C.surface, padding: '18px 18px', display: 'grid', gap: 12, alignContent: 'start' }}>
      <div>
        <div style={{ fontFamily: FONT, fontSize: 17, fontWeight: 700, color: C.ink, lineHeight: 1.3 }}>{seg.label}</div>
        <div style={{ fontFamily: FONT, fontSize: 13, color: C.mute, marginTop: 4 }}>{pct(seg.share)} of your shoppers</div>
      </div>
      {mix.length > 0 && (
        <div>
          <div style={{ display: 'flex', height: 10, gap: 2 }} aria-hidden>
            {mix.map(([s, v], i) => <span key={s} style={{ flex: v, background: C.ink, opacity: 1 - (i % 3) * 0.3 }} />)}
          </div>
          <div style={{ fontFamily: FONT, fontSize: 12.5, color: C.ink, marginTop: 6, fontVariantNumeric: 'tabular-nums' }}>
            Buys {mix.map(([s, v]) => `${s} ${pct(v)}`).join(' · ')}
          </div>
        </div>
      )}
      <div style={{ fontFamily: FONT, fontSize: 13, color: C.ink }}>
        {seg.return_rate != null ? <>Sends back <b>{pct(seg.return_rate)}</b> of what they buy</> : <span style={{ color: C.mute }}>Returns not measured yet</span>}
      </div>
      {styles.map(([group, vals]) => (
        <div key={group} style={{ fontFamily: FONT, fontSize: 13, color: C.mute, lineHeight: 1.5 }}>
          Favourite {STYLE_GROUP_WORDS[group] ?? group.replace(/_/g, ' ')}: <span style={{ color: C.ink }}>{vals.join(', ')}</span>
        </div>
      ))}
    </div>
  );
}

function useSegments(source: IntelligenceSource) {
  const [s, setS] = useState<Load<IntelligenceSegment[]>>({ state: 'loading' });
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let cancelled = false;
    setS({ state: 'loading' });
    source.getSegments()
      .then((data) => { if (!cancelled) setS({ state: 'ready', data }); })
      .catch((e) => { if (!cancelled) setS({ state: 'error', message: e instanceof Error ? e.message : 'Request failed' }); });
    return () => { cancelled = true; };
  }, [source, tick]);
  return { s, retry: () => setTick((t) => t + 1) };
}

// ------------------------------------------------------------------ evidence inside an action

const numOr = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? v : null);

/** adjust_size_curve: the payload's own current vs suggested split (works for regions too). */
function CurveShift({ C, action, mobile }: { C: Palette; action: IntelligenceAction; mobile: boolean }) {
  const cur = action.payload.current ?? {}, next = action.payload.curve ?? {};
  const sizes = Array.from(new Set([...Object.keys(cur), ...Object.keys(next)])).sort(sizeSort);
  if (!sizes.length) return null;
  const rows = sizes.map((s) => ({ size: s, now: numOr(cur[s]), next: numOr(next[s]) }));
  return (
    <ShareBars C={C} rows={rows} mobile={mobile}
      series={[{ key: 'now', label: 'Your size mix now', short: 'Now' }, { key: 'next', label: 'Suggested for the next order', short: 'Suggested' }]}
      footnote="Each column adds up to 100% across sizes." />
  );
}

/** fix_size_chart: the chart change, size by size. */
function ChartChanges({ C, action }: { C: Palette; action: IntelligenceAction }) {
  const changes = Array.isArray(action.payload.changes) ? (action.payload.changes as { size: string; field: string; from_cm: number; to_cm: number }[]) : [];
  if (!changes.length) return null;
  const cell: React.CSSProperties = { padding: '7px 8px', textAlign: 'right', fontVariantNumeric: 'tabular-nums' };
  return (
    <div style={{ border: `1px solid ${C.line}`, background: C.surface, padding: '12px 10px', overflowX: 'auto' }}>
      <table style={{ width: '100%', borderCollapse: 'collapse', fontFamily: FONT, fontSize: 13, color: C.ink }}>
        <thead>
          <tr style={{ color: C.mute, borderBottom: `1px solid ${C.line}` }}>
            <th style={{ ...cell, textAlign: 'left', fontWeight: 600 }}>Size</th>
            <th style={{ ...cell, fontWeight: 600 }}>{(changes[0].field || 'measurement').replace(/_/g, ' ')} now</th>
            <th style={{ ...cell, fontWeight: 600 }}>New</th>
          </tr>
        </thead>
        <tbody>
          {changes.map((ch) => (
            <tr key={ch.size} style={{ borderBottom: `1px solid ${C.line}` }}>
              <td style={{ ...cell, textAlign: 'left', fontWeight: 600 }}>{ch.size}</td>
              <td style={cell}>{ch.from_cm} cm</td>
              <td style={{ ...cell, fontWeight: 600 }}>{ch.to_cm} cm</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const PRODUCT_CURVE_TYPES = new Set(['add_fit_note', 'restock_size', 'fix_size_chart', 'review_product']);

export function ActionEvidence({ C, action, source, mobile }: {
  C: Palette; action: IntelligenceAction; source: IntelligenceSource; mobile: boolean;
}) {
  const pid = typeof action.payload?.product_id === 'string' && action.payload.product_id ? action.payload.product_id : null;
  const curve = useSizeCurve(source, PRODUCT_CURVE_TYPES.has(action.action_type) ? pid : null);
  const parts: React.ReactNode[] = [];
  if (action.action_type === 'adjust_size_curve') parts.push(<CurveShift key="shift" C={C} action={action} mobile={mobile} />);
  if (action.action_type === 'fix_size_chart') parts.push(<ChartChanges key="chart" C={C} action={action} />);
  if (curve?.state === 'loading') parts.push(<LoadingRow key="cl" C={C} text="Loading this product's sizes…" />);
  if (curve?.state === 'ready') parts.push(<SizeCurveChart key="curve" C={C} curve={curve.data} mobile={mobile} />);
  if (!parts.length) return null;
  return <>{parts}</>;
}

// ------------------------------------------------------------------ explore tab

export function Explore({ C, source, mobile }: { C: Palette; source: IntelligenceSource; mobile: boolean }) {
  const [products, setProducts] = useState<Load<IntelligenceProduct[]>>({ state: 'loading' });
  const [pid, setPid] = useState<string | null>(null);
  const curve = useSizeCurve(source, pid);
  const { s: segs, retry } = useSegments(source);

  useEffect(() => {
    let cancelled = false;
    source.listProducts()
      .then((data) => { if (cancelled) return; setProducts({ state: 'ready', data }); setPid((p) => p ?? data[0]?.product_id ?? null); })
      .catch((e) => { if (!cancelled) setProducts({ state: 'error', message: e instanceof Error ? e.message : 'Request failed' }); });
    return () => { cancelled = true; };
  }, [source]);

  const h3: React.CSSProperties = { fontFamily: FONT, fontSize: 20, fontWeight: 700, letterSpacing: '-0.015em', margin: '0 0 6px', color: C.ink };
  const sub: React.CSSProperties = { fontFamily: FONT, fontSize: 14, color: C.mute, margin: '0 0 16px', lineHeight: 1.5, maxWidth: 680 };

  return (
    <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1fr)', gap: 40 }}>
      <div>
        <h3 style={h3}>Size curves by product</h3>
        <p style={sub}>Which sizes shoppers need, against what sold and what you stock.</p>
        {products.state === 'loading' && <LoadingRow C={C} text="Loading products…" />}
        {products.state === 'error' && <ErrorRow C={C} text="Products could not be loaded." />}
        {products.state === 'ready' && products.data.length === 0 && (
          <EmptyRow C={C} text="No product has size checks or orders yet." />
        )}
        {products.state === 'ready' && products.data.length > 0 && (
          <>
            <select
              value={pid ?? ''}
              onChange={(e) => setPid(e.target.value)}
              aria-label="Product"
              style={{
                fontFamily: FONT, fontSize: 15, padding: '10px 12px', marginBottom: 14, maxWidth: '100%', minWidth: mobile ? '100%' : 360,
                background: C.surface, color: C.ink, border: `1px solid ${C.lineStrong}`, borderRadius: 0,
              }}
            >
              {products.data.map((p) => (
                <option key={p.product_id} value={p.product_id}>
                  {p.title || p.product_id} ({int(p.n_size_checks)} size checks, {int(p.n_orders)} orders)
                </option>
              ))}
            </select>
            {curve?.state === 'loading' && <LoadingRow C={C} text="Loading the size curve…" />}
            {curve?.state === 'error' && <EmptyRow C={C} text="No size curve for this product yet: it needs more size checks or orders." />}
            {curve?.state === 'ready' && <SizeCurveChart C={C} curve={curve.data} mobile={mobile} />}
          </>
        )}
      </div>
      <div>
        <h3 style={h3}>Your shoppers by fit</h3>
        <p style={sub}>Groups of shoppers who wear similar sizes, from the size finder.</p>
        {segs.state === 'loading' && <LoadingRow C={C} text="Loading shopper groups…" />}
        {segs.state === 'error' && <ErrorRow C={C} text="Shopper groups could not be loaded." onRetry={retry} />}
        {segs.state === 'ready' && segs.data.length === 0 && (
          <EmptyRow C={C} text="Not enough shoppers have used the size finder yet to group them by fit." />
        )}
        {segs.state === 'ready' && segs.data.length > 0 && (
          <div style={{ display: 'grid', gridTemplateColumns: mobile ? '1fr' : 'repeat(auto-fill, minmax(280px, 1fr))', gap: 12 }}>
            {[...segs.data].sort((a, b) => b.share - a.share).map((seg) => <SegmentCard key={seg.id} C={C} seg={seg} />)}
          </div>
        )}
      </div>
    </div>
  );
}
