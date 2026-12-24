import { afterEach, beforeEach, describe, it, expect, vi } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';
import { isMadfamAdminClaims } from '@/lib/madfam-admin';
import { useIsMadfamAdmin } from '../useIsMadfamAdmin';

describe('useIsMadfamAdmin: the server says who is an administrator', () => {
  const fetchMock = vi.fn<typeof fetch>();

  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    document.cookie = 'janua-session=; path=/; max-age=0';
  });

  /** Renders the hook, lets the answer arrive, and returns what it settled on. */
  async function settled(): Promise<boolean> {
    const { result } = renderHook(() => useIsMadfamAdmin());
    expect(result.current).toBe(false); // never before the answer
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    await new Promise((resolve) => setTimeout(resolve, 0));
    await waitFor(() => undefined);
    return result.current;
  }

  it('is true for an administrator whose session cookie no script can read', async () => {
    expect(document.cookie).not.toContain('janua-session');
    fetchMock.mockResolvedValue(Response.json({ sub: 'u-1', platform_admin: true }));
    const { result } = renderHook(() => useIsMadfamAdmin());
    expect(result.current).toBe(false);
    await waitFor(() => expect(result.current).toBe(true));
    expect(fetchMock.mock.calls[0]?.[0]).toBe('/api/session');
  });

  it('is false for everyone else, and for any answer it does not recognize', async () => {
    for (const body of [
      { sub: 'u-2', platform_admin: false },
      { sub: 'u-2' },
      { sub: 'u-2', platform_admin: 'true' },
      { sub: 'u-2', is_admin: true },
      null,
    ]) {
      fetchMock.mockReset();
      fetchMock.mockResolvedValue(Response.json(body));
      expect(await settled()).toBe(false);
    }
  });

  it('is false when the server refuses, fails or cannot be reached', async () => {
    fetchMock.mockResolvedValue(Response.json({ platform_admin: true }, { status: 401 }));
    expect(await settled()).toBe(false);
    fetchMock.mockReset();
    fetchMock.mockResolvedValue(new Response('<html>', { status: 200 }));
    expect(await settled()).toBe(false);
    fetchMock.mockReset();
    fetchMock.mockRejectedValue(new TypeError('Failed to fetch'));
    expect(await settled()).toBe(false);
  });

  it('does not believe a cookie a script could have written', async () => {
    document.cookie = `janua-session=x.${btoa(JSON.stringify({ is_admin: true }))}.x; path=/`;
    fetchMock.mockResolvedValue(Response.json({ error: 'unauthorized' }, { status: 401 }));
    expect(await settled()).toBe(false);
  });
});

describe('isMadfamAdminClaims — default-deny gate', () => {
  it('returns false for null', () => {
    expect(isMadfamAdminClaims(null)).toBe(false);
  });

  it('returns false for undefined', () => {
    expect(isMadfamAdminClaims(undefined)).toBe(false);
  });

  it('returns false for non-objects', () => {
    expect(isMadfamAdminClaims('admin@madfam.io')).toBe(false);
    expect(isMadfamAdminClaims(42)).toBe(false);
    expect(isMadfamAdminClaims(true)).toBe(false);
  });

  it('returns false for empty objects', () => {
    expect(isMadfamAdminClaims({})).toBe(false);
  });

  it('returns true only for is_admin exactly true', () => {
    expect(isMadfamAdminClaims({ is_admin: true })).toBe(true);
    expect(isMadfamAdminClaims({ is_admin: 'true' })).toBe(false);
    expect(isMadfamAdminClaims({ is_admin: 1 })).toBe(false);
    expect(isMadfamAdminClaims({ is_admin: false })).toBe(false);
  });

  it('ignores role names and email addresses', () => {
    expect(isMadfamAdminClaims({ email: 'admin@example.com' })).toBe(false);
    expect(isMadfamAdminClaims({ role: 'superadmin' })).toBe(false);
    expect(isMadfamAdminClaims({ roles: ['user', 'superadmin'] })).toBe(false);
    expect(isMadfamAdminClaims({ roles: ['owner', 'admin'] })).toBe(false);
    expect(isMadfamAdminClaims({ roles: ['selva:admin'] })).toBe(false);
  });

  it('default-denies when the claims shape is unknown', () => {
    // Some adversarial-looking shapes that should NOT slip through.
    expect(isMadfamAdminClaims({ admin: true })).toBe(false);
    expect(isMadfamAdminClaims({ isAdmin: true })).toBe(false);
    expect(isMadfamAdminClaims({ permissions: ['*'] })).toBe(false);
  });
});
