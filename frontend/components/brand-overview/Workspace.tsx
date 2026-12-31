'use client';
/* eslint-disable @typescript-eslint/no-explicit-any -- Recharts 3 formatter callback types */

// The brand workspace: Ask TryOn on the left, live numbers on the right. Used by /brand (behind the
// brand login, GET /api/intelligence/dashboard + POST /api/intelligence/chat) and by the dev-only
// /brand/preview (through its local proxies). No boxed panels: whitespace, type and the odd hairline.

import dynamic from 'next/dynamic';
import Link from 'next/link';
import { useMemo, useRef, useState, useEffect, useCallback, type ReactNode } from 'react';
import {
  ResponsiveContainer, BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, Legend, LabelList, Cell, AreaChart, Area,
} from 'recharts';

const RegionalSizeGlobe = dynamic(() => import('@/components/analytics/RegionalSizeGlobe'), { ssr: false });

export const SIZES = ['XS', 'S', 'M', 'L', 'XL', 'XXL'] as const;
export type SizeMap = Partial<Record<(typeof SIZES)[number], number>>;
export const share = (m: SizeMap = {}) => {
  const t = SIZES.reduce((a, s) => a + (m[s] ?? 0), 0);
  return { total: t, pct: Object.fromEntries(SIZES.map((s) => [s, t ? (m[s] ?? 0) / t : 0])) as Record<string, number> };
};
export const topSize = (m: SizeMap = {}) => SIZES.reduce((b, s) => ((m[s] ?? 0) > (m[b] ?? 0) ? s : b), 'M' as (typeof SIZES)[number]);

const COLORS = { tryon: '#0ea5e9', purchase: '#22c55e', atc: '#f59e0b', recommended: '#6366f1', purchased: '#ec4899', warn: '#f59e0b' };
const COLORS_DARK = { tryon: '#38bdf8', purchase: '#4ade80', atc: '#fbbf24', recommended: '#818cf8', purchased: '#f472b6', warn: '#fbbf24' };
const tt = (dark: boolean) => ({
  contentStyle: { background: dark ? '#111' : '#fff', border: `1px solid ${dark ? 'rgba(255,255,255,0.1)' : 'rgba(0,0,0,0.08)'}`, borderRadius: 10, fontSize: 11, padding: '6px 10px' },
  itemStyle: { color: dark ? '#fff' : '#000' },
  labelStyle: { color: dark ? 'rgba(255,255,255,0.5)' : 'rgba(0,0,0,0.5)', fontSize: 10 },
  cursor: { fill: dark ? 'rgba(255,255,255,0.04)' : 'rgba(0,0,0,0.03)' },
});
const grid = (dark: boolean) => (dark ? 'rgba(255,255,255,0.05)' : 'rgba(0,0,0,0.06)');
const tick = (dark: boolean) => ({ fontSize: 10, fontWeight: 500, fill: dark ? 'rgba(255,255,255,0.4)' : 'rgba(0,0,0,0.4)' });
const legendStyle = (dark: boolean) => ({ fontSize: 10, color: dark ? 'rgba(255,255,255,0.45)' : 'rgba(0,0,0,0.45)' });
const valStyle = (dark: boolean) => ({ fontSize: 10, fontWeight: 600, fill: dark ? 'rgba(255,255,255,0.75)' : 'rgba(0,0,0,0.7)' });

const fmt = (n: number) => Math.round(n).toLocaleString('en-GB');
const eur = (n: number) => `€${fmt(n)}`;
const pc = (a: number, b: number) => (b ? `${Math.round((100 * a) / b)}%` : '–');
const compact = (n: number) => (n >= 10000 ? `${Math.round(n / 1000)}k` : fmt(n));
const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const EUROPE: [number, number] = [50, 8];

function styles(dark: boolean) {
  return {
    label: dark ? 'text-white/45' : 'text-black/45',
    soft: dark ? 'text-white/60' : 'text-black/60',
    line: dark ? 'border-white/[0.07]' : 'border-black/[0.07]',
    hover: dark ? 'hover:bg-white/[0.04]' : 'hover:bg-black/[0.03]',
    track: dark ? 'bg-white/10' : 'bg-black/[0.07]',
    chip: (on: boolean) => `text-[11px] px-2.5 py-1 rounded-full transition-colors ${on ? (dark ? 'bg-white text-black' : 'bg-black text-white') : dark ? 'text-white/55 hover:text-white' : 'text-black/50 hover:text-black'}`,
  };
}

/** A section: a heading and its content. No box. */
function Section({ dark, title, note, right, children, className = '' }: { dark: boolean; title: string; note?: ReactNode; right?: ReactNode; children: ReactNode; className?: string }) {
  const s = styles(dark);
  return (
    <section className={className}>
      <div className="flex items-end justify-between gap-3 mb-4">
        <div>
          <h2 className="text-[15px] font-semibold tracking-tight">{title}</h2>
          {note && <div className={`text-[12px] mt-0.5 ${s.label}`}>{note}</div>}
        </div>
        {right}
      </div>
      {children}
    </section>
  );
}

// ---------------------------------------------------------------- data
export type GeoRow = { city?: string; country: string; lat: number; lon: number; sessions: number; orders: number; items: number; revenue_eur?: number; items_returned?: number; sizes: Record<string, number>; given?: SizeMap; bought?: SizeMap };
type Totals = { orders: number; items: number; revenue_eur: number; items_returned: number; size_button_uses: number; avg_order_eur: number; return_rate_pct: number };
export type Catalogue = { products: number; products_without_fit: number; garments: number; garments_with_measurements: number; garments_in_3d: number; size_charts: number };
export type Dash = {
  range: { start: string; end: string; days: number; granularity: 'day' | 'week'; orders_recorded_since: string | null; previous: { start: string; end: string; has_orders: boolean } };
  totals: Totals; previous: Totals;
  series: { date: string; orders: number; items: number; revenue_eur: number; items_returned: number; size_button_uses: number }[];
  countries: GeoRow[]; cities: GeoRow[]; unplaced: Record<string, number>;
  sizes: { given: SizeMap; bought: SizeMap };
  sold_out: { total: number; by_size: SizeMap; avg_item_eur: number; demand_upper_eur: number };
  fit: { asked: Record<string, number>; sold: Record<string, number>; loose_asked_pct: number; loose_sold_pct: number };
  heat: [number, number, number][]; buy_hours: number[];
  recommendation: { traced: number; same_size: number };
  products: { title: string; items: number; revenue_eur: number; items_returned: number; fit: string | null; category: string | null; best_size: string | null }[];
  gaps: { returns_without_reason: number; products_without_fit: number; order_lines_without_country: number };
  catalogue?: Catalogue | null;
  returns?: Returns;
  today?: DayView; yesterday?: DayView;
};
export type Returns = {
  items_returned: number; return_rate_pct: number;
  size_button: { items: number; returned: number; rate_pct: number | null };
  others: { items: number; returned: number; rate_pct: number | null };
  avoided: number; expected_without_button: number; method: string;
  orders_from: string | null; orders_to: string | null; maturity_days: number;
  co2_kg: number | null; co2_kg_per_return: number | null; co2_source: string | null;
};
type DayView = Totals & { date: string; returns: Returns };

export type Range = { kind: 'preset'; days: number; label: string } | { kind: 'custom'; start: string; end: string };
const PRESETS = [{ days: 7, label: '7D' }, { days: 30, label: '30D' }, { days: 90, label: '90D' }, { days: 182, label: '6M' }, { days: 365, label: '1Y' }];
const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const fromIso = (s: string) => { const [y, m, d] = s.slice(0, 10).split('-').map(Number); return new Date(y, m - 1, d); };
const dayLabel = (s: string) => { const d = fromIso(s); return `${d.getDate()} ${MONTHS[d.getMonth()]}`; };
const longDay = (d: Date) => `${d.getDate()} ${MONTHS[d.getMonth()]} ${d.getFullYear()}`;
const rangeWords = (r: Range) => (r.kind === 'preset' ? `last ${({ 7: '7 days', 30: '30 days', 90: '90 days', 182: '6 months', 365: 'year' } as Record<number, string>)[r.days]}` : `${dayLabel(r.start)} – ${dayLabel(r.end)}`);

