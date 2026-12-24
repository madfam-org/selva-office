import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const state = vi.hoisted(() => ({
  session: { status: 'unauthenticated' } as { status: string; claims?: Record<string, unknown> },
}));

vi.mock('next/headers', () => ({ cookies: async () => ({ get: () => ({ value: 'token' }) }) }));
vi.mock('next/navigation', () => ({
  redirect: (to: string) => {
    throw new Error(`redirected to ${to}`);
  },
}));
vi.mock('@/lib/verify-session', () => ({ checkAdminSession: async () => state.session }));

import NoAccessPage from '../app/no-access/page';

const show = async (redirect?: string) =>
  render(await NoAccessPage({ searchParams: Promise.resolve({ redirect }) }));
const switchLink = () => screen.getByRole('link', { name: 'Use another account' });

describe('no-access page', () => {
  beforeEach(() => {
    state.session = { status: 'forbidden', claims: { email: 'person@example.test' } };
  });

  it('names the signed-in account and offers another one', async () => {
    await show('/agents?tab=active');
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('open Selva Admin');
    expect(screen.getByText('person@example.test')).toBeInTheDocument();
    expect(switchLink()).toHaveAttribute(
      'href',
      '/api/auth/sso?switch=1&redirect=%2Fagents%3Ftab%3Dactive',
    );
  });

  it('still offers another account when the session names no email', async () => {
    state.session = { status: 'forbidden', claims: {} };
    await show();
    expect(screen.getByText(/signed in with/)).toBeInTheDocument();
    expect(switchLink()).toHaveAttribute('href', '/api/auth/sso?switch=1&redirect=%2F');
  });

  it('ignores a destination on another site', async () => {
    await show('//evil.example');
    expect(switchLink()).toHaveAttribute('href', '/api/auth/sso?switch=1&redirect=%2F');
  });

  it('sends an administrator on to the page they asked for', async () => {
    state.session = { status: 'ok', claims: {} };
    await expect(show('/agents')).rejects.toThrow('redirected to /agents');
  });
});
