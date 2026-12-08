// Server gate for the dev-only preview: closed in production, and behind the access key when one is set.
import { cookies } from 'next/headers';
import { notFound } from 'next/navigation';
import type { ReactNode } from 'react';
import { MOCK_ENABLED } from '@/components/intelligence/source';
import { PREVIEW_COOKIE, previewKeyOk } from './access';

export const dynamic = 'force-dynamic';

export default function PreviewLayout({ children }: { children: ReactNode }) {
  if (!MOCK_ENABLED || !previewKeyOk(cookies().get(PREVIEW_COOKIE)?.value)) notFound();
  return <>{children}</>;
}
