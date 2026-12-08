'use client';

import { notFound } from 'next/navigation';
import { useTheme } from '@/contexts/ThemeContext';
import { TopActions } from '@/components/intelligence/Board';
import { MOCK_ENABLED } from '@/components/intelligence/source';

// Dev-only: the /brand home's top-3 module on its own, against the fixture (no sign-in).
// 404 everywhere else, including every production build.
export default function HomeModulePreview() {
  const { theme } = useTheme();
  if (!MOCK_ENABLED) notFound();
  const dark = theme === 'dark';
  return (
    <div className={`min-h-screen ${dark ? 'bg-black text-white' : 'bg-white text-black'}`}>
      <main className="max-w-7xl mx-auto px-5 py-6">
        <TopActions dark={dark} shop="la-fam.myshopify.com" />
        <div className={`p-4 rounded-xl text-sm ${dark ? 'bg-white/[0.03] text-white/50' : 'bg-black/[0.03] text-black/50'}`}>Existing dashboard metrics continue here.</div>
      </main>
    </div>
  );
}
