import { NextResponse, type NextRequest } from 'next/server';
import {
  CALLBACK_PATH,
  OAUTH_FLOW_COOKIE,
  constantTimeEqual,
  decodeFlowState,
  flowCookieOptions,
  getOrigin,
  januaClientId,
  januaIssuerUrl,
  safeRedirectPath,
} from '@/lib/janua-oauth';
import type { SignInError } from '@/lib/sign-in-errors';
import { SESSION_COOKIE, describeRefusedToken, verifySessionToken } from '@/lib/verify-session';

/** Browsers drop a cookie whose name and value are longer than this, silently. */
const MAX_COOKIE_BYTES = 4096;

function clearFlowCookie(response: NextResponse): NextResponse {
  response.cookies.set(OAUTH_FLOW_COOKIE, '', flowCookieOptions(0));
  response.headers.set('Cache-Control', 'no-store');
  return response;
}

/**
 * Back to /login, which explains the code. The details go to the server log with
 * `console`, because `logger` is silent in production builds.
 */
function loginError(origin: string, code: SignInError, ...details: unknown[]): NextResponse {
  // eslint-disable-next-line no-console
  console.error(`Janua sign-in failed: ${code}`, ...details);
  return clearFlowCookie(
    NextResponse.redirect(`${origin}/login?sso_error=${encodeURIComponent(code)}`),
  );
}

/**
 * GET /api/auth/callback/janua
 *
 * OAuth 2.0 Authorization Code callback with PKCE (public client).
 * 1. Requires the `state` parameter to match the value stored by
 *    /api/auth/login in the httpOnly flow cookie, then deletes the cookie
 * 2. Exchanges the authorization code using the stored PKCE verifier
 * 3. Checks the access token the way every protected page will. A token they
 *    would refuse sends people back to /login with no reason, over and over
 * 4. Stores it as an httpOnly session cookie
 * 5. Redirects to the stored same-origin post-login path
 */
export async function GET(request: NextRequest) {
  const url = request.nextUrl;
  const origin = getOrigin(request);
  const code = url.searchParams.get('code');
  const state = url.searchParams.get('state');
  const error = url.searchParams.get('error');

  if (error) {
    // Both come from the address, so only the known code reaches the page.
    return loginError(origin, error === 'access_denied' ? error : 'provider_error', {
      error: error.slice(0, 100),
      description: url.searchParams.get('error_description')?.slice(0, 200),
    });
  }

  if (!code) {
    return loginError(origin, 'missing_code');
  }

  const flow = decodeFlowState(request.cookies.get(OAUTH_FLOW_COOKIE)?.value);
  if (!flow || !state || !constantTimeEqual(state, flow.state)) {
    return loginError(origin, 'invalid_state');
  }

  const tokenParams = new URLSearchParams({
    grant_type: 'authorization_code',
    code,
    redirect_uri: `${origin}${CALLBACK_PATH}`,
    client_id: januaClientId(),
    code_verifier: flow.verifier,
  });

  let tokenData: { access_token: string; expires_in?: number };

  try {
    const tokenRes = await fetch(`${januaIssuerUrl()}/api/v1/oauth/token`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body: tokenParams,
      signal: AbortSignal.timeout(15_000),
      redirect: 'error',
    });

    if (!tokenRes.ok) {
      return loginError(origin, 'exchange_failed', tokenRes.status);
    }

    tokenData = await tokenRes.json();
  } catch (err) {
    return loginError(origin, 'provider_unreachable', err);
  }

  const token = tokenData?.access_token;
  if (!token) {
    return loginError(origin, 'exchange_failed', 'no access token in the answer');
  }

  const session = await verifySessionToken(token);
  if (session.status !== 'ok') {
    return loginError(origin, 'session_refused', describeRefusedToken(token));
  }
  if (SESSION_COOKIE.length + token.length > MAX_COOKIE_BYTES) {
    return loginError(origin, 'session_too_large', { characters: token.length });
  }

  const response = clearFlowCookie(
    NextResponse.redirect(`${origin}${safeRedirectPath(flow.redirect)}`),
  );

  // The office-ui middleware checks this cookie for protected routes.
  const expiresIn = tokenData.expires_in || 86400;
  response.cookies.set(SESSION_COOKIE, token, {
    httpOnly: true,
    secure: true,
    sameSite: 'lax',
    path: '/',
    maxAge: expiresIn,
  });

  return response;
}
