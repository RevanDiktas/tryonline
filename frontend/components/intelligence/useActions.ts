'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import type { IntelligenceAction, IntelligenceDecisionBody, IntelligenceSummary } from '@/lib/api';
import type { IntelligenceSource } from './source';

export type HistoryState =
  | { state: 'idle' } | { state: 'loading' } | { state: 'error'; message: string }
  | { state: 'ready'; data: IntelligenceAction[] };

const NOTICE: Record<IntelligenceDecisionBody['decision'], (t: string, days?: number) => string> = {
  execute: (t) => `Done: "${t}". We'll measure what it saves.`,
  accept: (t) => `Marked as done: "${t}". We'll measure what it saves.`,
  dismiss: (t) => `Noted. We won't suggest "${t}" again for now.`,
  snooze: (t, d) => `"${t}" is back in ${d ?? 7} days.`,
};

export function useActions(source: IntelligenceSource | null) {
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading');
  const [loadError, setLoadError] = useState<string | null>(null);
  const [proposed, setProposed] = useState<IntelligenceAction[]>([]);
  const [summary, setSummary] = useState<IntelligenceSummary | null>(null);
  const [history, setHistory] = useState<HistoryState>({ state: 'idle' });
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [notice, setNotice] = useState<string | null>(null);
  const reqId = useRef(0);

  const load = useCallback(async (quiet = false) => {
    if (!source) return;
    const id = ++reqId.current;
    if (!quiet) setStatus('loading');
    try {
      const res = await source.getActions('proposed');
      if (id !== reqId.current) return;
      setProposed([...(res.actions ?? [])].sort((a, b) => (b.priority ?? 0) - (a.priority ?? 0)));
      setSummary(res.summary ?? null);
      setStatus('ready');
    } catch (e) {
      if (id !== reqId.current || quiet) return;
      setLoadError(e instanceof Error ? e.message : 'Request failed');
      setStatus('error');
    }
  }, [source]);

  useEffect(() => { load(); }, [load]);

  const loadHistory = useCallback(async () => {
    if (!source) return;
    setHistory({ state: 'loading' });
    try {
      const res = await source.getActions('all');
      const data = (res.actions ?? [])
        .filter((a) => a.status !== 'proposed')
        .sort((a, b) => Date.parse(b.decided_at ?? b.created_at ?? '') - Date.parse(a.decided_at ?? a.created_at ?? ''));
      setHistory({ state: 'ready', data });
    } catch (e) {
      setHistory({ state: 'error', message: e instanceof Error ? e.message : 'Request failed' });
    }
  }, [source]);

  /** Every button goes through here: execute, accept (mark as done), dismiss (with reason_code), snooze. */
  const decide = useCallback(async (action: IntelligenceAction, body: IntelligenceDecisionBody) => {
    if (!source) return false;
    const index = proposed.findIndex((a) => a.id === action.id);
    const prevSummary = summary;
    setErrors((e) => { const n = { ...e }; delete n[action.id]; return n; });
    // Optimistic: drop the card and move the counters now; restore both if the save fails.
    setProposed((list) => list.filter((a) => a.id !== action.id));
    if (summary) {
      const isDecision = body.decision !== 'snooze';        // a snooze is not a decision (3b.1)
      const acted = summary.acted_on_30d + (body.decision === 'accept' || body.decision === 'execute' ? 1 : 0);
      const dismissed = summary.dismissed_30d + (body.decision === 'dismiss' ? 1 : 0);
      setSummary({
        ...summary,
        open: Math.max(0, summary.open - 1),
        impact_eur_open: Math.max(0, summary.impact_eur_open - (action.impact_eur ?? 0)),
        acted_on_30d: acted,
        accepted_30d: acted,
        dismissed_30d: dismissed,
        total_30d: summary.total_30d + (isDecision ? 1 : 0),
        accept_rate: acted + dismissed ? acted / (acted + dismissed) : null,
      });
    }
    setNotice(NOTICE[body.decision](action.title, body.snooze_days));
    try {
      await source.decide(action.id, body);
      setHistory({ state: 'idle' });
      load(true);
      return true;
    } catch (e) {
      setProposed((list) => {
        if (list.some((a) => a.id === action.id)) return list;
        const next = [...list];
        next.splice(Math.min(Math.max(index, 0), next.length), 0, action);
        return next;
      });
      setSummary(prevSummary);
      setNotice(null);
      setErrors((er) => ({ ...er, [action.id]: e instanceof Error ? e.message : 'the request failed' }));
      return false;
    }
  }, [source, proposed, summary, load]);

  return {
    status, loadError, reload: () => load(), visible: proposed, summary,
    history, loadHistory, decide, errors, notice, clearNotice: () => setNotice(null),
  };
}

export type ActionsModel = ReturnType<typeof useActions>;
