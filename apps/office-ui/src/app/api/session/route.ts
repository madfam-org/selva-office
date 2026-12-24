import type { NextRequest } from 'next/server';
import { isPlatformAdminClaims } from '@/lib/madfam-admin';
import { SESSION_COOKIE, verifySessionToken } from '@/lib/verify-session';

/**
 * What a page may know about the person looking at it: their own id, and
 * whether they are a MADFAM platform administrator. The session cookie is
 * httpOnly, so browser code cannot read either from it; both come from the
 * verified token here.
 *
 * `platform_admin` decides what is shown, never what is allowed: every service
 * checks the role itself.
 */

export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest): Promise<Response> {
  const session = await verifySessionToken(request.cookies.get(SESSION_COOKIE)?.value);
  const headers = { 'Cache-Control': 'no-store' };
  if (session.status !== 'ok') {
    return Response.json({ error: 'unauthorized' }, { status: 401, headers });
  }
  return Response.json(
    {
      sub: session.claims.sub ?? null,
      platform_admin: session.kind === 'user' && isPlatformAdminClaims(session.claims),
    },
    { headers },
  );
}
