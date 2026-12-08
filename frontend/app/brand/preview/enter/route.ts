// Dev-only: /brand/preview/enter?key=<PREVIEW_ACCESS_KEY> sets the preview cookie and opens the preview.
import { NextRequest, NextResponse } from 'next/server';
import { MOCK_ENABLED } from '@/components/intelligence/source';
import { PREVIEW_COOKIE, previewKeyOk } from '../access';

export function GET(req: NextRequest) {
  const key = req.nextUrl.searchParams.get('key') ?? '';
  if (!MOCK_ENABLED || !previewKeyOk(key)) return new NextResponse('Not Found', { status: 404 });
  // Relative Location: behind a tunnel or on 127.0.0.1, req.url's host can differ from the one the
  // browser used, and the cookie would not follow the redirect.
  const res = new NextResponse(null, { status: 307, headers: { Location: '/brand/preview' } });
  res.cookies.set(PREVIEW_COOKIE, key, { httpOnly: true, sameSite: 'lax', secure: (req.headers.get('x-forwarded-proto') ?? req.nextUrl.protocol.replace(':', '')) === 'https', path: '/brand/preview', maxAge: 60 * 60 * 24 * 7 });
  return res;
}
