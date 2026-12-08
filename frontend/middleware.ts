import { NextRequest, NextResponse } from 'next/server';

/**
 * Shopify-embedded app host. Requests on this host are restricted to the
 * brand-only surface (no pricing, no shopper UI). Anything outside the
 * allowlist returns 404 so reviewers cannot reach off-platform billing pages
 * or unrelated routes from inside the Shopify admin iframe.
 */
const SHOPIFY_HOST = 'app.tryon.global';

const ALLOWED_PATH_PREFIXES = [
  '/app',
  '/size-app',
  '/brand',
  '/onboarding',
  '/login',
  '/signup',
  '/api/',
  '/auth/',
];

const STATIC_ASSET_RE = /\.(png|jpg|jpeg|gif|svg|webp|ico|woff2?|ttf|otf|css|js|map|json|glb|gltf|obj|mtl|txt|xml)$/i;

function isAllowed(path: string): boolean {
  if (path === '/') return true;
  return ALLOWED_PATH_PREFIXES.some((p) =>
    p.endsWith('/') ? path.startsWith(p) : path === p || path.startsWith(p + '/'),
  );
}

/**
 * tryon.global/api/* is rewritten to Railway (next.config.js), so Railway sees Vercel's egress
 * address, not the shopper's, and per-client rate limits would put every shopper in one
 * bucket. Pass the real client IP with a shared secret: the backend trusts X-TryOn-Client-IP
 * only when X-TryOn-Proxy-Secret == TRYON_PROXY_SECRET (backend/app/api/rate_limit.py).
 * Client-sent copies are removed first; the secret is server-only (not NEXT_PUBLIC_).
 * On Vercel, x-real-ip / x-forwarded-for come from Vercel's edge, which overwrites client
 * values. Without TRYON_PROXY_SECRET this adds nothing.
 */
function withClientIp(req: NextRequest): NextResponse {
  const headers = new Headers(req.headers);
  headers.delete('x-tryon-client-ip');
  headers.delete('x-tryon-proxy-secret');
  const secret = process.env.TRYON_PROXY_SECRET;
  const ip =
    req.headers.get('x-real-ip')?.trim() ||
    req.headers.get('x-forwarded-for')?.split(',')[0]?.trim() ||
    '';
  if (secret && ip) {
    headers.set('x-tryon-client-ip', ip);
    headers.set('x-tryon-proxy-secret', secret);
  }
  return NextResponse.next({ request: { headers } });
}

export function middleware(req: NextRequest) {
  // API calls are allowed on both hosts (see ALLOWED_PATH_PREFIXES); they only gain the
  // client-IP headers.
  if (req.nextUrl.pathname.startsWith('/api/')) {
    return withClientIp(req);
  }

  const host = (req.headers.get('host') || '').toLowerCase().split(':')[0];
  if (host !== SHOPIFY_HOST) {
    return NextResponse.next();
  }

  const path = req.nextUrl.pathname;

  if (STATIC_ASSET_RE.test(path)) {
    return NextResponse.next();
  }

  if (path === '/') {
    const url = req.nextUrl.clone();
    url.pathname = '/brand';
    return NextResponse.rewrite(url);
  }

  if (!isAllowed(path)) {
    return new NextResponse('Not Found', { status: 404 });
  }

  return NextResponse.next();
}

export const config = {
  matcher: ['/((?!_next/static|_next/image|favicon\\.ico|robots\\.txt).*)'],
};
