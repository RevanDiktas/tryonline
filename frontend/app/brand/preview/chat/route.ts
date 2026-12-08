// Dev-only: forwards the preview chat to the local backend (POST /api/intelligence/preview/chat),
// server to server, so the browser never talks to the backend and no key reaches the client.
// 404 in every production build, and without the preview cookie when PREVIEW_ACCESS_KEY is set.
import { NextRequest, NextResponse } from 'next/server';
import { MOCK_ENABLED } from '@/components/intelligence/source';
import { PREVIEW_COOKIE, previewKeyOk } from '../access';

export async function POST(req: NextRequest) {
  if (!MOCK_ENABLED || !previewKeyOk(req.cookies.get(PREVIEW_COOKIE)?.value)) {
    return NextResponse.json({ detail: 'Not Found' }, { status: 404 });
  }
  const backend = process.env.PREVIEW_BACKEND_URL || 'http://127.0.0.1:8000';
  try {
    const r = await fetch(`${backend}/api/intelligence/preview/chat`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: await req.text(),
      cache: 'no-store',
    });
    const body = await r.text();
    return new NextResponse(body, { status: r.status, headers: { 'content-type': 'application/json' } });
  } catch {
    return NextResponse.json({ detail: 'The assistant is offline.' }, { status: 502 });
  }
}