/** What the workspace needs from the server: the numbers for a date range, and a chat answer. */
export type WorkspaceApi = {
  dashboard: (q: { days?: number; start?: string; end?: string }) => Promise<Dash>;
  chat: (body: { question: string; history: { role: string; text: string }[] }) => Promise<{ text?: string; charts?: ChartSpec[]; focus?: string | null }>;
};

export const DEFAULT_RANGE: Range = { kind: 'preset', days: 30, label: '30D' };

export function useDashboard(range: Range, api: WorkspaceApi | null, reloadKey = 0) {
  const [data, setData] = useState<Dash | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!api) { setLoading(false); return; }
    const q = range.kind === 'preset' ? { days: range.days } : { start: range.start, end: range.end };
    let live = true;
    setLoading(true);
    api.dashboard(q)
      .then((j) => { if (live) { setData(j); setError(null); } })
      .catch((e) => { if (live) setError(e instanceof Error && e.message ? e.message : 'Could not load the numbers.'); })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [range, api, reloadKey]);
  return { data, loading, error };
}

// ---------------------------------------------------------------- date range: presets + calendar
function MonthGrid({ dark, month, from, to, hover, onPick, onHover, max }: { dark: boolean; month: Date; from: Date | null; to: Date | null; hover: Date | null; onPick: (d: Date) => void; onHover: (d: Date | null) => void; max: Date }) {
  const s = styles(dark);
  const first = new Date(month.getFullYear(), month.getMonth(), 1);
  const lead = (first.getDay() + 6) % 7;
  const n = new Date(month.getFullYear(), month.getMonth() + 1, 0).getDate();
  const end = to ?? (from && hover && hover >= from ? hover : null);
  const cells: (Date | null)[] = [...Array(lead).fill(null), ...Array.from({ length: n }, (_, i) => new Date(month.getFullYear(), month.getMonth(), i + 1))];
  return (
    <div className="w-[224px]">
      <div className="text-[12px] font-semibold text-center mb-2">{MONTHS[month.getMonth()]} {month.getFullYear()}</div>
      <div className="grid grid-cols-7 gap-y-0.5">
        {['M', 'T', 'W', 'T', 'F', 'S', 'S'].map((d, i) => <div key={i} className={`text-[10px] text-center ${s.label}`}>{d}</div>)}
        {cells.map((d, i) => {
          if (!d) return <div key={i} />;
          const off = d > max;
          const isEdge = (from && +d === +from) || (end && +d === +end);
          const inside = from && end && d > from && d < end;
          return (
            <button key={i} disabled={off} onClick={() => onPick(d)} onMouseEnter={() => onHover(d)}
              className={`h-8 text-[12px] tabular-nums transition-colors disabled:opacity-25 ${isEdge ? (dark ? 'bg-white text-black rounded-full' : 'bg-black text-white rounded-full') : inside ? (dark ? 'bg-white/10' : 'bg-black/[0.06]') : `rounded-full ${s.hover}`}`}>
              {d.getDate()}
            </button>
          );
        })}
      </div>
    </div>
  );
}

export function RangePicker({ dark, range, onChange, since }: { dark: boolean; range: Range; onChange: (r: Range) => void; since: string | null }) {
  const s = styles(dark);
  const [open, setOpen] = useState(false);
  const today = useMemo(() => { const t = new Date(); return new Date(t.getFullYear(), t.getMonth(), t.getDate()); }, []);
  const [month, setMonth] = useState(() => new Date(today.getFullYear(), today.getMonth() - 1, 1));
  const [from, setFrom] = useState<Date | null>(null);
  const [to, setTo] = useState<Date | null>(null);
  const [hover, setHover] = useState<Date | null>(null);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false);
    window.addEventListener('mousedown', close); window.addEventListener('keydown', esc);
    return () => { window.removeEventListener('mousedown', close); window.removeEventListener('keydown', esc); };
  }, [open]);
  const openCal = () => {
    if (range.kind === 'custom') { setFrom(fromIso(range.start)); setTo(fromIso(range.end)); setMonth(new Date(fromIso(range.end).getFullYear(), fromIso(range.end).getMonth() - 1, 1)); }
    else { setFrom(null); setTo(null); }
    setOpen((o) => !o);
  };
  const pick = (d: Date) => {
    if (!from || to) { setFrom(d); setTo(null); return; }
    if (d < from) { setFrom(d); return; }
    setTo(d);
  };
  const apply = () => { if (from) { onChange({ kind: 'custom', start: iso(from), end: iso(to ?? from) }); setOpen(false); } };
  const quick: [string, () => [Date, Date]][] = [
    ['This month', () => [new Date(today.getFullYear(), today.getMonth(), 1), today]],
    ['Last month', () => [new Date(today.getFullYear(), today.getMonth() - 1, 1), new Date(today.getFullYear(), today.getMonth(), 0)]],
    ['Black Friday week', () => [new Date(2026, 10, 23), new Date(2026, 10, 29)]],
    ...(since ? [['Since orders started', () => [fromIso(since), today]] as [string, () => [Date, Date]]] : []),
  ];
  const label = range.kind === 'custom'
    ? (range.start === range.end ? longDay(fromIso(range.start)) : `${dayLabel(range.start)} – ${longDay(fromIso(range.end))}`)
    : 'Pick dates';
  return (
    <div ref={box} className="relative flex items-center gap-0.5">
      {PRESETS.map((p) => (
        <button key={p.days} onClick={() => onChange({ kind: 'preset', days: p.days, label: p.label })} className={s.chip(range.kind === 'preset' && range.days === p.days)}>{p.label}</button>
      ))}
      <button onClick={openCal} className={`${s.chip(range.kind === 'custom')} flex items-center gap-1.5`}>
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><rect x="3" y="5" width="18" height="16" rx="2" /><path d="M3 10h18M8 3v4M16 3v4" /></svg>
        {label}
      </button>
      {open && (
        <div className={`absolute right-0 top-9 z-40 rounded-2xl p-4 shadow-2xl ${dark ? 'bg-[#111] ring-1 ring-white/10' : 'bg-white ring-1 ring-black/[0.06]'}`}>
          <div className="flex gap-5">
            <div className="flex flex-col gap-0.5 pr-4 min-w-[140px]">
              {quick.map(([l, f]) => (
                <button key={l} onClick={() => { const [a, b] = f(); setFrom(a); setTo(b); setMonth(new Date(b.getFullYear(), b.getMonth() - 1, 1)); }} className={`text-left text-[12px] px-2 py-1.5 rounded-lg ${s.hover}`}>{l}</button>
              ))}
            </div>
            <div>
              <div className="flex items-center justify-between mb-1">
                <button onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() - 1, 1))} className={`w-7 h-7 rounded-full ${s.hover}`} aria-label="Previous month">‹</button>
                <button onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() + 1, 1))} className={`w-7 h-7 rounded-full ${s.hover}`} aria-label="Next month">›</button>
              </div>
              <div className="flex gap-6" onMouseLeave={() => setHover(null)}>
                <MonthGrid dark={dark} month={month} from={from} to={to} hover={hover} onPick={pick} onHover={setHover} max={today} />
                <MonthGrid dark={dark} month={new Date(month.getFullYear(), month.getMonth() + 1, 1)} from={from} to={to} hover={hover} onPick={pick} onHover={setHover} max={today} />
              </div>
              <div className="flex items-center justify-between mt-3">
                <span className={`text-[12px] ${s.label}`}>{from ? `${longDay(from)}${to && +to !== +from ? ` – ${longDay(to)}` : to ? '' : ' – pick an end date'}` : 'Pick a start date'}</span>
                <button disabled={!from} onClick={apply} className={`text-[12px] px-4 py-1.5 rounded-full disabled:opacity-30 ${dark ? 'bg-white text-black' : 'bg-black text-white'}`}>Apply</button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- charts
