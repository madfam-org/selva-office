// @vitest-environment node
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  SignJWT,
  createLocalJWKSet,
  exportJWK,
  generateKeyPair,
  type JWTPayload,
  type JWTVerifyGetKey,
  type KeyLike,
} from 'jose';
import { NextRequest } from 'next/server';

// Route Janua key lookups to a resolver the tests control (no network).
const jwksState = vi.hoisted(() => ({
  resolver: null as null | ((...args: unknown[]) => unknown),
}));

vi.mock('jose', async (importOriginal) => {
  const actual = await importOriginal<typeof import('jose')>();
  return {
    ...actual,
    createRemoteJWKSet: () => (...args: unknown[]) => {
      if (!jwksState.resolver) throw new Error('JWKS resolver not configured');
      return jwksState.resolver(...args);
    },
  };
});

import { middleware } from '../middleware';
import { verifySessionToken } from '../lib/verify-session';
import { isPlatformAdminClaims } from '../lib/madfam-admin';
import { bundlesAccess } from '../app/bundles/access';
import { GET as proxyGet, POST as proxyPost } from '../app/api/nexus/[...path]/route';
import { GET as sessionGet } from '../app/api/session/route';
import { GET as oauthCallback } from '../app/api/auth/callback/janua/route';
import { OAUTH_FLOW_COOKIE, decodeFlowState, encodeFlowState, pkceChallenge } from '../lib/janua-oauth';

const ISSUER = 'https://auth.example.test';
const CLIENT_ID = 'office-client-test';
// Janua takes `aud` from the client's `audience` setting, so it is not the client id.
const API_AUDIENCE = 'selva-office';
const PLATFORM_AUDIENCE = 'janua-platform';
const KID = 'office-key-1';

let signingKey: KeyLike;
let otherKey: KeyLike;
let localJwks: JWTVerifyGetKey;

beforeAll(async () => {
  const pair = await generateKeyPair('RS256');
  signingKey = pair.privateKey;
  const jwk = await exportJWK(pair.publicKey);
  localJwks = createLocalJWKSet({ keys: [{ ...jwk, kid: KID, alg: 'RS256', use: 'sig' }] });
  otherKey = (await generateKeyPair('RS256')).privateKey;
});

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  vi.stubEnv('NEXT_PUBLIC_JANUA_ISSUER_URL', ISSUER);
  vi.stubEnv('NEXT_PUBLIC_JANUA_CLIENT_ID', CLIENT_ID);
  vi.stubEnv('NEXT_PUBLIC_API_URL', 'https://nexus.example.test');
  vi.stubEnv('DEV_AUTH_BYPASS', '');
  vi.stubEnv('NEXT_PUBLIC_DEV_AUTH_BYPASS', '');
  jwksState.resolver = (...args: unknown[]) =>
    (localJwks as (...a: unknown[]) => unknown)(...args);
  fetchMock = vi.fn(async () =>
    new Response(JSON.stringify({ ok: true }), {
      status: 200,
      headers: { 'Content-Type': 'application/json', 'Set-Cookie': 'upstream=1' },
    }),
  );
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

interface TokenOptions {
  claims?: JWTPayload;
  key?: KeyLike;
  issuer?: string;
  audience?: string;
  expiresIn?: string | number;
}

function token(opts: TokenOptions = {}): Promise<string> {
  return new SignJWT({ sub: 'user-1', roles: ['member'], ...opts.claims })
    .setProtectedHeader({ alg: 'RS256', kid: KID })
    .setIssuedAt()
    .setIssuer(opts.issuer ?? ISSUER)
    .setAudience(opts.audience ?? API_AUDIENCE)
    .setExpirationTime(opts.expiresIn ?? '1h')
    .sign(opts.key ?? signingKey);
}

function guestToken(claims: JWTPayload = {}): Promise<string> {
  return token({
    audience: PLATFORM_AUDIENCE,
    claims: { roles: ['guest'], type: 'guest_access', org_id: 'org-1', ...claims },
  });
}

function unsigned(payload: JWTPayload): string {
  const enc = (o: object) => Buffer.from(JSON.stringify(o)).toString('base64url');
  return `${enc({ alg: 'none', typ: 'JWT' })}.${enc(payload)}.`;
}

