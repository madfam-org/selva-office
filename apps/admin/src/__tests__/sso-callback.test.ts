// @vitest-environment node
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { jwtVerify, type JWTPayload } from 'jose';
import { NextRequest } from 'next/server';
import { GET } from '../app/api/auth/callback/route';
import { adminRolesFromJanuaClaims } from '../lib/verify-session';

const ISSUER = 'https://auth.example.test';
const CLIENT_ID = 'autoswarm-office';
const SECRET = 'test-session-secret-0123456789abcdef';

/** Janua access tokens are RS256; the callback only decodes them. */
function accessToken(payload: JWTPayload): string {
  const enc = (o: object) => Buffer.from(JSON.stringify(o)).toString('base64url');
  return `${enc({ alg: 'RS256', typ: 'JWT' })}.${enc(payload)}.sig`;
}

let fetchMock: ReturnType<typeof vi.fn>;

function stubJanua(claims: JWTPayload, userinfoSub = 'user-1') {
  fetchMock.mockImplementation(async (url: string) => {
    if (url.endsWith('/api/v1/oauth/token')) {
      return Response.json({
        access_token: accessToken({ sub: 'user-1', aud: 'janua.dev', ...claims }),
        token_type: 'Bearer',
        expires_in: 3600,
      });
    }
    if (url.endsWith('/api/v1/oauth/userinfo')) {
      return Response.json({ sub: userinfoSub, email: 'ops@example.test', name: 'Ops' });
    }
    throw new Error(`unexpected fetch ${url}`);
  });
}

function callback(origin = 'https://admin.example.test'): NextRequest {
  return new NextRequest(`${origin}/api/auth/callback?code=c0de&state=st4te`, {
    headers: { cookie: 'oauth_state=st4te; oauth_code_verifier=v3rifier; oauth_redirect=%2Fbilling' },
  });
}

/** A redirect's Location, which must be a same-site path, never an absolute URL. */
function location(res: Response): URL {
  const value = res.headers.get('location')!;
  expect(value.startsWith('/')).toBe(true);
  expect(value.startsWith('//')).toBe(false);
  return new URL(value, 'https://browser.invalid');
}

async function sessionClaims(res: Response & { cookies: { get(name: string): { value: string } | undefined } }) {
  const token = res.cookies.get('janua-session')?.value;
  expect(token).toBeTruthy();
  const { payload } = await jwtVerify(token!, new TextEncoder().encode(SECRET), { issuer: 'selva-admin' });
  return payload;
}

beforeEach(() => {
  vi.stubEnv('NEXT_PUBLIC_JANUA_BASE_URL', ISSUER);
  vi.stubEnv('JANUA_CLIENT_ID', CLIENT_ID);
  vi.stubEnv('JANUA_SECRET_KEY', SECRET);
  fetchMock = vi.fn();
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

describe('adminRolesFromJanuaClaims', () => {
  it.each([
    [{ is_admin: true }, ['admin']],
    [{ is_admin: true, roles: ['member'] }, ['admin']],
  ])('grants the console for %j', (claims, expected) => {
    expect(adminRolesFromJanuaClaims(claims)).toEqual(expected);
  });

  it.each([
    [{ roles: ['selva:admin'], org_id: 'platform-org' }, ['admin']],
    [{ roles: 'member,selva:admin', org_id: 'platform-org' }, ['admin']],
    [{ roles: ['selva:admin'], org_id: 'tenant-org' }, []],
    [{ roles: ['selva:admin'] }, []],
  ])('limits the selva:admin grant to the platform organization: %j', (claims, expected) => {
    vi.stubEnv('PLATFORM_ORG_ID', 'platform-org');
    expect(adminRolesFromJanuaClaims(claims as JWTPayload)).toEqual(expected);
  });

  it('refuses the selva:admin grant when no platform organization is configured', () => {
    vi.stubEnv('PLATFORM_ORG_ID', '');
    expect(adminRolesFromJanuaClaims({ roles: ['selva:admin'], org_id: 'any' })).toEqual([]);
  });

  it.each([
    {},
    { roles: ['admin'] },
    { roles: ['owner', 'admin'] },
    { role: 'admin' },
    { is_admin: 'true' },
    { is_admin: false, roles: ['hcm:admin'] },
  ])('refuses %j (organization roles are not Selva roles)', (claims) => {
    expect(adminRolesFromJanuaClaims(claims as JWTPayload)).toEqual([]);
  });
});

describe('GET /api/auth/callback', () => {
  it('exchanges the code with the configured client and signs an admin session for a platform admin', async () => {
    stubJanua({ is_admin: true, roles: ['member'], org_id: 'org-1' });

    const res = await GET(callback());

    expect(res.status).toBe(307);
    expect(location(res).pathname).toBe('/billing');
    const tokenBody = new URLSearchParams(fetchMock.mock.calls[0][1].body as URLSearchParams);
    expect(tokenBody.get('client_id')).toBe(CLIENT_ID);
    expect(tokenBody.get('code_verifier')).toBe('v3rifier');
    const claims = await sessionClaims(res);
    expect(claims).toMatchObject({ sub: 'user-1', roles: ['admin'], org_id: 'org-1', email: 'ops@example.test' });
    expect(res.cookies.get('janua-access-token')?.value).toBeTruthy();
  });

  it('signs a session without the admin role for an organization admin', async () => {
    stubJanua({ roles: ['owner', 'admin'] });

    const res = await GET(callback());

    expect(res.status).toBe(307);
    expect((await sessionClaims(res)).roles).toEqual([]);
  });

  it('never names the address the server listens on in a redirect', async () => {
    // The standalone server sees its own listen address as the request URL.
    stubJanua({ is_admin: true });

    const signedIn = await GET(callback('https://0.0.0.0:3000'));
    expect(signedIn.headers.get('location')).toBe('/billing');

    fetchMock.mockReset();
    stubJanua({ is_admin: true }, 'someone-else');
    const refused = await GET(callback('https://0.0.0.0:3000'));
    expect(refused.headers.get('location')).not.toContain('0.0.0.0');
    expect(location(refused).pathname).toBe('/login');
  });

  it('refuses a token whose subject differs from userinfo', async () => {
    stubJanua({ is_admin: true }, 'someone-else');

    const res = await GET(callback());

    const target = location(res);
    expect(target.pathname).toBe('/login');
    expect(target.searchParams.get('error')).toBe('Failed to retrieve user information');
    expect(res.cookies.get('janua-session')).toBeUndefined();
  });
});
