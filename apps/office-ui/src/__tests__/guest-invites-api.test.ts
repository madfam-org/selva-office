// @vitest-environment node
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { SignJWT, createLocalJWKSet, exportJWK, generateKeyPair, type JWTPayload, type KeyLike } from 'jose';
import { NextRequest } from 'next/server';

// Route Janua key lookups to a resolver the tests control (no network).
const keys = vi.hoisted(() => ({ resolve: null as null | ((...args: unknown[]) => unknown) }));
vi.mock('jose', async (importOriginal) => ({
  ...(await importOriginal<typeof import('jose')>()),
  createRemoteJWKSet: () => (...args: unknown[]) => keys.resolve!(...args),
}));

import { DELETE } from '../app/api/guest-invites/[id]/route';
import { GET, POST } from '../app/api/guest-invites/route';
import { middleware } from '../middleware';

const ISSUER = 'https://auth.example.test';
const ORG = '11111111-2222-4333-8444-555555555555';
const INVITE = 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee';
const JANUA = `${ISSUER}/api/v1/organizations/${ORG}/guest-invites`;

const fromJanua = {
  id: INVITE,
  token_prefix: 'k3yk3yk3',
  label: 'Board visit',
  max_uses: 5,
  use_count: 2,
  guest_ttl_hours: 4,
  room_id: null,
  expires_at: '2027-01-05T10:00:00+00:00',
  revoked: false,
  created_at: '2026-12-29T10:00:00+00:00',
};
const forTheBrowser = {
  id: INVITE,
  codePrefix: 'k3yk3yk3',
  label: 'Board visit',
  maxUses: 5,
  useCount: 2,
  visitHours: 4,
  expiresAt: '2027-01-05T10:00:00+00:00',
  revoked: false,
};
const wanted = { label: ' Board visit ', maxUses: 5, visitHours: 4, linkHours: 168 };

let signingKey: KeyLike;
const fetchMock = vi.fn();
const json = (body: unknown, status = 200) => Response.json(body, { status });

beforeAll(async () => {
  const pair = await generateKeyPair('RS256');
  signingKey = pair.privateKey;
  const jwk = { ...(await exportJWK(pair.publicKey)), kid: 'k', alg: 'RS256', use: 'sig' };
  const local = createLocalJWKSet({ keys: [jwk] });
  keys.resolve = (...args) => (local as (...a: unknown[]) => unknown)(...args);
});

beforeEach(() => {
  vi.stubEnv('NEXT_PUBLIC_JANUA_ISSUER_URL', ISSUER);
  vi.stubEnv('DEV_AUTH_BYPASS', '');
  vi.stubEnv('NEXT_PUBLIC_DEV_AUTH_BYPASS', '');
  vi.stubGlobal('fetch', fetchMock);
  vi.spyOn(console, 'warn').mockImplementation(() => {});
  fetchMock.mockReset();
});

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function token(claims: JWTPayload = {}, audience = 'selva-office'): Promise<string> {
  return new SignJWT({ sub: 'user-1', roles: ['admin'], org_id: ORG, ...claims })
    .setProtectedHeader({ alg: 'RS256', kid: 'k' })
    .setIssuedAt()
    .setIssuer(ISSUER)
    .setAudience(audience)
    .setExpirationTime('1h')
    .sign(signingKey);
}
const guestToken = () => token({ roles: ['guest'], type: 'guest_access' }, 'janua-platform');

function request(cookie?: string, init: { method?: string; body?: string; type?: string; path?: string } = {}) {
  const headers = new Headers();
  if (cookie) headers.set('cookie', `janua-session=${cookie}`);
  if (init.body !== undefined) headers.set('content-type', init.type ?? 'application/json');
  return new NextRequest(`https://selva.town${init.path ?? '/api/guest-invites'}`, {
    method: init.method,
    headers,
    body: init.body,
  });
}
const post = (cookie: string, body: unknown, type?: string) =>
  POST(request(cookie, { method: 'POST', body: JSON.stringify(body), type }));
const remove = (cookie: string, id: string) =>
  DELETE(request(cookie, { method: 'DELETE' }), { params: Promise.resolve({ id }) });

