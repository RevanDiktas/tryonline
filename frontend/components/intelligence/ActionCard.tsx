'use client';

import React, { useEffect, useState } from 'react';
import dynamic from 'next/dynamic';
import type { IntelligenceAction, IntelligenceDecisionBody, IntelligenceReasonCode } from '@/lib/api';
import type { IntelligenceSource } from './source';
import { Button, FONT, type Palette } from './kit';
import { AFTER_LINE, AUTONOMY_COPY, DISMISS_REASONS, SNOOZE_DAYS, evidenceOf, kindLabel, worthLine } from './copy';

const ActionEvidence = dynamic(() => import('./Evidence').then((m) => ({ default: m.ActionEvidence })), { ssr: false });

type Decide = (a: IntelligenceAction, body: IntelligenceDecisionBody) => void;

function EvidenceMark({ C, level }: { C: Palette; level: 1 | 2 | 3 }) {
  return (
    <span aria-hidden style={{ display: 'inline-flex', gap: 2, alignItems: 'flex-end', marginRight: 6 }}>
      {[1, 2, 3].map((i) => (
        <span key={i} style={{ width: 3, height: 4 + i * 3, background: i <= level ? C.ink : C.lineStrong }} />
      ))}
    </span>
  );
}

// ------------------------------------------------------------------ sheets

function Sheet({ C, mobile, title, onClose, children, labelledBy }: {
  C: Palette; mobile: boolean; title: string; onClose: () => void; children: React.ReactNode; labelledBy: string;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    const prev = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => { window.removeEventListener('keydown', onKey); document.body.style.overflow = prev; };
  }, [onClose]);
  return (
    <div
      onClick={onClose}
      style={{
        position: 'fixed', inset: 0, zIndex: 60, background: 'rgba(0,0,0,0.45)',
        display: 'flex', alignItems: mobile ? 'flex-end' : 'center', justifyContent: 'center',
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={labelledBy}
        onClick={(e) => e.stopPropagation()}
        style={{
          background: C.surface, color: C.ink, width: mobile ? '100%' : 520, maxWidth: '100%',
          maxHeight: '88vh', overflowY: 'auto',
          padding: mobile ? '22px 18px calc(22px + env(safe-area-inset-bottom))' : '28px 28px 24px',
          borderTop: `1px solid ${C.line}`,
        }}
      >
        <h3 id={labelledBy} style={{ fontFamily: FONT, fontSize: 20, fontWeight: 700, letterSpacing: '-0.015em', lineHeight: 1.25, margin: '0 0 14px' }}>{title}</h3>
        {children}
      </div>
    </div>
  );
}

function ConfirmSheet({ C, mobile, action, onConfirm, onClose }: {
  C: Palette; mobile: boolean; action: IntelligenceAction; onConfirm: () => void; onClose: () => void;
}) {
  const p = action.payload ?? {};
  const note = typeof p.note === 'string' && p.note ? p.note : null;
  const id = `confirm-${action.id}`;
  return (
    <Sheet C={C} mobile={mobile} title={action.executable ? 'Here is what we will do' : 'What to do'} onClose={onClose} labelledBy={id}>
      <p style={{ fontFamily: FONT, fontSize: 14, fontWeight: 600, margin: '0 0 12px', lineHeight: 1.45 }}>{action.title}</p>
      {p.what_happens && (
        <p style={{ fontFamily: FONT, fontSize: 15, lineHeight: 1.55, margin: 0, padding: '14px 16px', background: C.bg, border: `1px solid ${C.line}` }}>
          {p.what_happens}
        </p>
      )}
      {note && (
        <p style={{ fontFamily: FONT, fontSize: 15, lineHeight: 1.5, margin: '12px 0 0', paddingLeft: 12, borderLeft: `3px solid ${C.ink}` }}>
          &ldquo;{note}&rdquo;
        </p>
      )}
      <p style={{ fontFamily: FONT, fontSize: 13, color: C.mute, lineHeight: 1.5, margin: '14px 0 20px' }}>{AFTER_LINE}</p>
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
        <Button C={C} onClick={onConfirm}>{action.executable ? 'Do it now' : "I've done it"}</Button>
        <Button C={C} variant="ghost" onClick={onClose}>Cancel</Button>
      </div>
    </Sheet>
  );
}

function ReasonSheet({ C, mobile, action, onConfirm, onClose }: {
  C: Palette; mobile: boolean; action: IntelligenceAction;
  onConfirm: (code: IntelligenceReasonCode, text: string) => void; onClose: () => void;
}) {
  const [code, setCode] = useState<IntelligenceReasonCode | null>(null);
  const [text, setText] = useState('');
  const id = `reason-${action.id}`;
  return (
    <Sheet C={C} mobile={mobile} title="Why doesn't this apply?" onClose={onClose} labelledBy={id}>
      <p style={{ fontFamily: FONT, fontSize: 13.5, color: C.mute, lineHeight: 1.5, margin: '0 0 14px' }}>
        Your answer changes what we suggest next.
      </p>
      <div role="radiogroup" aria-labelledby={id} style={{ display: 'grid', gap: 8 }}>
        {DISMISS_REASONS.map((r) => {
          const on = code === r.code;
          return (
            <button
              key={r.code}
              type="button"
              role="radio"
              aria-checked={on}
              onClick={() => setCode(r.code)}
              style={{
                textAlign: 'left', fontFamily: FONT, fontSize: 15, padding: '12px 14px', cursor: 'pointer',
                background: on ? C.ink : 'transparent', color: on ? C.surface : C.ink,
                border: `1px solid ${on ? C.ink : C.lineStrong}`,
              }}
            >{r.label}</button>
          );
        })}
      </div>
      <input
        value={text}
        maxLength={500}
        onChange={(e) => setText(e.target.value)}
        placeholder="Anything to add? (optional)"
        aria-label="Anything to add"
        style={{
          width: '100%', marginTop: 12, fontFamily: FONT, fontSize: 15, padding: '11px 12px',
          background: C.bg, color: C.ink, border: `1px solid ${C.lineStrong}`, outline: 'none', boxSizing: 'border-box',
        }}
      />
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 18 }}>
        <Button C={C} disabled={!code} onClick={() => code && onConfirm(code, text.trim())}>Send</Button>
        <Button C={C} variant="ghost" onClick={onClose}>Cancel</Button>
      </div>
    </Sheet>
  );
}

