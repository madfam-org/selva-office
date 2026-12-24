import type { NextRequest } from 'next/server';
import { SESSION_COOKIE, verifySessionToken } from '@/lib/verify-session';

/**
 * The signed-in person's own id. The session cookie is httpOnly, so browser
 * code cannot read it, and needs the id to say "you" where the API records who
 * created or approved something.
 */

export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest): Promise<Response> {
  const session = await verifySessionToken(request.cookies.get(SESSION_COOKIE)?.value);
  const headers = { 'Cache-Control': 'no-store' };
  if (session.status !== 'ok') {
    return Response.json({ error: 'unauthorized' }, { status: 401, headers });
  }
  return Response.json({ sub: session.claims.sub ?? null }, { headers });
}