function SizeGap({ dark, given, bought, height = 200 }: { dark: boolean; given?: SizeMap; bought?: SizeMap; height?: number }) {
  const c = dark ? COLORS_DARK : COLORS;
  const g = share(given), b = share(bought);
  const data = SIZES.map((sz) => ({ size: sz, given: Math.round(g.pct[sz] * 100), bought: Math.round(b.pct[sz] * 100), gn: given?.[sz] ?? 0, bn: bought?.[sz] ?? 0 }));
  return (
    <div style={{ height }} className="w-full min-w-0">
      <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 400, height }}>
        <BarChart data={data} margin={{ top: 16, right: 4, left: -18, bottom: 0 }} barGap={2}>
          <CartesianGrid stroke={grid(dark)} vertical={false} />
          <XAxis dataKey="size" tick={{ ...tick(dark), fontSize: 11, fontWeight: 600 }} axisLine={false} tickLine={false} />
          <YAxis tick={tick(dark)} axisLine={false} tickLine={false} unit="%" />
          <Tooltip {...tt(dark)} formatter={(v: any, n: any, p: any) => [`${v}% (${fmt(n === 'Shoppers’ size' ? p.payload?.gn ?? 0 : p.payload?.bn ?? 0)})`, n]} />
          <Legend wrapperStyle={legendStyle(dark)} iconType="circle" iconSize={8} />
          {given && <Bar dataKey="given" name="Shoppers’ size" fill={c.recommended} radius={[4, 4, 0, 0]} isAnimationActive={false}><LabelList dataKey="given" position="top" formatter={(v: any) => (v >= 15 ? `${v}%` : '')} style={{ fontSize: 9, fill: tick(dark).fill }} /></Bar>}
          {bought && <Bar dataKey="bought" name="Size bought" fill={c.purchased} radius={[4, 4, 0, 0]} isAnimationActive={false}><LabelList dataKey="bought" position="top" formatter={(v: any) => (v >= 15 ? `${v}%` : '')} style={{ fontSize: 9, fill: tick(dark).fill }} /></Bar>}
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

function HBars({ dark, rows, color, height, fmtV = fmt, onClick, selected, labelW = 118 }: { dark: boolean; rows: { name: string; v: number }[]; color: string; height?: number; fmtV?: (n: number) => string; onClick?: (n: string) => void; selected?: string | null; labelW?: number }) {
  const h = height ?? rows.length * 28 + 8;
  return (
    <div style={{ height: h }} className="w-full min-w-0">
      <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 400, height: h }}>
        <BarChart data={rows} layout="vertical" margin={{ top: 0, right: 52, left: 0, bottom: 0 }} barCategoryGap={6}>
          <XAxis type="number" hide />
          <YAxis type="category" dataKey="name" width={labelW} tick={{ ...tick(dark), fontSize: 11, fill: dark ? 'rgba(255,255,255,0.75)' : 'rgba(0,0,0,0.75)' }} axisLine={false} tickLine={false} />
          <Tooltip {...tt(dark)} formatter={(v: any) => [fmtV(v), '']} />
          <Bar dataKey="v" radius={[0, 4, 4, 0]} isAnimationActive={false} onClick={(d: any) => onClick && d.name && onClick(d.name)} style={{ cursor: onClick ? 'pointer' : undefined }}>
            {rows.map((r) => <Cell key={r.name} fill={color} fillOpacity={selected && selected !== r.name ? 0.3 : 1} />)}
            <LabelList dataKey="v" position="right" formatter={(v: any) => fmtV(v)} style={valStyle(dark)} />
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

function ColBars({ dark, rows, color, fmtV, height = 160, labelEvery }: { dark: boolean; rows: { name: string; v: number }[]; color: string; fmtV: (n: number) => string; height?: number; labelEvery?: number }) {
  const max = Math.max(0, ...rows.map((r) => r.v));
  return (
    <div style={{ height }} className="w-full min-w-0">
      <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 360, height }}>
        <BarChart data={rows} margin={{ top: 16, right: 4, left: -14, bottom: 0 }} barCategoryGap={rows.length > 40 ? 1 : 3}>
          <CartesianGrid stroke={grid(dark)} vertical={false} />
          <XAxis dataKey="name" tick={tick(dark)} axisLine={false} tickLine={false} interval={labelEvery ?? 'preserveStartEnd'} minTickGap={8} />
          <YAxis tick={tick(dark)} axisLine={false} tickLine={false} allowDecimals={false} tickFormatter={(v) => compact(v)} />
          <Tooltip {...tt(dark)} formatter={(v: any) => [fmtV(v), '']} />
          <Bar dataKey="v" radius={[3, 3, 0, 0]} isAnimationActive={false}>
            {rows.map((r) => <Cell key={r.name} fill={color} fillOpacity={r.v === max ? 1 : 0.6} />)}
            <LabelList dataKey="v" position="top" formatter={(v: any) => (v === max && v > 0 ? fmtV(v) : '')} style={valStyle(dark)} />
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

function Spark({ values, color, height = 34 }: { values: number[]; color: string; height?: number }) {
  const data = values.map((v, i) => ({ i, v }));
  return (
    <div style={{ height }} className="w-full">
      <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 160, height }}>
        <AreaChart data={data} margin={{ top: 2, right: 0, left: 0, bottom: 0 }}>
          <Area type="monotone" dataKey="v" stroke={color} strokeWidth={1.5} fill={color} fillOpacity={0.1} isAnimationActive={false} />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}

function Heatmap({ dark, heat }: { dark: boolean; heat: [number, number, number][] }) {
  const c = dark ? COLORS_DARK : COLORS;
  const s = styles(dark);
  const m = new Map(heat.map(([d, h, n]) => [`${d}-${h}`, n]));
  const max = Math.max(1, ...heat.map((x) => x[2]));
  const [hover, setHover] = useState<string | null>(null);
  return (
    <div>
      <div className="grid gap-[3px]" style={{ gridTemplateColumns: '34px repeat(24, minmax(0, 1fr))' }}>
        {DAYS.map((d, di) => (
          <div key={d} className="contents">
            <div className={`text-[10px] ${s.label} self-center`}>{d}</div>
            {Array.from({ length: 24 }, (_, h) => {
              const n = m.get(`${di}-${h}`) ?? 0;
              return (
                <div key={h} onMouseEnter={() => setHover(`${d} ${String(h).padStart(2, '0')}:00 · ${n} size checks`)} onMouseLeave={() => setHover(null)}
                  className="aspect-square rounded-[3px]" style={{ background: n ? c.tryon : (dark ? 'rgba(255,255,255,0.04)' : 'rgba(0,0,0,0.04)'), opacity: n ? 0.15 + 0.85 * Math.sqrt(n / max) : 1 }} />
              );
            })}
          </div>
        ))}
        <div />
        {Array.from({ length: 24 }, (_, h) => <div key={h} className={`text-[9px] text-center ${s.label}`}>{h % 6 === 0 ? `${h}h` : ''}</div>)}
      </div>
      <div className={`text-[11px] mt-2 h-4 ${s.label}`}>{hover ?? 'Hover a square · Amsterdam time'}</div>
    </div>
  );
}

