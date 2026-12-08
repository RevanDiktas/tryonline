import type { IntelligenceAction, IntelligenceEvidenceUnit, IntelligenceReadiness, IntelligenceReasonCode } from '@/lib/api';

// The words the dashboard adds around what the engine sends. Titles, rationale, impact_human,
// what_happens and evidence_text come from the API as written (contract 3b.5); this file only
// formats money, names the action kinds, and phrases readiness and decisions.

const eurWhole = new Intl.NumberFormat('en-IE', { style: 'currency', currency: 'EUR', maximumFractionDigits: 0 });
const intFmt = new Intl.NumberFormat('en-IE', { maximumFractionDigits: 0 });

/** Two significant figures, at least whole units (13.1 → 13, 637 → 640, 3,794 → 3,800, 1,213 → 1,200). */
export function round2(v: number): number {
  if (!Number.isFinite(v) || v === 0) return 0;
  const mag = Math.pow(10, Math.max(0, Math.floor(Math.log10(Math.abs(v))) - 1));
  return Math.round(v / mag) * mag;
}
export const int = (v: number) => intFmt.format(Math.round(v));

/** Measured money: whole euros. */
export const money = (v: number | null | undefined) => (v != null && Number.isFinite(v) ? eurWhole.format(Math.round(v)) : '–');

/** Expected money, two significant figures. Never used for anything achieved. */
export const approxMoney = (v: number) => eurWhole.format(round2(v));

const SMALL_EUR = 50;

/** "Worth ≈ €3,400–3,800 a month, estimated", from the 80% interval. Null when there is no interval or midpoint. */
export function worthLine(a: IntelligenceAction): { text: string; lead: string; label: string; small: boolean } | null {
  const lo = a.payload?.impact_low_eur, hi = a.payload?.impact_high_eur;
  const label = a.payload?.impact_label ?? 'estimated';
  let range: string | null = null;
  if (typeof lo === 'number' && typeof hi === 'number' && hi > 0) {
    const l = round2(Math.max(0, lo)), h = round2(hi);
    range = l === h || l === 0 ? `€${int(h)}` : `€${int(l)}–${int(h)}`;
  } else if (a.impact_eur != null && a.impact_eur > 0) {
    range = approxMoney(a.impact_eur);
  }
  if (!range) return null;
  const small = (typeof hi === 'number' ? hi : a.impact_eur ?? 0) < SMALL_EUR;
  const lead = small ? `Small win: ≈ ${range} a month` : `Worth ≈ ${range} a month`;
  return { text: `${lead}, ${label}`, lead, label, small };
}

export const EVIDENCE_WORDS: Record<string, { label: string; level: 1 | 2 | 3 }> = {
  strong: { label: 'Strong evidence', level: 3 },
  good: { label: 'Good evidence', level: 2 },
  early: { label: 'Early sign', level: 1 },
};
export const evidenceOf = (a: IntelligenceAction) => EVIDENCE_WORDS[a.payload?.evidence_label ?? ''] ?? null;

/** Short name for the kind of action, shown above the title. */
export const KIND_LABEL: Record<string, string> = {
  adjust_size_curve: 'Size mix',
  add_fit_note: 'Fit note',
  fix_size_chart: 'Size chart',
  restock_size: 'Restock',
  review_product: 'Buying',
  target_segment: 'Shopper group',
  fix_funnel: 'Checkout path',
  bracketing_nudge: 'Two sizes',
};
export const kindLabel = (t: string) => KIND_LABEL[t] ?? t.replace(/_/g, ' ');

export const AFTER_LINE = "We'll compare it with similar products you didn't change and show what it saved.";

// ---------------------------------------------------------------- readiness (GET /readiness)

const UNIT_WORDS: Record<IntelligenceEvidenceUnit, string> = {
  orders_via_size_finder: 'orders placed after the size finder',
  orders_with_return_outcome: 'orders with a known return outcome',
  size_checks: 'size checks',
  shoppers: 'shoppers',
  visits: 'visits with the widget',
};

/** "About 140 more orders with a known return outcome until we can tell products that come back too often." */
export function unlockLine(r: IntelligenceReadiness): string {
  const more = Math.max(1, round2(r.need_n - r.have_n));
  const what = r.label ? r.label.charAt(0).toLowerCase() + r.label.slice(1) : r.kind.replace(/_/g, ' ');
  return `About ${int(more)} more ${UNIT_WORDS[r.unit] ?? r.unit.replace(/_/g, ' ')} until we can tell ${what}.`;
}

/** Not-ready findings, closest to unlocking first. */
export function nextUnlocks(rows: IntelligenceReadiness[], max = 3): IntelligenceReadiness[] {
  return rows
    .filter((r) => !r.ready && r.need_n > r.have_n)
    .sort((a, b) => b.have_n / b.need_n - a.have_n / a.need_n)
    .slice(0, max);
}

export const SIZE_FINDER_UNITS = new Set<IntelligenceEvidenceUnit>(['size_checks', 'orders_via_size_finder']);

// ---------------------------------------------------------------- "Doesn't apply"

export const DISMISS_REASONS: { code: IntelligenceReasonCode; label: string }[] = [
  { code: 'wrong_data', label: 'The numbers are wrong' },
  { code: 'already_done', label: 'Already done' },
  { code: 'not_priority', label: 'Not our priority' },
  { code: 'other', label: 'Something else' },
];

export const SNOOZE_DAYS = 7;

export const AUTONOMY_COPY = {
  suggest: { label: 'You decide', next: 'When changes like this are measured to work on your store, we can make them for you in one click.' },
  one_click: { label: 'One click', next: 'Changes like this have been measured to work on your store.' },
  auto: { label: 'Automatic', next: 'Changes like this have worked on your store many times.' },
} as const;
