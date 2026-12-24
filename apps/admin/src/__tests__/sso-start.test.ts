// @vitest-environment node
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { NextRequest } from 'next/server';
import { GET } from '../app/api/auth/sso/route';

async function authorizeUrl(query: string): Promise<{ url: URL; redirect: string | undefined }> {
  const res = await GET(new NextRequest(`https://admin.example.test/api/auth/sso${query}`));
  return {
    url: new URL(res.headers.get('location')!),
    redirect: res.cookies.get('oauth_redirect')?.value,
  };
}

beforeEach(() => {
  vi.stubEnv('NEXT_PUBLIC_JANUA_BASE_URL', 'https://auth.example.test');
});

afterEach(() => {
  vi.unstubAllEnvs();
});

describe('SSO start', () => {
  it('lets Janua reuse the signed-in account by default', async () => {
    const { url } = await authorizeUrl('?redirect=%2Fagents');
    expect(url.pathname).toBe('/api/v1/oauth/authorize');
    expect(url.searchParams.has('prompt')).toBe(false);
  });

  it('asks for the account chooser when switching, and keeps the destination', async () => {
    const { url, redirect } = await authorizeUrl('?switch=1&redirect=%2Fagents');
    expect(url.searchParams.get('prompt')).toBe('select_account');
    expect(redirect).toBe('/agents');
  });

  it('takes no other prompt from the address', async () => {
    const { url } = await authorizeUrl('?switch=none&prompt=none');
    expect(url.searchParams.has('prompt')).toBe(false);
  });

  it('never leaves the site after switching', async () => {
    const { redirect } = await authorizeUrl('?switch=1&redirect=https%3A%2F%2Fevil.example');
    expect(redirect).toBe('/');
  });
});