function Strip({ vals, sizes, color }: { vals: number[]; sizes: readonly string[]; color: string }) {
  const total = vals.reduce((a, b) => a + b, 0) || 1;
  return (
    <div className="flex h-9 rounded-lg overflow-hidden gap-[2px]">
      {vals.map((v, i) => v > 0 && (
        <div key={i} className="flex items-center justify-center text-[11px] font-semibold text-white" style={{ width: `${(100 * v) / total}%`, background: color, opacity: 0.35 + (0.65 * (i + 1)) / sizes.length }} title={`${sizes[i]}: ${v}`}>
          {(100 * v) / total >= 6 ? `${sizes[i]} ${v}` : ''}
        </div>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------- chat answers, drawn on the right
type ChartSpec =
  | { type: 'sizes'; title: string; given: SizeMap; bought: SizeMap }
  | { type: 'hbars' | 'bars' | 'columns'; title: string; unit: 'count' | 'eur'; rows: { name: string; v: number }[] }
  | { type: 'split'; title: string; sizes: string[]; make: number[]; sold: number[] };
export type Reply = { text: string; charts: ChartSpec[]; focus?: string | null; error?: boolean };
type Turn = { me?: string; a?: Reply; pending?: boolean };
type Shown = { q: string; a: Reply } | null;

function AnswerChart({ dark, spec }: { dark: boolean; spec: ChartSpec }) {
  const s = styles(dark);
  const c = dark ? COLORS_DARK : COLORS;
  let body: ReactNode;
  if (spec.type === 'sizes') body = <SizeGap dark={dark} given={spec.given} bought={spec.bought} height={260} />;
  else if (spec.type === 'split') body = (
    <div className="flex flex-col gap-3 pt-2">
      <div><div className={`text-[11px] mb-1 ${s.label}`}>Make</div><Strip vals={spec.make} sizes={spec.sizes} color={c.recommended} /></div>
      <div><div className={`text-[11px] mb-1 ${s.label}`}>If you followed what sold</div><Strip vals={spec.sold} sizes={spec.sizes} color={c.purchased} /></div>
    </div>
  );
  else {
    const fmtV = spec.unit === 'eur' ? eur : fmt;
    if (spec.type === 'columns') body = <ColBars dark={dark} rows={spec.rows} color={c.tryon} fmtV={fmtV} height={240} />;
    else {
      const rows = spec.rows.slice(0, 12).map((r) => ({ name: r.name.length > 34 ? `${r.name.slice(0, 33)}…` : r.name, v: r.v }));
      body = <HBars dark={dark} rows={rows} color={c.tryon} fmtV={fmtV} labelW={Math.min(230, Math.max(44, Math.max(...rows.map((r) => r.name.length)) * 6.6))} />;
    }
  }
  return <div className="min-w-0"><div className={`text-[12px] font-medium mb-2 ${s.soft}`}>{spec.title}</div>{body}</div>;
}

function AnswerStage({ dark, shown, onClose }: { dark: boolean; shown: NonNullable<Shown>; onClose: () => void }) {
  const s = styles(dark);
  return (
    <div className={`pb-10 mb-10 border-b ${s.line}`}>
      <div className="flex items-start justify-between gap-4 mb-5">
        <div>
          <div className={`text-[12px] ${s.label}`}>You asked</div>
          <h1 className="text-xl font-semibold tracking-tight mt-0.5">{shown.q}</h1>
        </div>
        <button onClick={onClose} className={`text-[12px] px-3 py-1.5 rounded-full ${s.hover} ${s.soft}`}>Back to overview ×</button>
      </div>
      <div className={`grid gap-10 ${shown.a.charts.length > 1 ? 'xl:grid-cols-2' : ''}`}>
        {shown.a.charts.map((c, i) => <AnswerChart key={i} dark={dark} spec={c} />)}
      </div>
    </div>
  );
}

const STARTERS = [
  { q: 'What sizes are people in the Netherlands?', short: 'Sizes in the Netherlands' },
  { q: 'Are people asking for boxy or oversized fits?', short: 'Boxy or oversized?' },
  { q: 'How much did sold-out sizes cost me?', short: 'Cost of sold-out sizes' },
  { q: 'I want to make 200 longsleeves. Which sizes?', short: 'Plan a production run' },
  { q: 'When do my shoppers shop?', short: 'When they shop' },
  { q: 'What are my best sellers this month?', short: 'Best sellers this month' },
  { q: 'What gets returned?', short: 'Returns' },
  { q: 'Why did my sales spike?', short: 'Why sales spiked' },
];

function Rich({ text }: { text: string }) {
  return (
    <>
      {text.split(/\n{2,}/).map((para, i) => (
        <p key={i}>{para.split(/(\*\*[^*]+\*\*)/g).map((seg, j) => (seg.startsWith('**') && seg.endsWith('**') ? <b key={j}>{seg.slice(2, -2)}</b> : <span key={j}>{seg}</span>))}</p>
      ))}
    </>
  );
}

function Chat({ dark, onAnswer, shownQ, api }: { dark: boolean; onAnswer: (q: string, a: Reply) => void; shownQ: string | null; api: WorkspaceApi }) {
  const s = styles(dark);
  const [log, setLog] = useState<Turn[]>([]);
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView({ behavior: 'smooth', block: 'end' }); }, [log]);
  const ask = async (q: string) => {
    if (busy || !q.trim()) return;
    const history = log.flatMap((t) => (t.me ? [{ role: 'user', text: t.me }] : t.a && !t.a.error ? [{ role: 'assistant', text: t.a.text }] : []));
    setLog((l) => [...l, { me: q }, { pending: true }]);
    setBusy(true);
    let a: Reply;
    try {
      const j = await api.chat({ question: q, history });
      a = { text: j.text || '', charts: j.charts || [], focus: j.focus };
    } catch (e) {
      a = { text: e instanceof Error && e.message ? e.message : 'Could not reach the assistant.', charts: [], error: true };
    }
    setLog((l) => [...l.slice(0, -1), { a }]);
    setBusy(false);
    if (!a.error) onAnswer(q, a);
  };
  const send = () => { const v = text.trim(); if (!v || busy) return; setText(''); ask(v); };
  const asked = new Set(log.filter((m) => m.me).map((m) => m.me));
  return (
    <div className="flex flex-col h-full min-h-0">
      <div className="flex items-center justify-between px-5 h-12 shrink-0">
        <span className="text-sm font-semibold">Ask TryOn</span>
        {log.length > 0 && !busy && <button onClick={() => setLog([])} className={`text-[11px] ${s.label} hover:underline`}>New chat</button>}
      </div>
      <div className="flex-1 overflow-y-auto min-h-0 px-5">
        {log.length === 0 ? (
          <div className="h-full flex flex-col justify-center gap-5 py-6">
            <h2 className="text-xl font-semibold tracking-tight">What do you want to know?</h2>
            <div className="flex flex-col">
              {STARTERS.slice(0, 5).map((a) => (
                <button key={a.q} onClick={() => ask(a.q)} className={`text-left py-2.5 text-[13px] border-b ${s.line} ${s.soft} hover:opacity-100 transition-colors ${dark ? 'hover:text-white' : 'hover:text-black'}`}>{a.q}</button>
              ))}
            </div>
          </div>
        ) : (
          <div className="flex flex-col gap-5 py-3">
            {log.map((m, i) => {
              if (m.me) return <div key={i} className={`self-end max-w-[85%] rounded-3xl px-4 py-2 text-[13px] ${dark ? 'bg-white/10' : 'bg-black/[0.06]'}`}>{m.me}</div>;
              if (m.pending) return <div key={i} className={`flex items-center gap-2 text-[12px] ${s.label}`}><span className="flex gap-1">{[0, 1, 2].map((d) => <span key={d} className={`w-1.5 h-1.5 rounded-full animate-bounce ${dark ? 'bg-white/50' : 'bg-black/40'}`} style={{ animationDelay: `${d * 120}ms` }} />)}</span>Reading your data</div>;
              const q = log[i - 1]?.me ?? '';
              const a = m.a!;
              return (
                <div key={i} className={`text-[13.5px] leading-relaxed flex flex-col gap-2 ${a.error ? s.label : ''}`}>
                  <Rich text={a.text} />
                  {a.charts.length > 0 && (
                    <button onClick={() => onAnswer(q, a)} className={`self-start text-[11px] flex items-center gap-1 ${shownQ === q ? (dark ? 'text-white' : 'text-black') : s.label} hover:underline`}>
                      {shownQ === q ? 'Shown on the right' : 'Show on the right'} →
                    </button>
                  )}
                </div>
              );
            })}
            <div ref={end} />
          </div>
        )}
      </div>
      <div className="px-4 pb-4 pt-2 shrink-0">
        {log.length > 0 && (
          <div className="flex gap-1.5 overflow-x-auto pb-2 -mx-1 px-1 [scrollbar-width:none]">
            {STARTERS.filter((a) => !asked.has(a.q)).map((a) => (
              <button key={a.q} disabled={busy} onClick={() => ask(a.q)} className={`shrink-0 text-[11px] px-3 py-1.5 rounded-full whitespace-nowrap disabled:opacity-40 ${dark ? 'bg-white/[0.06] text-white/70' : 'bg-black/[0.04] text-black/60'}`}>{a.short}</button>
            ))}
          </div>
        )}
        <form onSubmit={(e) => { e.preventDefault(); send(); }} className={`flex items-center gap-2 rounded-3xl pl-4 pr-1.5 py-1.5 ${dark ? 'bg-white/[0.07]' : 'bg-black/[0.045]'}`}>
          <input value={text} onChange={(e) => setText(e.target.value)} placeholder="Ask anything about your store" maxLength={1000} className={`flex-1 bg-transparent text-sm py-1.5 focus:outline-none ${dark ? 'placeholder:text-white/35' : 'placeholder:text-black/35'}`} />
          <button disabled={!text.trim() || busy} aria-label="Send" className={`w-8 h-8 rounded-full flex items-center justify-center transition-opacity disabled:opacity-25 ${dark ? 'bg-white text-black' : 'bg-black text-white'}`}>
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><path d="M12 19V5M5 12l7-7 7 7" /></svg>
          </button>
        </form>
        <p className={`text-[10px] mt-1.5 px-1 ${s.label}`}>Live from your store. Numbers come from fixed calculations.</p>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- overview
function Delta({ dark, now, before, show }: { dark: boolean; now: number; before: number; show: boolean }) {
  const s = styles(dark);
  if (!show || !before) return <span className={s.label}>no earlier data to compare</span>;
  const d = Math.round((100 * (now - before)) / before);
  return <span className={s.label}><span className={d > 0 ? 'text-emerald-500' : d < 0 ? 'text-rose-500' : ''}>{d > 0 ? '+' : ''}{d}%</span> vs the period before</span>;
}

type Fact = { value: string; label: string; detail: string; tone: 'good' | 'gap' };
function facts(d: Dash): Fact[] {
  const out: Fact[] = [];
  const t = d.totals;
  const top = d.products[0];
  if (top && t.revenue_eur) out.push({ tone: 'good', value: pc(top.revenue_eur, t.revenue_eur), label: `of revenue is one product`, detail: `${top.title}: ${eur(top.revenue_eur)} from ${fmt(top.items)} items.` });
  if (d.recommendation.traced) out.push({ tone: 'good', value: pc(d.recommendation.same_size, d.recommendation.traced), label: 'bought the size we gave', detail: `${d.recommendation.same_size} of ${d.recommendation.traced} purchases traced to a size check.` });
  const withOrders = d.series.filter((x) => x.orders > 0);
  if (withOrders.length > 3) {
    const avg = withOrders.reduce((a, x) => a + x.orders, 0) / withOrders.length;
    const peak = withOrders.reduce((a, x) => (x.orders > a.orders ? x : a));
    if (peak.orders > avg * 1.8) out.push({ tone: 'good', value: `${(peak.orders / avg).toFixed(1)}×`, label: `orders on your best ${d.range.granularity}`, detail: `${fmt(peak.orders)} orders ${d.range.granularity === 'week' ? 'in the week of' : 'on'} ${dayLabel(peak.date)}, against ${fmt(avg)} on an average ${d.range.granularity}.` });
  }
  if (d.sold_out.total) out.push({ tone: 'gap', value: `${fmt(d.sold_out.total)}×`, label: 'their size was sold out', detail: `Up to ${eur(d.sold_out.demand_upper_eur)} of demand at ${eur(d.sold_out.avg_item_eur)} an item. Most in ${topSize(d.sold_out.by_size)}.` });
  const lead = d.countries.find((k) => share(k.given).total > 30 && share(k.bought).total > 30);
  if (lead && topSize(lead.given) !== topSize(lead.bought)) out.push({ tone: 'gap', value: `${topSize(lead.given)} vs ${topSize(lead.bought)}`, label: `${lead.country}: their size vs what they buy`, detail: `The size button gives ${topSize(lead.given)} most; ${topSize(lead.bought)} sells most.` });
  if (d.fit.loose_asked_pct > d.fit.loose_sold_pct + 5) out.push({ tone: 'gap', value: `${Math.round(d.fit.loose_asked_pct)}% vs ${Math.round(d.fit.loose_sold_pct)}%`, label: 'want loose · loose sold', detail: 'Share of size-quiz answers asking for a loose fit, against relaxed + oversized pieces among items with a fit tag.' });
  return out.slice(0, 6);
}

function Facts({ dark, d }: { dark: boolean; d: Dash }) {
  const s = styles(dark);
  const c = dark ? COLORS_DARK : COLORS;
  const [open, setOpen] = useState<number | null>(null);
  const list = facts(d);
  if (!list.length) return null;
  return (
    <div className="grid grid-cols-2 xl:grid-cols-3 gap-x-10 gap-y-6">
      {list.map((f, i) => (
        <button key={i} onClick={() => setOpen(open === i ? null : i)} className="text-left min-w-0 group">
          <div className="flex items-baseline gap-2">
            <span className="w-1.5 h-1.5 rounded-full shrink-0 translate-y-[-3px]" style={{ background: f.tone === 'good' ? c.purchase : c.warn }} />
            <span className="text-2xl font-semibold tracking-tight tabular-nums">{f.value}</span>
          </div>
          <div className={`text-[13px] mt-0.5 pl-3.5 ${s.soft}`}>{f.label}</div>
          {open === i ? <div className={`text-[12px] mt-1.5 pl-3.5 leading-relaxed ${s.label}`}>{f.detail}</div> : <div className={`text-[11px] mt-1 pl-3.5 opacity-0 group-hover:opacity-100 transition-opacity ${s.label}`}>Why?</div>}
        </button>
      ))}
    </div>
  );
}

/** Clickable ranked rows with an inline bar: name · bar · value (· top size). */
function RankList({ dark, rows, color, onPick }: { dark: boolean; rows: { name: string; v: number; sub?: string }[]; color: string; onPick: (n: string) => void }) {
  const s = styles(dark);
  const max = Math.max(1, ...rows.map((r) => r.v));
  return (
    <div className="flex flex-col">
      {rows.map((r) => (
        <button key={r.name} onClick={() => onPick(r.name)} className={`group grid grid-cols-[120px_minmax(0,1fr)_44px_28px] items-center gap-3 py-1.5 text-left text-[13px] rounded-md ${s.hover}`}>
          <span className="truncate">{r.name}</span>
          <span className={`h-2 rounded-full ${s.track}`}><span className="block h-full rounded-full transition-all" style={{ width: `${(100 * r.v) / max}%`, background: color }} /></span>
          <span className="text-right tabular-nums font-medium">{fmt(r.v)}</span>
          <span className={`text-[11px] ${s.label}`}>{r.sub && r.sub !== '–' ? r.sub : ''}</span>
        </button>
      ))}
    </div>
  );
}

function Globe({ dark, d, focus, onFocus }: { dark: boolean; d: Dash; focus: string | null; onFocus: (c: string | null) => void }) {
  const s = styles(dark);
  const c = dark ? COLORS_DARK : COLORS;
  const points = useMemo(() => ({ countries: d.countries, cities: d.cities }), [d]);
  const sel = d.countries.find((k) => k.country === focus);
  const placed = d.cities.reduce((a, x) => a + x.sessions, 0);
  const topCities = sel ? d.cities.filter((x) => x.country === sel.country).slice(0, 6) : d.cities.slice(0, 6);
  return (
    <Section dark={dark} title="Where your shoppers are"
      note={<>{fmt(placed)} of {fmt(d.totals.size_button_uses)} size checks placed in {fmt(d.cities.length)} cities across {d.countries.length} countries{d.gaps.order_lines_without_country ? ` · ${fmt(d.gaps.order_lines_without_country)} order lines have no country (mostly in-store)` : ''}</>}>
      <div className="grid grid-cols-1 2xl:grid-cols-[minmax(0,1.55fr)_minmax(0,1fr)] gap-10 items-start">
        <div className="relative h-[720px] -mx-6">
          <RegionalSizeGlobe by_country={{}} points={points} focus={focus} onSelect={onFocus} start={EUROPE} homeDist={8.4} dark={dark} />
        </div>
        <div className="min-w-0">
          {sel ? (
            <>
              <div className="flex items-baseline justify-between">
                <h3 className="text-2xl font-semibold tracking-tight">{sel.country}</h3>
                <button onClick={() => onFocus(null)} className={`text-[12px] ${s.label} hover:underline`}>All countries</button>
              </div>
              <div className={`text-[13px] mt-1 ${s.soft}`}>Shoppers are mostly <b>{topSize(sel.given)}</b>{share(sel.bought).total ? <> · they buy <b>{topSize(sel.bought)}</b></> : null}</div>
              <div className="grid grid-cols-4 gap-4 my-6">
                {[['Size checks', fmt(sel.sessions)], ['Orders', fmt(sel.orders)], ['Sold', eur(sel.revenue_eur ?? 0)], ['Returned', fmt(sel.items_returned ?? 0)]].map(([l, v]) => (
                  <div key={l}><div className="text-xl font-semibold tabular-nums">{v}</div><div className={`text-[11px] ${s.label}`}>{l}</div></div>
                ))}
              </div>
              <SizeGap dark={dark} given={sel.given} bought={sel.bought} height={230} />
            </>
          ) : (
            <>
              <div className={`text-[12px] mb-2 ${s.label}`}>Size checks by country · click to fly there</div>
              <RankList dark={dark} color={c.tryon} onPick={onFocus} rows={d.countries.slice().sort((a, b) => b.sessions - a.sessions).slice(0, 10).map((k) => ({ name: k.country, v: k.sessions, sub: topSize(k.given) }))} />
            </>
          )}
          <div className={`text-[12px] mt-6 mb-2 ${s.label}`}>Top cities</div>
          <div className="flex flex-col">
            {topCities.map((x) => (
              <div key={`${x.country}-${x.city}`} className={`flex items-center justify-between py-1.5 text-[13px] border-b ${s.line}`}>
                <span>{x.city}{!sel && <span className={s.label}> · {x.country}</span>}</span>
                <span className={`tabular-nums ${s.soft}`}>{fmt(x.sessions)} checks · {fmt(x.orders)} orders{Object.keys(x.sizes).length ? ` · ${topSize(x.sizes)}` : ''}</span>
              </div>
            ))}
          </div>
        </div>
      </div>
      <p className={`text-[10px] mt-3 ${s.label}`}>City locations: <a href="https://www.geonames.org/" target="_blank" rel="noopener noreferrer" className="underline underline-offset-2">GeoNames</a>, <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noopener noreferrer" className="underline underline-offset-2">CC BY 4.0</a>.</p>
    </Section>
  );
}

function NextRun({ dark, d }: { dark: boolean; d: Dash }) {
  const s = styles(dark);
  const c = dark ? COLORS_DARK : COLORS;
  const scopes = ['All', ...d.countries.filter((k) => share(k.given).total >= 40).slice(0, 4).map((k) => k.country)];
  const [scope, setScope] = useState('All');
  const k = d.countries.find((x) => x.country === scope);
  const given = scope === 'All' ? d.sizes.given : k?.given ?? {};
  const bought = scope === 'All' ? d.sizes.bought : k?.bought ?? {};
  const per100 = (m: SizeMap) => {
    const sh = share(m);
    const raw = SIZES.map((z) => sh.pct[z] * 100);
    const base = raw.map(Math.floor);
    let left = sh.total ? 100 - base.reduce((a, b) => a + b, 0) : 0;
    raw.map((r, i) => [r - base[i], i] as [number, number]).sort((a, b) => b[0] - a[0]).forEach(([, i]) => { if (left > 0) { base[i]++; left--; } });
    return base;
  };
  const want = per100(given), sold = per100(bought);
  if (!share(given).total) return null;
  return (
    <Section dark={dark} title="If you make 100 pieces" note={<>Split by the sizes the size button gave {scope === 'All' ? 'your shoppers' : `shoppers in ${scope}`} ({fmt(share(given).total)} results), next to what sold. An estimate.</>}
      right={<div className="flex gap-0.5 flex-wrap justify-end">{scopes.map((r) => <button key={r} onClick={() => setScope(r)} className={s.chip(scope === r)}>{r === 'United Kingdom' ? 'UK' : r}</button>)}</div>}>
      <div className="flex flex-col gap-3">
        <div><div className={`text-[11px] mb-1 ${s.label}`}>Make</div><Strip vals={want} sizes={SIZES} color={c.recommended} /></div>
        <div><div className={`text-[11px] mb-1 ${s.label}`}>What sold</div><Strip vals={sold} sizes={SIZES} color={c.purchased} /></div>
        <div className="grid grid-cols-6 gap-2 mt-2">
          {SIZES.map((z, i) => {
            const dd = want[i] - sold[i];
            return (
              <div key={z} className="text-center">
                <div className={`text-[10px] ${s.label}`}>{z}</div>
                <div className="text-lg font-semibold tabular-nums" style={{ color: dd > 2 ? c.recommended : dd < -2 ? c.purchased : undefined }}>{dd > 0 ? `+${dd}` : dd}</div>
              </div>
            );
          })}
        </div>
      </div>
    </Section>
  );
}

const kg = (n: number) => (n >= 1000 ? `${(n / 1000).toFixed(1)} t` : `${n >= 10 ? fmt(n) : n.toFixed(1)} kg`);

/** Today, large, with yesterday beside each number. */
function TodayStrip({ dark, d }: { dark: boolean; d: Dash }) {
  const s = styles(dark);
  const c = dark ? COLORS_DARK : COLORS;
  const t = d.today, y = d.yesterday;
  if (!t) return null;
  const co2 = (v?: DayView) => (v?.returns.co2_kg != null ? kg(v.returns.co2_kg) : '–');
  const cells: { label: string; v: string; y: string; color: string }[] = [
    { label: 'Orders', v: fmt(t.orders), y: y ? fmt(y.orders) : '–', color: c.purchase },
    { label: 'Size button uses', v: fmt(t.size_button_uses), y: y ? fmt(y.size_button_uses) : '–', color: c.tryon },
    { label: 'Items returned', v: fmt(t.items_returned), y: y ? fmt(y.items_returned) : '–', color: c.warn },
    { label: 'Returns avoided', v: fmt(t.returns.avoided), y: y ? fmt(y.returns.avoided) : '–', color: c.recommended },
    { label: 'CO₂ prevented', v: co2(t), y: co2(y), color: c.purchase },
  ];
  return (
    <div>
      <div className="flex items-baseline gap-3 mb-5">
        <h2 className="text-[15px] font-semibold tracking-tight">Today</h2>
        <span className={`text-[12px] ${s.label}`}>{longDay(fromIso(t.date))} · updates every 5 minutes</span>
      </div>
      <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-5 gap-x-10 gap-y-8">
        {cells.map((m) => (
          <div key={m.label} className="min-w-0">
            <div className="flex items-center gap-2"><span className="w-1.5 h-1.5 rounded-full" style={{ background: m.color }} /><span className={`text-[12px] ${s.label}`}>{m.label}</span></div>
            <div className="text-[44px] leading-none font-semibold tracking-tight mt-2 tabular-nums">{m.v}</div>
            <div className={`text-[12px] mt-2 ${s.soft}`}>yesterday {m.y}</div>
          </div>
        ))}
      </div>
    </div>
  );
}

/** One big range number with its change and a large per-day chart. */
function RangeColumn({ dark, title, value, sub, now, before, cmp, rows, color, per }: { dark: boolean; title: string; value: string; sub: string; now: number; before: number; cmp: boolean; rows: { name: string; v: number }[]; color: string; per: string }) {
  const s = styles(dark);
  return (
    <div className="min-w-0">
      <div className={`text-[12px] ${s.label}`}>{title}</div>
      <div className="flex items-baseline gap-4 mt-2 flex-wrap">
        <span className="text-[38px] leading-none font-semibold tracking-tight tabular-nums">{value}</span>
        <span className="text-[12px]"><Delta dark={dark} now={now} before={before} show={cmp} /></span>
      </div>
      <div className={`text-[12px] mt-1.5 mb-4 ${s.soft}`}>{sub}</div>
      <ColBars dark={dark} rows={rows} color={color} fmtV={fmt} height={220} />
    </div>
  );
}

/** Returns, returns avoided (estimate) and CO2 prevented, side by side. */
function ReturnsRow({ dark, d, per }: { dark: boolean; d: Dash; per: string }) {
  const s = styles(dark);
  const c = dark ? COLORS_DARK : COLORS;
  const r = d.returns;
  if (!r) return null;
  const rates = [
    { name: 'With size button', v: r.size_button.rate_pct ?? 0, n: r.size_button.items },
    { name: 'Without', v: r.others.rate_pct ?? 0, n: r.others.items },
  ];
  const maxRate = Math.max(1, ...rates.map((x) => x.v));
  return (
    <div className="grid grid-cols-1 xl:grid-cols-3 gap-12">
      <div className="min-w-0">
        <div className={`text-[12px] ${s.label}`}>Items returned</div>
        <div className="flex items-baseline gap-4 mt-2"><span className="text-[38px] leading-none font-semibold tracking-tight tabular-nums">{fmt(r.items_returned)}</span>
          <span className="text-[12px]"><Delta dark={dark} now={d.totals.items_returned} before={d.previous.items_returned} show={d.range.previous.has_orders} /></span></div>
        <div className={`text-[12px] mt-1.5 mb-4 ${s.soft}`}>counted on the day they came back · {r.return_rate_pct}% of items sold in the period</div>
        <ColBars dark={dark} rows={d.series.map((x) => ({ name: dayLabel(x.date), v: x.items_returned }))} color={c.warn} fmtV={fmt} height={160} />
      </div>
      <div className="min-w-0">
        <div className={`text-[12px] ${s.label}`}>Returns avoided · estimate</div>
        <div className="text-[38px] leading-none font-semibold tracking-tight tabular-nums mt-2">{fmt(r.avoided)}</div>
        <div className={`text-[12px] mt-1.5 mb-5 ${s.soft}`}>Orders from {r.orders_from ? dayLabel(r.orders_from) : '–'} to {r.orders_to ? dayLabel(r.orders_to) : '–'}, old enough ({r.maturity_days} days) for their returns to have arrived. {fmt(r.expected_without_button)} would have come back at the rate of shoppers without the button; {fmt(r.size_button.returned)} did.</div>
        <div className="flex flex-col gap-3">
          {rates.map((x) => (
            <div key={x.name} className="grid grid-cols-[120px_minmax(0,1fr)_52px] items-center gap-3 text-[13px]">
              <span className="truncate">{x.name}</span>
              <span className={`h-2 rounded-full ${s.track}`}><span className="block h-full rounded-full" style={{ width: `${(100 * x.v) / maxRate}%`, background: x.name === 'Without' ? c.warn : c.recommended }} /></span>
              <span className="text-right tabular-nums font-medium">{x.v}%</span>
            </div>
          ))}
        </div>
        <div className={`text-[11px] mt-4 leading-relaxed ${s.label}`}>Return rate of online items, {fmt(r.size_button.items)} with the button, {fmt(r.others.items)} without. {r.method}</div>
      </div>
      <div className="min-w-0">
        <div className={`text-[12px] ${s.label}`}>CO₂ prevented</div>
        <div className="text-[38px] leading-none font-semibold tracking-tight tabular-nums mt-2">{r.co2_kg != null ? kg(r.co2_kg) : '–'}</div>
        <div className={`text-[12px] mt-1.5 ${s.soft}`}>{r.co2_kg_per_return != null ? `${fmt(r.avoided)} returns avoided × ${r.co2_kg_per_return} kg CO₂e each` : 'No emission factor set'}</div>
        {r.co2_source && <div className={`text-[11px] mt-4 leading-relaxed ${s.label}`}>{r.co2_source}. Production emissions of returned items that are thrown away are not counted.</div>}
      </div>
    </div>
  );
}

function Overview({ dark, d, focus, onFocus, range }: { dark: boolean; d: Dash; focus: string | null; onFocus: (c: string | null) => void; range: Range }) {
  const s = styles(dark);
  const c = dark ? COLORS_DARK : COLORS;
  const peakHeat = d.heat.reduce((a, b) => (b[2] > a[2] ? b : a), [0, 0, 0] as [number, number, number]);
  const peakBuy = d.buy_hours.indexOf(Math.max(...d.buy_hours));
  const fitAskedTotal = Object.values(d.fit.asked).reduce((a, b) => a + b, 0);
  const seriesRows = (k: 'orders' | 'size_button_uses') => d.series.map((x) => ({ name: dayLabel(x.date), v: x[k] }));
  const per = d.range.granularity === 'week' ? 'week' : 'day';
  const gaps = [
    d.gaps.returns_without_reason ? `${d.gaps.returns_without_reason} returns without a reason` : null,
    `${d.gaps.products_without_fit} products without a fit tag`,
    d.catalogue && !d.catalogue.size_charts ? 'no size charts uploaded' : null,
    'journeys across visits wait on a cookie banner',
  ].filter(Boolean);
  return (
    <div className="flex flex-col gap-16">
      <TodayStrip dark={dark} d={d} />
      <div>
        <div className={`text-[12px] mb-6 ${s.label}`}>{rangeWords(range)} · orders recorded since {d.range.orders_recorded_since ? longDay(fromIso(d.range.orders_recorded_since)) : '–'}</div>
        <div className="grid grid-cols-1 xl:grid-cols-2 gap-12">
          <RangeColumn dark={dark} title="Orders" value={fmt(d.totals.orders)} sub={`${fmt(d.totals.items)} items · ${eur(d.totals.revenue_eur)} · ${eur(d.totals.avg_order_eur)} per order`}
            now={d.totals.orders} before={d.previous.orders} cmp={d.range.previous.has_orders} rows={seriesRows('orders')} color={c.purchase} per={per} />
          <RangeColumn dark={dark} title="Size button uses" value={fmt(d.totals.size_button_uses)} sub={d.totals.orders ? `${Math.round((100 * d.totals.size_button_uses) / d.totals.orders)} per 100 orders` : ''}
            now={d.totals.size_button_uses} before={d.previous.size_button_uses} cmp={d.range.previous.has_orders} rows={seriesRows('size_button_uses')} color={c.tryon} per={per} />
        </div>
      </div>
      <ReturnsRow dark={dark} d={d} per={per} />
      <Facts dark={dark} d={d} />
      <Globe dark={dark} d={d} focus={focus} onFocus={onFocus} />
      <NextRun dark={dark} d={d} />

      <Section dark={dark} title="How your shoppers behave">
        <div className="grid grid-cols-1 xl:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)] gap-12">
          <div>
            <div className={`text-[13px] mb-3 ${s.soft}`}>When they check their size · peak <b>{DAYS[peakHeat[0]]} {String(peakHeat[1]).padStart(2, '0')}:00</b></div>
            <Heatmap dark={dark} heat={d.heat} />
          </div>
          <div>
            <div className={`text-[13px] mb-3 ${s.soft}`}>When they buy · peak <b>{String(peakBuy).padStart(2, '0')}:00</b></div>
            <ColBars dark={dark} rows={d.buy_hours.map((v, h) => ({ name: `${h}h`, v }))} color={c.purchase} fmtV={fmt} height={190} labelEvery={5} />
          </div>
        </div>
        <div className="grid grid-cols-1 xl:grid-cols-3 gap-12 mt-12">
          <div>
            <div className={`text-[13px] mb-3 ${s.soft}`}>Size sold out when they looked · <b>{fmt(d.sold_out.total)}</b> times</div>
            <HBars dark={dark} color={c.warn} labelW={40} rows={SIZES.map((z) => ({ name: z, v: d.sold_out.by_size[z] ?? 0 }))} height={170} />
          </div>
          <div>
            <div className={`text-[13px] mb-3 ${s.soft}`}>Fit they ask for · <b>{Math.round(d.fit.loose_asked_pct)}%</b> loose</div>
            <HBars dark={dark} color={c.tryon} labelW={70} fmtV={(v) => pc(v, fitAskedTotal)} rows={Object.entries(d.fit.asked).sort((a, b) => b[1] - a[1]).map(([n, v]) => ({ name: n[0].toUpperCase() + n.slice(1), v }))} height={110} />
          </div>
          <div>
            <div className={`text-[13px] mb-3 ${s.soft}`}>Fit of what sold · <b>{Math.round(d.fit.loose_sold_pct)}%</b> loose</div>
            <HBars dark={dark} color={c.purchased} labelW={78} rows={Object.entries(d.fit.sold).filter(([k]) => k !== 'untagged').sort((a, b) => b[1] - a[1]).map(([n, v]) => ({ name: n[0].toUpperCase() + n.slice(1), v }))} height={140} />
          </div>
        </div>
      </Section>

      <Section dark={dark} title="Sizes" note={<>What the size button gave vs what was bought, {rangeWords(range)}</>}>
        <SizeGap dark={dark} given={d.sizes.given} bought={d.sizes.bought} height={260} />
      </Section>

      <div className={`text-[12px] ${s.label}`}>Not in the data yet: {gaps.join(' · ')}.</div>
    </div>
  );
}

// ---------------------------------------------------------------- garments
function catalogueRows(c?: Catalogue | null): [string, string, string][] {
  if (!c) return [['Products', '–', 'could not be read just now'], ['Missing a fit tag', '–', ''], ['With measurements', '–', ''], ['Ready in 3D', '–', '']];
  return [
    ['Products', fmt(c.products), 'from your Shopify store'],
    ['Missing a fit tag', fmt(c.products_without_fit), 'regular, slim, boxy, oversized…'],
    ['With measurements', fmt(c.garments_with_measurements), c.size_charts ? `${fmt(c.size_charts)} size chart${c.size_charts === 1 ? '' : 's'} by category` : 'garment measurements · no size charts by category yet'],
    ['Ready in 3D', fmt(c.garments_in_3d), `of ${fmt(c.garments)} garments uploaded`],
  ];
}

function Garments({ dark, d, range }: { dark: boolean; d: Dash; range: Range }) {
  const s = styles(dark);
  const c = dark ? COLORS_DARK : COLORS;
  const btn = (primary: boolean) => `text-xs px-4 py-2 rounded-full transition-colors ${primary ? (dark ? 'bg-white text-black' : 'bg-black text-white') : (dark ? 'bg-white/[0.07] hover:bg-white/10' : 'bg-black/[0.05] hover:bg-black/[0.08]')}`;
  const maxUnits = Math.max(1, ...d.products.map((g) => g.items));
  return (
    <div className="flex flex-col gap-14">
      <div className="flex items-end justify-between gap-3 flex-wrap">
        <div><h1 className="text-xl font-semibold tracking-tight">Garments</h1><p className={`text-sm mt-1 ${s.soft}`}>Your products, their size specs, and how each one sells.</p></div>
        <div className="flex gap-2">
          <Link href="/brand/size-charts" className={btn(false)}>Size specs</Link>
          <Link href="/brand/garments" className={btn(true)}>+ Add garment</Link>
        </div>
      </div>
      <div className="grid grid-cols-2 xl:grid-cols-4 gap-x-10 gap-y-6">
        {catalogueRows(d.catalogue).map(([l, v, sub]) => (
          <div key={l as string}><div className={`text-[12px] ${s.label}`}>{l}</div><div className="text-[34px] leading-none font-semibold tracking-tight mt-2 tabular-nums">{v}</div><div className={`text-[12px] mt-1.5 ${s.soft}`}>{sub}</div></div>
        ))}
      </div>
      <Section dark={dark} title="Best sellers" note={<>{rangeWords(range)} · click a product to edit its fit and size specs</>}>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead><tr>{['Product', 'Category', 'Fit', 'Best size', 'Price', 'Items sold', 'Returned', 'Revenue'].map((h, i) => <th key={h} className={`pb-3 px-3 first:pl-0 text-[11px] font-medium ${s.label} ${i > 3 ? 'text-right' : 'text-left'}`}>{h}</th>)}</tr></thead>
            <tbody>
              {d.products.map((g) => (
                <tr key={g.title} className={`border-t ${s.line} ${s.hover} cursor-pointer`}>
                  <td className="py-3 px-3 pl-0 font-medium capitalize">{g.title.toLowerCase()}</td>
                  <td className={`py-3 px-3 ${s.soft}`}>{g.category ?? '–'}</td>
                  <td className="py-3 px-3">{g.fit ? <span className={s.soft}>{g.fit}</span> : g.best_size ? <span className="text-[12px] underline underline-offset-2" style={{ color: c.warn }}>Add fit</span> : <span className={s.label}>–</span>}</td>
                  <td className={`py-3 px-3 ${s.soft}`}>{g.best_size ?? 'One size'}</td>
                  <td className="py-3 px-3 text-right tabular-nums">{eur(g.revenue_eur / Math.max(1, g.items))}</td>
                  <td className="py-3 px-3 text-right tabular-nums">
                    <div className="flex items-center justify-end gap-2"><div className={`w-16 h-1 rounded-full ${s.track}`}><div className="h-full rounded-full" style={{ width: `${(100 * g.items) / maxUnits}%`, background: c.purchase }} /></div><span className="w-9 text-right">{fmt(g.items)}</span></div>
                  </td>
                  <td className="py-3 px-3 text-right tabular-nums">{g.items_returned ? `${g.items_returned} · ${((100 * g.items_returned) / g.items).toFixed(1)}%` : '–'}</td>
                  <td className="py-3 px-3 pr-0 text-right tabular-nums">{eur(g.revenue_eur)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Section>
    </div>
  );
}

// ---------------------------------------------------------------- page
function useWide() {
  const [w, setW] = useState(false);
  useEffect(() => { const m = window.matchMedia('(min-width: 1024px)'); const f = () => setW(m.matches); f(); m.addEventListener('change', f); return () => m.removeEventListener('change', f); }, []);
  return w;
}

/**
 * Ask TryOn on the left (wide screens, resizable), the page on the right. `tab` 'overview' and
 * 'garments' render the live numbers; anything else renders `children` (the older tabs) beside the chat.
 * An answer's charts take over the top of the right side until "Back to overview".
 */
export function BrandWorkspace({ dark, api, tab, range, data, loading, error, children }: {
  dark: boolean; api: WorkspaceApi; tab: 'overview' | 'garments' | 'other'; range: Range;
  data: Dash | null; loading: boolean; error: string | null; children?: ReactNode;
}) {
  const s = styles(dark);
  const [shown, setShown] = useState<Shown>(null);
  const [focus, setFocus] = useState<string | null>(null);
  const [chatW, setChatW] = useState(400);
  const wide = useWide();
  const mainRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    try { const v = Number(localStorage.getItem('tryon.chatW')); if (v >= 320 && v <= 760) setChatW(v); } catch { /* storage blocked */ }
  }, []);
  const startDrag = useCallback((e: React.MouseEvent) => {
    e.preventDefault();
    const x0 = e.clientX, w0 = chatW;
    const clamp = (x: number) => Math.max(320, Math.min(760, w0 + x - x0));
    const move = (ev: MouseEvent) => setChatW(clamp(ev.clientX));
    const up = (ev: MouseEvent) => {
      window.removeEventListener('mousemove', move); window.removeEventListener('mouseup', up);
      try { localStorage.setItem('tryon.chatW', String(clamp(ev.clientX))); } catch { /* storage blocked */ }
      document.body.style.cursor = '';
    };
    document.body.style.cursor = 'col-resize';
    window.addEventListener('mousemove', move); window.addEventListener('mouseup', up);
  }, [chatW]);
  const onAnswer = (q: string, a: Reply) => {
    if (a.charts.length) { setShown({ q, a }); mainRef.current?.scrollTo({ top: 0, behavior: 'smooth' }); }
    if (a.focus) setFocus(a.focus);
  };
  const live = tab === 'overview' || tab === 'garments';
  return (
    <div className="flex-1 min-h-0 grid" style={wide ? { gridTemplateColumns: `${chatW}px minmax(0, 1fr)` } : undefined}>
      <aside className={`relative min-h-0 border-r ${s.line} ${wide ? '' : 'hidden'}`}>
        <Chat dark={dark} api={api} onAnswer={onAnswer} shownQ={shown?.q ?? null} />
        <div onMouseDown={startDrag} onDoubleClick={() => { setChatW(400); try { localStorage.removeItem('tryon.chatW'); } catch { /* storage blocked */ } }} title="Drag to resize"
          className="absolute top-0 -right-[5px] w-[9px] h-full cursor-col-resize group z-10 flex items-center justify-center">
          <div className={`w-[3px] h-10 rounded-full transition-colors ${dark ? 'bg-white/10 group-hover:bg-white/50' : 'bg-black/[0.08] group-hover:bg-black/40'}`} />
        </div>
      </aside>
      <main ref={mainRef} className="min-h-0 overflow-y-auto [&_.recharts-wrapper_*:focus]:outline-none [&_.recharts-surface:focus]:outline-none">
        {shown && (
          <div className="max-w-[1280px] mx-auto px-5 md:px-10 pt-10">
            <AnswerStage dark={dark} shown={shown} onClose={() => setShown(null)} />
          </div>
        )}
        {live ? (
          <div className={`max-w-[1280px] mx-auto px-5 md:px-10 py-10 transition-opacity ${loading && data ? 'opacity-50' : ''}`}>
            {error && <div className="text-sm text-rose-500 mb-6">{error}</div>}
            {!data ? (
              <div className={`text-sm ${s.label}`}>{error ? '' : 'Loading your numbers…'}</div>
            ) : tab === 'overview' ? (
              <Overview dark={dark} d={data} focus={focus} onFocus={setFocus} range={range} />
            ) : (
              <Garments dark={dark} d={data} range={range} />
            )}
          </div>
        ) : children}
      </main>
    </div>
  );
}