function req(path: string, opts: { cookie?: string; authorization?: string; method?: string; body?: string } = {}) {
  const headers = new Headers({ host: 'app.selva.town' });
  if (opts.cookie !== undefined) headers.set('cookie', `janua-session=${opts.cookie}`);
  if (opts.authorization) headers.set('authorization', opts.authorization);
  if (opts.body) headers.set('content-type', 'application/json');
  return new NextRequest(new URL(path, 'https://app.selva.town'), {
    headers,
    method: opts.method,
    body: opts.body,
  });
}

const passed = (res: Response) => res.headers.get('x-middleware-next') === '1';

function expectLogin(res: Response, redirect: string) {
  expect(res.status).toBe(307);
  const loc = new URL(res.headers.get('location')!);
  expect(loc.pathname).toBe('/login');
  expect(loc.searchParams.get('redirect')).toBe(redirect);
}

function ctx(path: string[]) {
  return { params: Promise.resolve({ path }) };
}

describe('Office sign-in entry', () => {
  const entry = '/office?sso=1';
  const appOrigin = new URL(req('/office').url).origin;

  beforeEach(() => {
    vi.stubEnv('NEXT_PUBLIC_APP_URL', appOrigin);
  });

  it('admits verified sessions without requesting a new identity or changing guest access', async () => {
    for (const cookie of [await token(), await guestToken()]) {
      const res = await middleware(req(entry, { cookie }));
      expect(passed(res)).toBe(true);
      expect(res.headers.has('location')).toBe(false);
      expect(res.headers.has('set-cookie')).toBe(false);
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('starts one normal PKCE flow and finishes on the verified office path', async () => {
    const start = await middleware(req(entry));
    const authorize = new URL(start.headers.get('location')!);
    expect(authorize.origin + authorize.pathname).toBe(`${ISSUER}/api/v1/oauth/authorize`);
    expect(authorize.searchParams.get('prompt')).toBeNull();
    expect(authorize.searchParams.get('code_challenge_method')).toBe('S256');
    expect(authorize.searchParams.get('redirect_uri')).toBe(`${appOrigin}/api/auth/callback/janua`);
    const encoded = start.cookies.get(OAUTH_FLOW_COOKIE)!.value;
    const flow = decodeFlowState(encoded)!;
    expect(flow.redirect).toBe('/office');
    expect(authorize.searchParams.get('state')).toBe(flow.state);
    expect(authorize.searchParams.get('code_challenge')).toBe(await pkceChallenge(flow.verifier));
    expect(authorize.search).not.toContain(flow.verifier);
    expect(start.headers.get('cache-control')).toBe('no-store');

    const callback = req(`/api/auth/callback/janua?code=example&state=${flow.state}`);
    callback.cookies.set(OAUTH_FLOW_COOKIE, encoded);
    fetchMock.mockResolvedValueOnce(Response.json({ access_token: await token(), expires_in: 3600 }));
    const completed = await oauthCallback(callback);
    expect(completed.headers.get('location')).toBe(`${appOrigin}/office`);
    expect(completed.headers.get('cache-control')).toBe('no-store');
    const cookie = completed.cookies.get('janua-session')!;
    expect(cookie).toMatchObject({ httpOnly: true, secure: true, sameSite: 'lax' });
    expect(passed(await middleware(req('/office', { cookie: cookie.value })))).toBe(true);
    // If a browser drops the cookie, there must be no second authorization.
    expectLogin(await middleware(req('/office')), '/office');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('requires authorization for an expired app session without forwarding its token', async () => {
    const cookie = await token({ expiresIn: Math.floor(Date.now() / 1000) - 3600 });
    const start = await middleware(req(entry, { cookie }));
    expect(new URL(start.headers.get('location')!).origin).toBe(ISSUER);
    expect(start.headers.get('location')).not.toContain(cookie);
    expect(start.cookies.has('janua-session')).toBe(false);
  });

  it.each([
    ['purpose', 'prefetch'],
    ['sec-purpose', 'prefetch;prerender'],
    ['next-router-prefetch', '1'],
    ['rsc', '1'],
    ['sec-fetch-dest', 'iframe'],
    ['sec-fetch-mode', 'cors'],
    ['x-forwarded-host', 'other.example.test'],
    ['x-forwarded-proto', 'http'],
    ['host', 'other.example.test'],
  ])('does not initiate OAuth for %s=%s', async (header, value) => {
    const request = req(entry);
    request.headers.set(header, value);
    const res = await middleware(request);
    expectLogin(res, '/office');
    expect(res.headers.has('set-cookie')).toBe(false);
  });

  it('keeps manual recovery, in-progress flows and non-document requests out of automatic sign-in', async () => {
    const pending = req(entry);
    pending.cookies.set(OAUTH_FLOW_COOKIE, 'pending');
    const response = await middleware(pending);
    expectLogin(response, '/office');
    expect(response.headers.has('set-cookie')).toBe(false);
    expectLogin(await middleware(req(entry, { method: 'POST' })), '/office');
    expectLogin(await middleware(req(`${entry}&redirect=//other.example.test`)), '/office');
    expectLogin(await middleware(req(`${entry}&sso_error=access_denied`)), '/office');
    expect(passed(await middleware(req('/login?sso=1&sso_error=access_denied')))).toBe(true);
    vi.stubEnv('NEXT_PUBLIC_JANUA_ISSUER_URL', '');
    expectLogin(await middleware(req(entry)), '/office');
  });
});

describe('office-ui middleware session verification', () => {
  it('keeps public paths open', async () => {
    for (const path of ['/login', '/demo', '/guest', '/pricing', '/api/health', '/api/auth/login']) {
      expect(passed(await middleware(req(path)))).toBe(true);
    }
  });

  it('redirects a protected page without a token to /login with path and query', async () => {
    expectLogin(await middleware(req('/office?room=2')), '/office?room=2');
  });

  it('answers protected API paths without a token with 401 JSON', async () => {
    const res = await middleware(req('/api/nexus/api/v1/agents'));
    expect(res.status).toBe(401);
    expect(await res.json()).toMatchObject({ error: 'unauthorized' });
  });

  it('does not accept an Authorization header in place of the session cookie', async () => {
    expectLogin(await middleware(req('/office', { authorization: 'Bearer garbage' })), '/office');
    expectLogin(
      await middleware(req('/office', { authorization: `Bearer ${await token()}` })),
      '/office',
    );
  });

  it('denies malformed, unsigned, foreign-key, expired, wrong-issuer and wrong-audience tokens', async () => {
    const bad = [
      'not-a-jwt',
      unsigned({ sub: 'x', roles: ['admin'], iss: ISSUER, aud: API_AUDIENCE, exp: 9999999999 }),
      await token({ key: otherKey }),
      await token({ expiresIn: Math.floor(Date.now() / 1000) - 3600 }),
      await token({ issuer: 'https://other.example.test' }),
      await token({ audience: 'another-client' }),
      await token({ audience: CLIENT_ID }), // nexus-api refuses this one too
    ];
    for (const cookie of bad) {
      expectLogin(await middleware(req('/office', { cookie })), '/office');
    }
  });

  it('denies the request when key resolution throws', async () => {
    jwksState.resolver = () => {
      throw new Error('JWKS endpoint unreachable');
    };
    expectLogin(await middleware(req('/office', { cookie: await token() })), '/office');
  });

  it('does not clear the cookie on a denied request (the /demo session lives there)', async () => {
    const res = await middleware(req('/office', { cookie: unsigned({ org_id: 'demo-public', roles: ['demo'] }) }));
    expect(res.headers.get('set-cookie')).toBeNull();
  });

  it('lets a verified user token through', async () => {
    expect(passed(await middleware(req('/office', { cookie: await token() })))).toBe(true);
  });

  it('lets a verified Janua guest token through', async () => {
    expect(passed(await middleware(req('/office', { cookie: await guestToken() })))).toBe(true);
  });
});

describe('verifySessionToken', () => {
  it('classifies tokens for the Selva API as user sessions', async () => {
    const result = await verifySessionToken(await token({ claims: { roles: ['member'] } }));
    expect(result).toMatchObject({ status: 'ok', kind: 'user', roles: ['member'] });
  });

  it('accepts the platform audience only for an exact guest grant', async () => {
    expect(await verifySessionToken(await guestToken())).toMatchObject({ status: 'ok', kind: 'guest', roles: ['guest'] });
    expect(await verifySessionToken(await guestToken({ roles: ['guest', 'admin'] }))).toEqual({
      status: 'unauthenticated',
    });
    expect(await verifySessionToken(await guestToken({ type: 'access' }))).toEqual({
      status: 'unauthenticated',
    });
  });

  it('requires exp', async () => {
    const noExp = await new SignJWT({ sub: 'u' })
      .setProtectedHeader({ alg: 'RS256', kid: KID })
      .setIssuer(ISSUER)
      .setAudience(API_AUDIENCE)
      .sign(signingKey);
    expect(await verifySessionToken(noExp)).toEqual({ status: 'unauthenticated' });
  });

  it('requires the audience in JANUA_AUDIENCE when it is set', async () => {
    vi.stubEnv('JANUA_AUDIENCE', 'selva-elsewhere');
    expect(await verifySessionToken(await token())).toEqual({ status: 'unauthenticated' });
    expect(await verifySessionToken(await token({ audience: 'selva-elsewhere' }))).toMatchObject({
      status: 'ok',
    });
  });

  it('honours the development flag only under NODE_ENV=development', async () => {
    vi.stubEnv('DEV_AUTH_BYPASS', 'true');
    vi.stubEnv('NODE_ENV', 'production');
    expect(await verifySessionToken('dev.token.')).toEqual({ status: 'unauthenticated' });
    vi.stubEnv('NODE_ENV', 'development');
    expect(await verifySessionToken('dev.token.')).toMatchObject({ status: 'ok' });
    expect(await verifySessionToken(undefined)).toEqual({ status: 'unauthenticated' });
  });
});

describe('platform admin predicate', () => {
  it('does not treat a bare organization admin role as a platform admin', () => {
    expect(isPlatformAdminClaims({ roles: ['admin'] })).toBe(false);
    expect(isPlatformAdminClaims({ roles: ['owner', 'admin'], email: 'someone@example.com' })).toBe(false);
  });

  it('accepts only Janua is_admin exactly true', () => {
    expect(isPlatformAdminClaims({ roles: ['superadmin'] })).toBe(false);
    expect(isPlatformAdminClaims({ email: 'admin@example.com' })).toBe(false);
    expect(isPlatformAdminClaims({ is_admin: true })).toBe(true);
    expect(isPlatformAdminClaims({ is_admin: 'true' })).toBe(false);
  });
});

describe('bundlesAccess', () => {
  it('returns unauthenticated for missing or invalid tokens', async () => {
    expect(await bundlesAccess(undefined)).toBe('unauthenticated');
    expect(await bundlesAccess(unsigned({ roles: ['superadmin'], exp: 9999999999 }))).toBe('unauthenticated');
    expect(await bundlesAccess(await token({ key: otherKey, claims: { is_admin: true } }))).toBe(
      'unauthenticated',
    );
  });

  it('returns forbidden for verified non-operators, including organization admins and guests', async () => {
    expect(await bundlesAccess(await token({ claims: { roles: ['member'] } }))).toBe('forbidden');
    expect(await bundlesAccess(await token({ claims: { roles: ['admin'] } }))).toBe('forbidden');
    expect(await bundlesAccess(await token({ claims: { roles: ['superadmin'] } }))).toBe('forbidden');
    expect(await bundlesAccess(await guestToken())).toBe('forbidden');
  });

  it('returns ok for verified platform operators', async () => {
    expect(await bundlesAccess(await token({ claims: { is_admin: true } }))).toBe('ok');
  });
});

describe('/api/nexus proxy', () => {
  it('forwards a verified session to Nexus with the token as a Bearer header', async () => {
    const session = await token();
    const res = await proxyGet(
      req('/api/nexus/api/v1/agents?limit=5', { cookie: session }),
      ctx(['api', 'v1', 'agents']),
    );

    expect(res.status).toBe(200);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [target, init] = fetchMock.mock.calls[0] as [URL, RequestInit];
    expect(target.toString()).toBe('https://nexus.example.test/api/v1/agents?limit=5');
    const headers = init.headers as Headers;
    expect(headers.get('authorization')).toBe(`Bearer ${session}`);
    expect(headers.get('cookie')).toBeNull();
    expect(init.redirect).toBe('manual');
    expect(res.headers.get('set-cookie')).toBeNull();
  });

  it('forwards method and body', async () => {
    const session = await token();
    await proxyPost(
      req('/api/nexus/api/v1/swarms/dispatch', { cookie: session, method: 'POST', body: '{"a":1}' }),
      ctx(['api', 'v1', 'swarms', 'dispatch']),
    );
    const [, init] = fetchMock.mock.calls[0] as [URL, RequestInit];
    expect(init.method).toBe('POST');
    expect(new TextDecoder().decode(init.body as ArrayBuffer)).toBe('{"a":1}');
  });

  it('returns 401 without calling Nexus when the session does not verify', async () => {
    for (const cookie of [undefined, 'garbage', await token({ key: otherKey })]) {
      const res = await proxyGet(req('/api/nexus/api/v1/agents', { cookie }), ctx(['api', 'v1', 'agents']));
      expect(res.status).toBe(401);
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('only forwards /api/v1 paths without dot segments', async () => {
    const session = await token();
    for (const path of [['health'], ['api', 'v2', 'x'], ['api', 'v1', '..', 'admin'], ['api', 'v1', 'a/b']]) {
      const res = await proxyGet(req('/api/nexus/x', { cookie: session }), ctx(path));
      expect(res.status).toBe(404);
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('answers 502 when Nexus is unreachable', async () => {
    fetchMock.mockRejectedValueOnce(new Error('ECONNREFUSED'));
    const res = await proxyGet(req('/api/nexus/api/v1/agents', { cookie: await token() }), ctx(['api', 'v1', 'agents']));
    expect(res.status).toBe(502);
  });

  const redirectTo = (location: string, status = 307) =>
    new Response(null, { status, headers: { location } });

  it('asks again with the trailing slash that Nexus wants, and keeps the body', async () => {
    fetchMock.mockResolvedValueOnce(redirectTo('http://nexus.example.test/api/v1/schedules/?limit=5'));
    const res = await proxyPost(
      req('/api/nexus/api/v1/schedules?limit=5', {
        cookie: await token(),
        method: 'POST',
        body: '{"a":1}',
      }),
      ctx(['api', 'v1', 'schedules']),
    );

    expect(res.status).toBe(200);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    const [target, init] = fetchMock.mock.calls[1] as [URL, RequestInit];
    // The scheme of our own upstream, not the one in the redirect.
    expect(target.toString()).toBe('https://nexus.example.test/api/v1/schedules/?limit=5');
    expect(init.method).toBe('POST');
    expect(new TextDecoder().decode(init.body as ArrayBuffer)).toBe('{"a":1}');
  });

  it('never sends the token to the host a redirect names', async () => {
    const cookie = await token();
    fetchMock.mockResolvedValueOnce(redirectTo('https://elsewhere.example/api/v1/agents/'));
    await proxyGet(req('/api/nexus/api/v1/agents', { cookie }), ctx(['api', 'v1', 'agents']));
    for (const [target] of fetchMock.mock.calls as [URL][]) {
      expect(target.origin).toBe('https://nexus.example.test');
    }

    // Any other path is not the slash case: nothing is asked again.
    fetchMock.mockClear();
    fetchMock.mockResolvedValueOnce(redirectTo('https://elsewhere.example/other'));
    await proxyGet(req('/api/nexus/api/v1/agents', { cookie }), ctx(['api', 'v1', 'agents']));
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('asks again only once', async () => {
    fetchMock.mockImplementation(async () => redirectTo('/api/v1/agents/'));
    const res = await proxyGet(
      req('/api/nexus/api/v1/agents', { cookie: await token() }),
      ctx(['api', 'v1', 'agents']),
    );
    expect(res.status).toBe(307);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});

describe('signing in', () => {
  const flow = { state: 's'.repeat(43), verifier: 'v'.repeat(43), redirect: '/office' };

  function signIn(accessToken: string): Promise<Response> {
    fetchMock.mockResolvedValueOnce(Response.json({ access_token: accessToken, expires_in: 3600 }));
    return oauthCallback(
      new NextRequest(
        new URL(`/api/auth/callback/janua?code=abc&state=${flow.state}`, 'https://app.selva.town'),
        { headers: { cookie: `${OAUTH_FLOW_COOKIE}=${encodeFlowState(flow)}` } },
      ),
    );
  }

  it('opens the page that was asked for', async () => {
    const res = await signIn(await token());
    expect(new URL(res.headers.get('location')!).pathname).toBe('/office');
    const cookie = res.headers.get('set-cookie')!.match(/janua-session=([^;]+)/)![1];
    expect(passed(await middleware(req('/office', { cookie })))).toBe(true);
  });

  it('says so, and logs both audiences, when the office would refuse the token', async () => {
    const log = vi.spyOn(console, 'error').mockImplementation(() => {});
    const refused = await token({
      audience: 'janua.example',
      claims: { sub: 'user-7', email: 'a@example.test' },
    });
    const res = await signIn(refused);

    const location = new URL(res.headers.get('location')!);
    expect(location.pathname).toBe('/login');
    expect(location.searchParams.get('sso_error')).toBe('session_refused');
    expect(res.headers.get('set-cookie')).not.toMatch(/janua-session=/);

    const logged = JSON.stringify(log.mock.calls);
    expect(logged).toContain('"aud":"janua.example"');
    expect(logged).toContain(`"aud":"${API_AUDIENCE}"`);
    for (const secret of [refused, 'user-7', 'a@example.test']) expect(logged).not.toContain(secret);
    log.mockRestore();
  });

  it('says so when the browser would drop the cookie', async () => {
    const log = vi.spyOn(console, 'error').mockImplementation(() => {});
    const res = await signIn(await token({ claims: { groups: 'x'.repeat(4000) } }));
    expect(new URL(res.headers.get('location')!).searchParams.get('sso_error')).toBe('session_too_large');
    expect(res.headers.get('set-cookie')).not.toMatch(/janua-session=/);
    log.mockRestore();
  });
});

describe('/api/session', () => {
  it('tells a signed-in person their id, whether they are a platform administrator, and nothing else', async () => {
    const res = await sessionGet(
      req('/api/session', { cookie: await token({ claims: { sub: 'user-7', email: 'a@example.test' } }) }),
    );
    expect(res.status).toBe(200);
    expect(res.headers.get('cache-control')).toBe('no-store');
    expect(await res.json()).toEqual({ sub: 'user-7', platform_admin: false });
  });

  it('names a platform administrator only for is_admin exactly true on a user session', async () => {
    const answer = async (cookie: string) =>
      (await (await sessionGet(req('/api/session', { cookie }))).json()).platform_admin;

    expect(await answer(await token({ claims: { is_admin: true } }))).toBe(true);

    // The administrator of a customer's organization carries the bare role name.
    expect(await answer(await token({ claims: { roles: ['admin'] } }))).toBe(false);
    expect(await answer(await token({ claims: { is_admin: 'true' } }))).toBe(false);
    expect(await answer(await guestToken({ is_admin: true }))).toBe(false);
  });

  it('recognizes an administrator from the cookie a real sign-in leaves', async () => {
    const flow = { state: 's'.repeat(43), verifier: 'v'.repeat(43), redirect: '/atrium' };
    fetchMock.mockResolvedValueOnce(
      Response.json({ access_token: await token({ claims: { is_admin: true } }), expires_in: 3600 }),
    );
    const signedIn = await oauthCallback(
      new NextRequest(
        new URL(`/api/auth/callback/janua?code=abc&state=${flow.state}`, 'https://app.selva.town'),
        { headers: { cookie: `${OAUTH_FLOW_COOKIE}=${encodeFlowState(flow)}` } },
      ),
    );

    const session = signedIn.cookies.get('janua-session');
    expect(session?.httpOnly).toBe(true); // so no script can read it
    const res = await sessionGet(req('/api/session', { cookie: session!.value }));
    expect(await res.json()).toEqual({ sub: 'user-1', platform_admin: true });
  });

  it('answers 401 when the session does not verify', async () => {
    for (const cookie of [undefined, 'garbage', await token({ key: otherKey })]) {
      const res = await sessionGet(req('/api/session', { cookie }));
      expect(res.status).toBe(401);
    }
  });
});
