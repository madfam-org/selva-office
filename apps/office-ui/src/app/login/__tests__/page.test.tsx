import { fireEvent, render, screen } from '@testing-library/react';
import { renderToString } from 'react-dom/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const push = vi.hoisted(() => vi.fn());
// No useSearchParams here: a page that calls it while rendering is left out of
// the server HTML, and these tests would fail.
vi.mock('next/navigation', () => ({ useRouter: () => ({ push }) }));

async function loadPage(issuer: string) {
  vi.resetModules();
  vi.stubEnv('NEXT_PUBLIC_JANUA_ISSUER_URL', issuer);
  return (await import('../page')).default;
}

describe('/login', () => {
  beforeEach(() => push.mockClear());

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
    document.cookie = 'janua-session=; path=/; max-age=0';
    window.history.replaceState({}, '', '/');
  });

  it('is in the server HTML', async () => {
    const LoginPage = await loadPage('https://auth.example.com');
    const html = renderToString(<LoginPage />);
    expect(html).toContain('Selva Office');
    expect(html).toContain('Sign in with Janua');
  });

  it.each([
    ['/login?redirect=/pricing', '/pricing'],
    ['/login?redirect=%2Foffice%3Froom%3D2', '/office?room=2'],
    ['/login', '/office'],
  ])('goes from %s to %s after signing in', async (address, target) => {
    window.history.replaceState({}, '', address);
    const LoginPage = await loadPage('');
    render(<LoginPage />);
    fireEvent.click(screen.getByRole('button', { name: 'Login as Dev User' }));
    expect(push).toHaveBeenCalledExactlyOnceWith(target);
  });

  it('passes the same address to the Janua sign-in', async () => {
    const LoginPage = await loadPage('https://auth.example.com');
    render(<LoginPage />);
    const assign = vi.fn();
    vi.stubGlobal('location', { search: '?redirect=/pricing', assign });
    fireEvent.click(screen.getByRole('button', { name: 'Sign in with Janua' }));
    expect(assign).toHaveBeenCalledExactlyOnceWith('/api/auth/login?redirect=%2Fpricing');
  });
});
