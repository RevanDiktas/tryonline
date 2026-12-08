// Dev-only: the overview's live numbers for a date range, from the local backend
// (GET /api/intelligence/preview/dashboard). Same gates as the chat proxy.
import { NextRequest, NextResponse } from 'next/server';
import { MOCK_ENABLED } from '@/components/intelligence/source';
import { PREVIEW_COOKIE, previewKeyOk } from '../access';

export async function GET(req: NextRequest) {
  if (!MOCK_ENABLED || !previewKeyOk(req.cookies.get(PREVIEW_COOKIE)?.value)) {
    return NextResponse.json({ detail: 'Not Found' }, { status: 404 });
  }
  const q = new URLSearchParams();
  for (const k of ['start', 'end', 'days']) {
    const v = req.nextUrl.searchParams.get(k);
    if (v && /^[0-9-]{1,10}$/.test(v)) q.set(k, v);
  }
  const backend = process.env.PREVIEW_BACKEND_URL || 'http://127.0.0.1:8000';
  try {
    const r = await fetch(`${backend}/api/intelligence/preview/dashboard?${q}`, { cache: 'no-store' });
    return new NextResponse(await r.text(), { status: r.status, headers: { 'content-type': 'application/json' } });
  } catch {
    return NextResponse.json({ detail: 'The data service is offline.' }, { status: 502 });
  }
}
