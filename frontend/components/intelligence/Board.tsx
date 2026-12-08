'use client';

import React, { useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import type { IntelligenceAction, IntelligenceModelRun, IntelligenceReadiness, IntelligenceSummary } from '@/lib/api';
import { ActionCard } from './ActionCard';
import { Explore } from './Evidence';
import { PAL, EmptyRow, ErrorRow, FONT, LoadingRow, headingStyle, pct, shortDate, type Palette } from './kit';
import { SIZE_FINDER_UNITS, approxMoney, int, kindLabel, money, nextUnlocks, unlockLine, worthLine } from './copy';
import { MOCK_ENABLED, apiSource, mockSource, type IntelligenceSource } from './source';
import { useActions, type ActionsModel } from './useActions';
import { useIsMobile } from '@/components/redesign/useIsMobile';

const TOP_N = 3;

// ------------------------------------------------------------------ data hooks

export function useIntelligenceSource(shop: string | null): IntelligenceSource | null {
  const [src, setSrc] = useState<IntelligenceSource | null>(null);
  useEffect(() => {
    if (!shop) { setSrc(null); return; }
    let cancelled = false;
    if (MOCK_ENABLED) mockSource().then((s) => { if (!cancelled) setSrc(s); });
    else setSrc(apiSource(shop));
    return () => { cancelled = true; };
  }, [shop]);
  return src;
}

function useLoad<T>(source: IntelligenceSource | null, fetcher: (s: IntelligenceSource) => Promise<T>, fallback: T): T | null {
  const [v, setV] = useState<T | null>(null);
  useEffect(() => {
    if (!source) return;
    let cancelled = false;
    fetcher(source).then((r) => { if (!cancelled) setV(r); }).catch(() => { if (!cancelled) setV(fallback); });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [source]);
  return v;
}
const useReadiness = (s: IntelligenceSource | null) => useLoad<IntelligenceReadiness[]>(s, (x) => x.getReadiness(), []);
const useModels = (s: IntelligenceSource | null) => useLoad<IntelligenceModelRun[]>(s, (x) => x.getModels(), []);

// ------------------------------------------------------------------ progress (summary, 3b.8)

export function progressParts(s: IntelligenceSummary | null) {
  if (!s) return null;
  const suggested = s.open + s.total_30d;
  if (suggested === 0 && !(s.realised_eur_30d > 0)) return null;
  const saved = s.realised_eur_30d > 0 ? s.realised_eur_30d : null;
  return {
    acted: `You've acted on ${s.acted_on_30d} of ${suggested} suggestion${suggested === 1 ? '' : 's'}`,
    saved: saved != null ? `${money(saved)} saved so far (measured)` : 'nothing measured as saved yet',
    hasSaved: saved != null,
    open: s.impact_eur_open > 0 ? `Open suggestions are worth ≈ ${approxMoney(s.impact_eur_open)} a month, estimated` : null,
  };
}

function ProgressStrip({ C, summary, mobile }: { C: Palette; summary: IntelligenceSummary | null; mobile: boolean }) {
  const p = progressParts(summary);
  if (!p) return null;
  // Inline text, so separators wrap with the words instead of dangling at line ends.
  return (
    <div style={{ fontFamily: FONT, lineHeight: 1.45 }}>
      <p style={{ margin: 0, fontSize: mobile ? 15 : 16, color: C.ink }}>
        <span style={{ fontWeight: 600 }}>{p.acted}</span>
        <span style={{ color: C.mute }}> · </span>
        <span style={{ fontWeight: 700, color: p.hasSaved ? C.good : C.mute, whiteSpace: 'nowrap' }}>{p.saved}</span>
      </p>
      <p style={{ margin: '2px 0 0', fontSize: 13, color: C.mute }}>
        {p.open ? `${p.open} · ` : ''}last 30 days
      </p>
    </div>
  );
}

// ------------------------------------------------------------------ low data (GET /readiness)

function FindMySizeHow({ C }: { C: Palette }) {
  const [open, setOpen] = useState(false);
  return (
    <div style={{ marginTop: 12 }}>
      <button type="button" onClick={() => setOpen((v) => !v)} aria-expanded={open} style={{
        fontFamily: FONT, fontSize: 14, fontWeight: 600, color: C.ink, background: 'none', border: 'none',
        padding: 0, cursor: 'pointer', textDecoration: 'underline', textUnderlineOffset: 3, textAlign: 'left',
      }}>Turn on Find my size on all product pages →</button>
      {open && (
        <ol style={{ fontFamily: FONT, fontSize: 14, lineHeight: 1.6, color: C.ink, margin: '10px 0 0', paddingLeft: 22, listStyle: 'decimal' }}>
          <li>In Shopify admin, go to Online Store → Themes → Customize.</li>
          <li>Open the Default product template.</li>
          <li>Add block → Apps → Find my size, place it under the size picker, and Save.</li>
        </ol>
      )}
    </div>
  );
}

function NothingToDo({ C, readiness }: { C: Palette; readiness: IntelligenceReadiness[] | null }) {
  const next = readiness ? nextUnlocks(readiness) : [];
  const sizeFinderHelps = next.some((r) => SIZE_FINDER_UNITS.has(r.unit));
  return (
    <div style={{ border: `1px solid ${C.line}`, background: C.surface, padding: '24px 22px' }}>
      <div style={{ fontFamily: FONT, fontSize: 19, fontWeight: 700, color: C.ink, lineHeight: 1.3 }}>Nothing to change this week.</div>
      {next.length > 0 ? (
        <div style={{ marginTop: 10 }}>
          <p style={{ fontFamily: FONT, fontSize: 14, color: C.mute, margin: '0 0 8px', lineHeight: 1.5 }}>Closest to your next suggestion:</p>
          {next.map((r) => (
            <p key={r.kind} style={{ fontFamily: FONT, fontSize: 15, color: C.ink, margin: '0 0 6px', lineHeight: 1.5 }}>{unlockLine(r)}</p>
          ))}
          {sizeFinderHelps && <FindMySizeHow C={C} />}
        </div>
      ) : (
        <p style={{ fontFamily: FONT, fontSize: 15, color: C.mute, margin: '8px 0 0', lineHeight: 1.5, maxWidth: 640 }}>
          We&apos;re collecting data from your size finder, orders and returns. Suggestions show up here once the numbers hold up; we don&apos;t guess.
        </p>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ action list

function Notice({ C, model }: { C: Palette; model: ActionsModel }) {
  if (!model.notice) return null;
  return (
    <div role="status" style={{
      fontFamily: FONT, fontSize: 14, color: C.ink, padding: '12px 16px', marginBottom: 10,
      background: C.surface, border: `1px solid ${C.line}`, display: 'flex', gap: 12, alignItems: 'flex-start',
    }}>
      <span style={{ flex: 1, minWidth: 0, lineHeight: 1.45 }}>{model.notice}</span>
      <button type="button" onClick={model.clearNotice} aria-label="Close" style={{
        background: 'none', border: 'none', cursor: 'pointer', color: C.mute, fontSize: 18, lineHeight: 1, padding: 0,
      }}>×</button>
    </div>
  );
}

function ActionList({ C, actions, model, source, mobile, compact }: {
  C: Palette; actions: IntelligenceAction[]; model: ActionsModel; source: IntelligenceSource; mobile: boolean; compact?: boolean;
}) {
  return (
    <div style={{ border: `1px solid ${C.line}`, borderBottom: 'none' }}>
      {actions.map((a) => (
        <ActionCard
          key={a.id} C={C} action={a} mobile={mobile} source={source} compact={compact}
          error={model.errors[a.id] ?? null}
          onDecide={(x, body) => { model.decide(x, body); }}
        />
      ))}
    </div>
  );
}

// ------------------------------------------------------------------ history

const STATUS_WORDS: Record<string, string> = {
  accepted: 'Marked as done', executed: 'Done by us', dismissed: "Didn't apply", snoozed: 'Put off', expired: 'No longer relevant',
};

function OutcomeLine({ C, a }: { C: Palette; a: IntelligenceAction }) {
  const o = a.outcomes?.[0];
  if (a.status === 'snoozed') {
    const until = typeof a.payload?.snoozed_until === 'string' ? a.payload.snoozed_until : null;
    return <span style={{ color: C.mute }}>Back on the list {until ? shortDate(until) : 'soon'}.</span>;
  }
  if (a.status === 'dismissed' || a.status === 'expired') return <span style={{ color: C.mute }}>Not measured.</span>;
  if (!o) {
    const w = worthLine(a);
    return <span style={{ color: C.mute }}>Result not measured yet{w ? ` · expected ${w.lead.replace(/^(Worth|Small win:) /, '')}, ${w.label}` : ''}</span>;
  }
  const isReturn = o.metric.includes('return');
  const better = o.delta != null && o.delta !== 0 ? (isReturn ? o.delta < 0 : o.delta > 0) : null;
  const isRate = o.metric.endsWith('rate');
  return (
    <>
      <span style={{ fontWeight: 650, color: o.realised_eur && o.realised_eur > 0 ? C.good : C.ink }}>
        {o.realised_eur != null && o.realised_eur > 0 ? `Saved ${money(o.realised_eur)} (measured)` : 'No measurable saving yet'}
      </span>
      <span style={{ color: C.mute }}>
        {' · '}{o.metric.replace(/_/g, ' ')} {isRate ? `${pct(o.baseline)} → ${pct(o.observed)}` : `${o.baseline ?? '–'} → ${o.observed ?? '–'}`}
        {better != null ? (better ? ', better than similar products' : ', worse than similar products') : ''}
      </span>
    </>
  );
}

function HistoryList({ C, model, mobile }: { C: Palette; model: ActionsModel; mobile: boolean }) {
  const { history, loadHistory } = model;
  useEffect(() => { if (history.state === 'idle') loadHistory(); }, [history.state, loadHistory]);
  if (history.state === 'idle' || history.state === 'loading') return <LoadingRow C={C} text="Loading what you've decided…" />;
  if (history.state === 'error') return <ErrorRow C={C} text="Your past decisions could not be loaded." onRetry={loadHistory} />;
  if (!history.data.length) return <EmptyRow C={C} text="Nothing decided yet. What you do, put off or dismiss shows up here, with the measured result once we have it." />;
  return (
    <div style={{ border: `1px solid ${C.line}`, borderBottom: 'none' }}>
      {history.data.map((a) => (
        <div key={a.id} style={{ background: C.surface, borderBottom: `1px solid ${C.line}`, padding: mobile ? '16px 18px' : '18px 24px' }}>
          <div style={{ fontFamily: FONT, fontSize: 12, color: C.mute, display: 'flex', gap: 10, flexWrap: 'wrap' }}>
            <span style={{ fontWeight: 600 }}>{STATUS_WORDS[a.status] ?? a.status}</span>
            {a.decided_at && <span>{shortDate(a.decided_at)}</span>}
            <span>{kindLabel(a.action_type)}</span>
          </div>
          <div style={{ fontFamily: FONT, fontSize: 16.5, fontWeight: 650, color: C.ink, margin: '4px 0 0', lineHeight: 1.35 }}>{a.title}</div>
          <div style={{ fontFamily: FONT, fontSize: 14, color: C.ink, marginTop: 6, lineHeight: 1.5 }}><OutcomeLine C={C} a={a} /></div>
        </div>
      ))}
    </div>
  );
}

// ------------------------------------------------------------------ how we calculate (promoted model runs only)

const numMetric = (m: Record<string, unknown>, k: string) => (typeof m[k] === 'number' && Number.isFinite(m[k] as number) ? (m[k] as number) : null);

function HowWeCalculate({ C, runs }: { C: Palette; runs: IntelligenceModelRun[] | null }) {
  const [open, setOpen] = useState(false);
  const lines = useMemo(() => {
    if (!runs) return [];
    const seen = new Set<string>();
    const out: string[] = [];
    for (const r of [...runs].sort((a, b) => Date.parse(b.trained_at) - Date.parse(a.trained_at))) {
      const family = r.model.startsWith('return_risk') ? 'return_risk' : r.model;
      if (seen.has(family) || !r.promoted || !r.beats_baseline) continue;
      seen.add(family);
      const m = r.metrics ?? {};
      const held = r.n_valid ? `, checked on ${int(r.n_valid)} we held back` : '';
      if (family === 'size_demand') {
        const imp = numMetric(m, 'improvement');
        if (imp != null && imp > 0) out.push(`Size forecasts land ${Math.round(imp * 100)}% closer to what really sold than repeating your last split${held}.`);
      } else if (family === 'return_risk') {
        const auc = numMetric(m, 'auc'), base = numMetric(m, 'baseline_product_size_auc');
        if (auc != null && base != null) out.push(`Return warnings pick the order that comes back ${pct(auc)} of the time, against ${pct(base)} for a simple per-product rule${held}.`);
      } else if (family === 'segments' && r.n_train) {
        out.push(`Shopper groups come from ${int(r.n_train)} shoppers' size-finder answers${m.stable ? ' and stay the same when we re-run them' : ''}.`);
      }
    }
    return out;
  }, [runs]);
  if (!lines.length) return null;
  return (
    <div style={{ borderTop: `1px solid ${C.line}`, paddingTop: 18 }}>
      <button type="button" onClick={() => setOpen((v) => !v)} aria-expanded={open} style={{
        fontFamily: FONT, fontSize: 14, fontWeight: 600, color: C.ink, background: 'none', border: 'none', padding: 0, cursor: 'pointer',
      }}>How we calculate this {open ? '↑' : '↓'}</button>
      {open && (
        <div style={{ fontFamily: FONT, fontSize: 13.5, lineHeight: 1.6, color: C.mute, marginTop: 10, maxWidth: 760 }}>
          <p style={{ margin: '0 0 8px' }}>
            Every suggestion comes from your own store: size-finder answers, orders and returns. Values are estimates over a month,
            shown as a range and marked ≈. Only results we measure after you act, compared with similar products you didn&apos;t change, count as saved.
            We only use a prediction when it beats a simple rule on data it has not seen:
          </p>
          <ul style={{ margin: 0, paddingLeft: 20, listStyle: 'disc' }}>{lines.map((l) => <li key={l}>{l}</li>)}</ul>
        </div>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ full page body

type BoardTab = 'todo' | 'done' | 'explore';

export function IntelligenceBoard({ C, shop, mobile }: { C: Palette; shop: string; mobile: boolean }) {
  const source = useIntelligenceSource(shop);
  const model = useActions(source);
  const readiness = useReadiness(source);
  const runs = useModels(source);
  const [tab, setTab] = useState<BoardTab>('todo');
  const top = model.visible.slice(0, TOP_N);
  const rest = model.visible.slice(TOP_N);

  return (
    <section style={{ background: C.bg, color: C.ink, padding: mobile ? '28px 16px 40px' : '48px 32px 64px' }}>
      <div style={{ maxWidth: 960, margin: '0 auto', display: 'grid', gridTemplateColumns: 'minmax(0, 1fr)', gap: mobile ? 18 : 22 }}>
        <div>
          <div style={{ fontFamily: FONT, fontSize: 13, color: C.mute, fontWeight: 500, marginBottom: 8, overflowWrap: 'anywhere' }}>{shop}</div>
          <h1 style={{ ...headingStyle(mobile ? '28px' : 'clamp(36px, 4.4vw, 56px)'), marginBottom: 12 }}>What should I do this week?</h1>
          {model.status === 'ready' && <ProgressStrip C={C} summary={model.summary} mobile={mobile} />}
        </div>

        <div role="tablist" aria-label="Views" style={{ display: 'flex', borderBottom: `1px solid ${C.line}` }}>
          {([['todo', 'To do'], ['done', 'Done'], ['explore', 'Explore']] as [BoardTab, string][]).map(([id, label]) => {
            const active = tab === id;
            const count = id === 'todo' && model.status === 'ready' ? model.visible.length : null;
            return (
              <button key={id} role="tab" aria-selected={active} onClick={() => setTab(id)} style={{
                fontFamily: FONT, fontSize: 15, fontWeight: active ? 700 : 500, color: active ? C.ink : C.mute,
                background: 'transparent', border: 'none', borderBottom: `2px solid ${active ? C.ink : 'transparent'}`,
                padding: '10px 14px', marginBottom: -1, cursor: 'pointer', whiteSpace: 'nowrap',
              }}>{label}{count ? ` (${count})` : ''}</button>
            );
          })}
        </div>

        {tab === 'todo' && (
          <div>
            <Notice C={C} model={model} />
            {(!source || model.status === 'loading') && <LoadingRow C={C} text="Working out what matters most…" />}
            {model.status === 'error' && <ErrorRow C={C} text={`Suggestions could not be loaded (${model.loadError}).`} onRetry={model.reload} />}
            {model.status === 'ready' && top.length === 0 && <NothingToDo C={C} readiness={readiness} />}
            {model.status === 'ready' && top.length > 0 && source && (
              <ActionList C={C} actions={top} model={model} source={source} mobile={mobile} />
            )}
            {model.status === 'ready' && rest.length > 0 && source && (
              <div style={{ marginTop: 28 }}>
                <h2 style={{ fontFamily: FONT, fontSize: 17, fontWeight: 700, margin: '0 0 10px', color: C.ink }}>Also worth doing</h2>
                <ActionList C={C} actions={rest} model={model} source={source} mobile={mobile} compact />
              </div>
            )}
          </div>
        )}
        {tab === 'done' && <HistoryList C={C} model={model} mobile={mobile} />}
        {tab === 'explore' && source && <Explore C={C} source={source} mobile={mobile} />}

        {/* Only alongside suggestions: on a low-data store this footer would be noise. */}
        {model.status === 'ready' && model.visible.length > 0 && <HowWeCalculate C={C} runs={runs} />}
      </div>
    </section>
  );
}

// ------------------------------------------------------------------ compact module for /brand

/** Top-3 actions for the brand home. Same cards and decisions as /brand/intelligence. */
export function TopActions({ dark, shop }: { dark: boolean; shop: string }) {
  const C = dark ? PAL.dark : PAL.light;
  const mobile = useIsMobile();
  const source = useIntelligenceSource(shop);
  const model = useActions(source);
  const readiness = useReadiness(source);
  const top = model.visible.slice(0, TOP_N);
  const more = model.visible.length - top.length;
  return (
    <div style={{ background: 'transparent', border: mobile ? 'none' : `1px solid ${C.line}`, padding: mobile ? '4px 0 8px' : '24px 24px', marginBottom: 20 }}>
      <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap', marginBottom: 10 }}>
        <h2 style={{ ...headingStyle(mobile ? '24px' : '30px'), color: C.ink }}>What should I do this week?</h2>
        <Link href="/brand/intelligence" style={{ fontFamily: FONT, fontSize: 14, fontWeight: 600, color: C.ink, textDecoration: 'none', whiteSpace: 'nowrap' }}>
          See all actions{more > 0 ? ` (${model.visible.length})` : ''} →
        </Link>
      </div>
      {model.status === 'ready' && <div style={{ marginBottom: 14 }}><ProgressStrip C={C} summary={model.summary} mobile={mobile} /></div>}
      <Notice C={C} model={model} />
      {(!source || model.status === 'loading') && <LoadingRow C={C} text="Working out what matters most…" />}
      {model.status === 'error' && <ErrorRow C={C} text="Suggestions could not be loaded right now." onRetry={model.reload} />}
      {model.status === 'ready' && top.length === 0 && <NothingToDo C={C} readiness={readiness} />}
      {model.status === 'ready' && top.length > 0 && source && (
        <ActionList C={C} actions={top} model={model} source={source} mobile={mobile} compact />
      )}
    </div>
  );
}