describe('/api/guest-invites', () => {
  it('lists the invitations of the organization in the session', async () => {
    fetchMock.mockResolvedValue(json({ invites: [{ ...fromJanua, token: 'whole-code' }], total: 1 }));
    const session = await token();
    // An organization named by the browser changes nothing.
    const response = await GET(request(session, { path: '/api/guest-invites?org_id=another' }));

    expect(response.status).toBe(200);
    expect(response.headers.get('cache-control')).toBe('no-store');
    expect(await response.json()).toEqual({ invites: [forTheBrowser] });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe(JANUA);
    expect(init).toMatchObject({ method: 'GET', cache: 'no-store', redirect: 'error' });
    expect(init.headers.Authorization).toBe(`Bearer ${session}`);
  });

  it('creates one and gives its code once', async () => {
    fetchMock.mockResolvedValue(
      json({ ...fromJanua, token: 'whole-code', invite_url: 'https://auth.example.test/guest?invite=whole-code' }, 201),
    );
    const response = await post(await token(), wanted);

    expect(response.status).toBe(201);
    expect(await response.json()).toEqual({ ...forTheBrowser, code: 'whole-code' });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe(JANUA);
    expect(JSON.parse(init.body)).toEqual({
      label: 'Board visit',
      max_uses: 5,
      guest_ttl_hours: 4,
      expires_in_hours: 168,
    });
  });

  it.each([
    ['no end date', { ...wanted, linkHours: undefined }],
    ['a link longer than Janua allows', { ...wanted, linkHours: 721 }],
    ['a visit longer than Janua allows', { ...wanted, visitHours: 25 }],
    ['a negative number of guests', { ...wanted, maxUses: -1 }],
    ['half a guest', { ...wanted, maxUses: 1.5 }],
    ['a label that is too long', { ...wanted, label: 'x'.repeat(256) }],
    ['a list', []],
    ['nothing', null],
  ])('refuses %s without asking Janua', async (_name, body) => {
    expect((await post(await token(), body)).status).toBe(400);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('refuses what a form on another site could send', async () => {
    expect((await post(await token(), wanted, 'text/plain')).status).toBe(400);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('revokes one by its id, and only by an id', async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }));
    const session = await token();
    expect((await remove(session, INVITE)).status).toBe(204);
    expect(fetchMock.mock.calls[0][0]).toBe(`${JANUA}/${INVITE}`);
    expect(fetchMock.mock.calls[0][1].method).toBe('DELETE');

    for (const id of ['..', `${INVITE}/../../members`, 'x']) {
      expect((await remove(session, id)).status).toBe(404);
    }
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('asks Janua nothing for a visitor, a guest or a person without an organization', async () => {
    expect((await GET(request())).status).toBe(401);
    expect((await GET(request('not-a-token'))).status).toBe(401);
    expect((await GET(request(await guestToken()))).status).toBe(403);
    expect((await post(await guestToken(), wanted)).status).toBe(403);
    expect((await remove(await guestToken(), INVITE)).status).toBe(403);
    expect((await GET(request(await token({ org_id: undefined })))).status).toBe(403);
    expect((await GET(request(await token({ org_id: '../../users' })))).status).toBe(403);
    expect(fetchMock).not.toHaveBeenCalled();
    expect((await middleware(request())).status).toBe(401);
  });

  it.each([
    [404, 403, 'not_administrator', 404, 'not_found'],
    [422, 400, 'invalid', 400, 'invalid'],
    [429, 429, 'busy', 429, 'busy'],
    [401, 503, 'unavailable', 503, 'unavailable'],
    [500, 503, 'unavailable', 503, 'unavailable'],
  ])('says what a %i from Janua means', async (status, list, listError, one, oneError) => {
    fetchMock.mockImplementation(async () => json({ detail: 'internal wording' }, status));
    const session = await token();
    for (const response of [await GET(request(session)), await post(session, wanted)]) {
      expect(response.status).toBe(list);
      expect(await response.json()).toEqual({ error: listError });
    }
    const response = await remove(session, INVITE);
    expect(response.status).toBe(one);
    expect(await response.json()).toEqual({ error: oneError });
  });

  it('says so when Janua cannot be reached', async () => {
    fetchMock.mockRejectedValue(new TypeError('fetch failed'));
    const response = await GET(request(await token()));
    expect(response.status).toBe(503);
    expect(await response.json()).toEqual({ error: 'unavailable' });
  });
});
