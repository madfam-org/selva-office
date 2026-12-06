import { NextResponse } from 'next/server';

/**
 * A redirect to a path on this site, sent with a relative `Location` header.
 *
 * In the standalone server a route handler's `request.url` names the address
 * the server listens on (`0.0.0.0:3000` in the image), not the host the
 * browser used, so an absolute URL built from it sends the browser to an
 * address it cannot reach. A relative `Location` is resolved by the browser
 * against the URL it actually requested.
 *
 * `path` must already be a same-site path (see `safeRedirectPath`).
 */
export function redirectToPath(path: string): NextResponse {
  if (!path.startsWith('/') || path.startsWith('//')) {
    throw new Error('redirectToPath expects a same-site path');
  }
  return new NextResponse(null, { status: 307, headers: { Location: path } });
}