// ------------------------------------------------------------------ card

export function ActionCard({ C, action, mobile, source, error, onDecide, compact }: {
  C: Palette; action: IntelligenceAction; mobile: boolean; source: IntelligenceSource;
  error?: string | null; compact?: boolean; onDecide: Decide;
}) {
  const [sheet, setSheet] = useState<'confirm' | 'reason' | null>(null);
  const [open, setOpen] = useState(false);
  const p = action.payload ?? {};
  const ev = evidenceOf(action);
  const worth = worthLine(action);
  const auto = AUTONOMY_COPY[action.autonomy_level] ?? AUTONOMY_COPY.suggest;

  return (
    <article style={{
      background: C.surface, borderBottom: `1px solid ${C.line}`, minWidth: 0,
      padding: mobile ? '20px 18px' : compact ? '22px 24px' : '26px 28px',
    }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap', fontFamily: FONT, fontSize: 12, color: C.mute, marginBottom: 8 }}>
        <span style={{ fontWeight: 600 }}>{kindLabel(action.action_type)}</span>
        {ev && (
          <span style={{ display: 'inline-flex', alignItems: 'flex-end' }}>
            <EvidenceMark C={C} level={ev.level} />{ev.label}
          </span>
        )}
      </div>

      <h3 style={{
        fontFamily: FONT, fontSize: mobile ? 19 : compact ? 20 : 22, fontWeight: 700, letterSpacing: '-0.015em',
        lineHeight: 1.25, margin: 0, color: C.ink, overflowWrap: 'anywhere',
      }}>{action.title}</h3>

      <p style={{ fontFamily: FONT, fontSize: 15, lineHeight: 1.5, color: C.ink, opacity: 0.8, margin: '8px 0 0', maxWidth: 720 }}>
        {action.rationale}
      </p>

      <div style={{ marginTop: 10, fontFamily: FONT }}>
        {worth
          ? (
            <div style={{ fontSize: 16, fontWeight: worth.small ? 600 : 700, color: C.ink, fontVariantNumeric: 'tabular-nums' }}>
              {worth.lead}<span style={{ fontWeight: 400, color: C.mute }}>, {worth.label}</span>
            </div>
          )
          : <div style={{ fontSize: 14, color: C.mute }}>Not priced yet</div>}
        {(p.impact_human || p.evidence_text) && (
          <div style={{ fontSize: 12.5, color: C.mute, marginTop: 3, lineHeight: 1.45 }}>
            {[p.impact_human, p.evidence_text].filter(Boolean).join(' · ')}
          </div>
        )}
      </div>

      {error && (
        <div role="alert" style={{ marginTop: 12, fontFamily: FONT, fontSize: 13.5, color: C.bad, lineHeight: 1.45 }}>
          That didn&apos;t save ({error}). Nothing was changed; try again.
        </div>
      )}

      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginTop: 16 }}>
        <Button C={C} onClick={() => setSheet('confirm')}>{action.executable ? 'Do it' : 'Mark as done'}</Button>
        <Button C={C} variant="outline" onClick={() => onDecide(action, { decision: 'snooze', snooze_days: SNOOZE_DAYS })}>Not now</Button>
        <button
          type="button"
          onClick={() => setSheet('reason')}
          style={{
            fontFamily: FONT, fontSize: 13, color: C.mute, background: 'none', border: 'none', cursor: 'pointer',
            padding: '10px 2px', textDecoration: 'underline', textUnderlineOffset: 3,
          }}
        >Doesn&apos;t apply</button>
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          aria-expanded={open}
          style={{
            marginLeft: mobile ? 0 : 'auto', fontFamily: FONT, fontSize: 13, fontWeight: 600, color: C.ink,
            background: 'none', border: 'none', cursor: 'pointer', padding: '10px 0',
          }}
        >{open ? 'Hide details ↑' : 'Why we think so ↓'}</button>
      </div>

      {open && (
        <div style={{ marginTop: 16, paddingTop: 16, borderTop: `1px solid ${C.line}`, display: 'grid', gridTemplateColumns: 'minmax(0, 1fr)', gap: 14 }}>
          <ActionEvidence C={C} action={action} source={source} mobile={mobile} />
          {action.impact_basis && (
            <p style={{ fontFamily: FONT, fontSize: 13, lineHeight: 1.55, color: C.mute, margin: 0, maxWidth: 720 }}>
              <span style={{ fontWeight: 600, color: C.ink }}>The working behind the estimate: </span>{action.impact_basis}
            </p>
          )}
          <p style={{ fontFamily: FONT, fontSize: 13, lineHeight: 1.55, color: C.mute, margin: 0, maxWidth: 720 }}>
            <span style={{ fontWeight: 600, color: C.ink }}>{auto.label}. </span>{auto.next}
          </p>
        </div>
      )}

      {sheet === 'confirm' && (
        <ConfirmSheet C={C} mobile={mobile} action={action} onClose={() => setSheet(null)}
          onConfirm={() => { setSheet(null); onDecide(action, { decision: action.executable ? 'execute' : 'accept' }); }} />
      )}
      {sheet === 'reason' && (
        <ReasonSheet C={C} mobile={mobile} action={action} onClose={() => setSheet(null)}
          onConfirm={(code, text) => { setSheet(null); onDecide(action, { decision: 'dismiss', reason_code: code, ...(text ? { reason: text } : {}) }); }} />
      )}
    </article>
  );
}
