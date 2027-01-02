import type { NextRequest } from 'next/server';
import { getOrigin, startJanuaLogin } from '@/lib/janua-oauth';

/**
 * GET /api/auth/login?redirect=/office
 *
 * Starts the Janua authorization-code + PKCE flow. The `state` value and the
 * PKCE verifier stay server-side in an httpOnly cookie that the callback
 * checks before exchanging the code.
 */
export async function GET(request: NextRequest) {
  return startJanuaLogin(getOrigin(request), request.nextUrl.searchParams.get('redirect'));
}
