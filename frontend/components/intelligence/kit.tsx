'use client';

import React from 'react';

// Same palette and type scale as /brand/cohorts so the brand sub-pages read as one system.
export const PAL = {
  light: {
    bg: '#FAFAF8', surface: '#FFFFFF',
    ink: '#0A0A0A', mute: '#6E6E6E', faint: '#9A9A9A',
    line: 'rgba(10,10,10,0.10)', lineStrong: 'rgba(10,10,10,0.22)',
    good: '#0F7A2E', bad: '#B42318',
    // Size-curve series: reference categorical slots 1-4, validated as adjacent bars.
    series: ['#257de0', '#f47230', '#00b894', '#6a4ce2'],
    grid: 'rgba(0,0,0,0.06)', tick: 'rgba(0,0,0,0.5)',
  },
  dark: {
    bg: '#0A0A0A', surface: '#121212',
    ink: '#F2F1EC', mute: '#8A8A8A', faint: '#6E6E6E',
    line: 'rgba(255,255,255,0.10)', lineStrong: 'rgba(255,255,255,0.24)',
    good: '#4ADE80', bad: '#F87171',
    series: ['#338ced', '#e76624', '#00a888', '#9887ef'],
    grid: 'rgba(255,255,255,0.06)', tick: 'rgba(255,255,255,0.5)',
  },
};
export type Palette = typeof PAL.light;

const eurFmt = new Intl.NumberFormat('en-IE', { style: 'currency', currency: 'EUR', maximumFractionDigits: 0 });
export const eur = (v: number | null | undefined) => (v != null && Number.isFinite(v) ? eurFmt.format(v) : '–');
export const pct = (v: number | null | undefined, digits = 0) =>
  (v != null && Number.isFinite(v) ? `${(v * 100).toFixed(digits)}%` : '–');
export const num = (v: number | null | undefined) =>
  (v != null && Number.isFinite(v) ? new Intl.NumberFormat('en-IE').format(v) : '–');
export const plural = (n: number, word: string, many = `${word}s`) => `${num(n)} ${n === 1 ? word : many}`;

export function shortDate(iso: string | null | undefined): string {
  if (!iso) return '–';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '–';
  return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
}

export const FONT = 'var(--display)';

export const headingStyle = (px: string): React.CSSProperties => ({
  fontFamily: FONT, fontWeight: 700,
  fontSize: px, letterSpacing: '-0.022em', lineHeight: 1.04, margin: 0,
});

export function Section({ C, alt, children, id }: { C: Palette; alt?: boolean; children: React.ReactNode; id?: string }) {
  return (
    <section id={id} style={{
      background: alt ? C.surface : C.bg, color: C.ink,
      padding: 'clamp(36px, 6vw, 56px) clamp(16px, 4vw, 32px)', borderTop: `1px solid ${C.line}`,
    }}>
      <div style={{ maxWidth: 1280, margin: '0 auto' }}>{children}</div>
    </section>
  );
}

export function SectionHead({ C, title, sub, right }: { C: Palette; title: string; sub?: React.ReactNode; right?: React.ReactNode }) {
  return (
    <div style={{ display: 'flex', alignItems: 'flex-end', justifyContent: 'space-between', gap: 16, flexWrap: 'wrap', marginBottom: 20 }}>
      <div style={{ minWidth: 0, flex: '1 1 320px' }}>
        <h2 style={{ ...headingStyle('clamp(28px, 3.5vw, 44px)'), marginBottom: sub ? 10 : 0 }}>{title}</h2>
        {sub && <p style={{ fontFamily: FONT, fontSize: 14, lineHeight: 1.55, color: C.mute, margin: 0, maxWidth: 720 }}>{sub}</p>}
      </div>
      {right}
    </div>
  );
}

export function EmptyRow({ C, text, children }: { C: Palette; text: string; children?: React.ReactNode }) {
  return (
    <div style={{
      border: `1px solid ${C.line}`, background: C.surface, padding: '28px 22px',
      fontFamily: FONT, fontSize: 14, lineHeight: 1.55, color: C.mute,
    }}>
      {text}
      {children}
    </div>
  );
}

export function LoadingRow({ C, text = 'Loading…' }: { C: Palette; text?: string }) {
  return <EmptyRow C={C} text={text} />;
}

export function ErrorRow({ C, text, onRetry }: { C: Palette; text: string; onRetry?: () => void }) {
  return (
    <div role="alert" style={{
      border: `1px solid ${C.line}`, background: C.surface, padding: '20px 22px',
      fontFamily: FONT, fontSize: 14, color: C.mute,
      display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 16, flexWrap: 'wrap',
    }}>
      <span>{text}</span>
      {onRetry && <Button C={C} onClick={onRetry} variant="outline">Try again</Button>}
    </div>
  );
}

export function Button({ C, children, onClick, variant = 'solid', disabled, type = 'button', ariaLabel }: {
  C: Palette; children: React.ReactNode; onClick?: () => void; variant?: 'solid' | 'outline' | 'ghost';
  disabled?: boolean; type?: 'button' | 'submit'; ariaLabel?: string;
}) {
  const solid = variant === 'solid';
  return (
    <button
      type={type}
      onClick={onClick}
      disabled={disabled}
      aria-label={ariaLabel}
      style={{
        fontFamily: FONT, fontSize: 13, fontWeight: 600, lineHeight: 1,
        padding: '10px 16px', minHeight: 38, cursor: disabled ? 'default' : 'pointer',
        border: variant === 'ghost' ? '1px solid transparent' : `1px solid ${C.ink}`,
        background: solid ? C.ink : 'transparent',
        color: solid ? C.bg : C.ink,
        opacity: disabled ? 0.45 : 1,
        whiteSpace: 'nowrap',
        transition: 'opacity 0.15s ease',
      }}
    >{children}</button>
  );
}

export function Label({ C, children }: { C: Palette; children: React.ReactNode }) {
  return <div style={{ fontFamily: FONT, fontSize: 12, fontWeight: 600, color: C.mute }}>{children}</div>;
}
