'use client';

import React, { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import { useTheme } from '@/contexts/ThemeContext';
import { SharedNav, NavLink } from '@/components/redesign/SharedNav';
import { useIsMobile } from '@/components/redesign/useIsMobile';
import { getCurrentUser } from '@/lib/supabase-auth';
import { getMyBrand } from '@/lib/api';
import { IntelligenceBoard } from '@/components/intelligence/Board';
import { PAL, FONT, type Palette } from '@/components/intelligence/kit';
import { MOCK_ENABLED } from '@/components/intelligence/source';

// One question per screen: what should this brand do this week, and what is it worth.
// Everything is the brand's own data through /api/intelligence (contract section 3).

function StatusPanel({ C, text }: { C: Palette; text: string }) {
  return (
    <section style={{ background: C.bg, color: C.mute, padding: '96px 32px' }}>
      <div style={{ maxWidth: 960, margin: '0 auto', fontFamily: FONT, fontSize: 15 }}>{text}</div>
    </section>
  );
}

export default function IntelligencePage() {
  const { theme } = useTheme();
  const dark = theme === 'dark';
  const C = dark ? PAL.dark : PAL.light;
  const router = useRouter();
  const mobile = useIsMobile();
  const [shop, setShop] = useState<string | null>(null);
  const [status, setStatus] = useState<'loading' | 'ready' | 'no-store' | 'error'>('loading');

  useEffect(() => {
    let cancelled = false;
    if (MOCK_ENABLED) {
      // Dev-only fixture mode: no sign-in, fixed store.
      setShop('la-fam.myshopify.com');
      setStatus('ready');
      return;
    }
    (async () => {
      try {
        const user = await getCurrentUser();
        if (cancelled) return;
        if (!user) { router.push('/login'); return; }
        if (user.user_type !== 'brand') { router.push('/dashboard'); return; }
        const brand = await getMyBrand(user.id);
        const domain = (brand?.shopify_domain as string | undefined) || '';
        if (cancelled) return;
        if (!domain) { setStatus('no-store'); return; }
        setShop(domain);
        setStatus('ready');
      } catch {
        if (!cancelled) setStatus('error');
      }
    })();
    return () => { cancelled = true; };
  }, [router]);

  const links = [
    { label: 'Overview', onClick: () => router.push('/brand') },
    { label: 'Actions', onClick: () => router.push('/brand/intelligence'), active: true },
    { label: 'Cohorts', onClick: () => router.push('/brand/cohorts') },
    { label: 'Garments', onClick: () => router.push('/brand/garments') },
  ];

  return (
    <div className="tryon-redesign-root" style={{ width: '100%', minHeight: '100vh', background: C.bg, color: C.ink, position: 'relative' }}>
      <SharedNav
        dark={dark}
        homeHref="/brand"
        links={links}
        rightSlot={mobile ? null : <NavLink dark={dark} label="Back to dashboard" href="/brand" />}
      />
      {status === 'loading' && <StatusPanel C={C} text="Loading your store…" />}
      {status === 'no-store' && <StatusPanel C={C} text="No Shopify store is linked to this brand yet. Install the Tryon app on your store to get suggestions." />}
      {status === 'error' && <StatusPanel C={C} text="Your store could not be loaded. Reload the page to try again." />}
      {status === 'ready' && shop && <IntelligenceBoard C={C} shop={shop} mobile={mobile} />}
    </div>
  );
}
