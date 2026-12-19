'use client';

// Dev-only preview of the brand workspace on a local backend, without a brand login.
// Numbers: GET /brand/preview/data (→ backend /api/intelligence/preview/dashboard).
// Chat: POST /brand/preview/chat. 404 in every production build (see layout.tsx).
// The same workspace runs for real at /brand behind the brand login.

import { notFound } from 'next/navigation';
import { useMemo, useState } from 'react';
import { TryonLogo } from '@/components/TryonLogo';
import { useTheme } from '@/contexts/ThemeContext';
import { MOCK_ENABLED } from '@/components/intelligence/source';
import {
  BrandWorkspace, DEFAULT_RANGE, RangePicker, useDashboard, type Dash, type Range, type WorkspaceApi,
} from '@/components/brand-overview/Workspace';

async function json<T>(r: Response, fallback: string): Promise<T> {
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof j.detail === 'string' ? j.detail : fallback);
  return j as T;
}

const previewApi: WorkspaceApi = {
  dashboard: async (q) => {
    const p = new URLSearchParams();
    for (const [k, v] of Object.entries(q)) if (v) p.set(k, String(v));
    return json<Dash>(await fetch(`/brand/preview/data?${p}`, { cache: 'no-store' }), 'Could not load the numbers.');
  },
  chat: async (body) => json(await fetch('/brand/preview/chat', {
    method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body),
  }), 'Something went wrong. Try again.'),
};

const TABS = [{ id: 'overview', label: 'Overview' }, { id: 'garments', label: 'Garments' }] as const;

export default function BrandPreviewPage() {
  const { theme, toggleTheme } = useTheme();
  const dark = theme === 'dark';
  const [tab, setTab] = useState<'overview' | 'garments'>('overview');
  const [range, setRange] = useState<Range>(DEFAULT_RANGE);
  const api = useMemo(() => previewApi, []);
  const { data, loading, error } = useDashboard(range, api);
  if (!MOCK_ENABLED) notFound();
  const line = dark ? 'border-white/[0.07]' : 'border-black/[0.07]';
  const label = dark ? 'text-white/45' : 'text-black/45';
  return (
    <div className={`h-screen flex flex-col overflow-hidden transition-colors ${dark ? 'bg-black text-white' : 'bg-white text-black'}`}>
      <header className={`shrink-0 z-30 border-b ${line}`}>
        <div className="px-5 h-12 flex items-center gap-4">
          <TryonLogo href="/" className="h-4 w-auto rounded" />
          <nav className="flex gap-0.5 min-w-0 overflow-x-auto">
            {TABS.map(({ id, label: l }) => (
              <button key={id} onClick={() => setTab(id)} className={`px-2.5 py-1.5 text-xs font-medium transition-all whitespace-nowrap shrink-0 ${tab === id ? (dark ? 'text-white' : 'text-black') : dark ? 'text-white/35 hover:text-white/60' : 'text-black/35 hover:text-black/60'}`}>{l}</button>
            ))}
          </nav>
          <div className="hidden md:flex items-center gap-3 ml-auto shrink-0">
            <RangePicker dark={dark} range={range} onChange={setRange} since={data?.range.orders_recorded_since ?? null} />
            <span className={`text-[11px] ${label}`}>Preview</span>
            <button onClick={toggleTheme} className={`text-[11px] ${label} hover:underline`}>{dark ? 'Light' : 'Dark'}</button>
          </div>
        </div>
      </header>
      <BrandWorkspace dark={dark} api={api} tab={tab} range={range} data={data} loading={loading} error={error} />
    </div>
  );
}
