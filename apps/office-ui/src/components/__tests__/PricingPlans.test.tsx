import { render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { PricingPlans } from '../pricing/PricingPlans';

/** Whether pricing asks someone to sign in. The page cannot read the session itself. */

const prompt = () => screen.queryByRole('link', { name: 'Sign in' });

async function renderWith(answer: () => Promise<Response>) {
  const fetchMock = vi.fn<typeof fetch>(answer);
  vi.stubGlobal('fetch', fetchMock);
  render(<PricingPlans plans={[]} />);
  expect(prompt()).toBeNull(); // never before the answer
  await waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/api/session', expect.anything()));
  await new Promise((resolve) => setTimeout(resolve, 0));
}

describe('PricingPlans', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('asks a visitor to sign in', async () => {
    await renderWith(async () => Response.json({ error: 'unauthorized' }, { status: 401 }));
    expect(await screen.findByRole('link', { name: 'Sign in' })).toHaveAttribute(
      'href',
      '/login?redirect=/pricing',
    );
  });

  it('does not ask someone who is signed in', async () => {
    await renderWith(async () => Response.json({ sub: 'u-1', platform_admin: false }));
    expect(prompt()).toBeNull();
  });

  it('does not ask when it cannot tell', async () => {
    await renderWith(async () => new Response(null, { status: 502 }));
    expect(prompt()).toBeNull();
  });
});
