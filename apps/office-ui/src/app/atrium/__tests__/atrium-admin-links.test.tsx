/**
 * Links to admin consoles in the Atrium, with nothing of ours mocked: only the
 * network answers. The session cookie is as a real sign-in leaves it, httpOnly,
 * which to a script is the same as absent. For the same reason Janua refuses
 * the page's request for the person's plan.
 */

import { act, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AtriumDock } from '@/components/atrium/AtriumDock';
import { useAtriumStore } from '@/stores/atrium-windows';
import { useEntitlementsStore } from '@/stores/entitlements';
import { AtriumLaunchpad } from '../AtriumLaunchpad';

vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }) }));

const CONSOLES = {
  karafiel: 'https://admin.karafiel.mx',
  dhanam: 'https://admin.dhan.am',
  tezca: 'https://admin.tezca.mx',
  janua: 'https://admin.janua.dev',
  enclii: 'https://admin.enclii.dev',
  selva: 'https://admin.selva.town',
};

let answerSession: (response: Response) => void;
let planLookups: number;

beforeEach(() => {
  useEntitlementsStore.getState()._reset();
  useAtriumStore.getState()._reset();
  planLookups = 0;
  const session = new Promise<Response>((resolve) => {
    answerSession = resolve;
  });
  vi.stubGlobal('fetch', async (url: string) => {
    if (url === '/api/session') return session;
    if (url.endsWith('/api/v1/me/entitlements')) {
      planLookups += 1;
      return Response.json({ detail: 'unauthenticated' }, { status: 401 });
    }
    throw new Error(`Unexpected request: ${url}`);
  });
  expect(document.cookie).not.toContain('janua-session');
});

afterEach(() => {
  vi.unstubAllGlobals();
});

/** Enough turns of the event loop for every pending answer to reach the page. */
const settle = () => act(() => new Promise((resolve) => setTimeout(resolve, 50)));

const adminLinks = () =>
  screen.queryAllByRole('link', { name: /admin console in a new tab/, hidden: true });

describe.each([
  ['launchpad', AtriumLaunchpad],
  ['dock', AtriumDock],
])('Atrium %s', (_name, Surface) => {
  it('links a platform administrator to every admin console, in a new tab', async () => {
    render(<Surface />);
    await settle();
    expect(adminLinks()).toHaveLength(0); // the server has not answered yet

    answerSession(Response.json({ sub: 'u-1', platform_admin: true }));
    await waitFor(() => expect(adminLinks()).toHaveLength(Object.keys(CONSOLES).length));

    const links = adminLinks() as HTMLAnchorElement[];
    expect(links.map((link) => link.getAttribute('href')).sort()).toEqual(
      Object.values(CONSOLES).sort(),
    );
    for (const link of links) {
      expect(link.target).toBe('_blank');
      expect(link.rel).toContain('noopener');
    }
  });

  it.each([
    ['a member', () => Response.json({ sub: 'u-2', platform_admin: false })],
    ['an ended session', () => Response.json({ error: 'unauthorized' }, { status: 401 })],
    ['a server error', () => new Response('', { status: 500 })],
  ])('shows no admin console for %s', async (_who, response) => {
    render(<Surface />);
    answerSession(response());
    await settle();
    expect(adminLinks()).toHaveLength(0);
  });
});

describe('Atrium launchpad when Janua refuses the plan lookup', () => {
  it('asks once, then offers the platforms', async () => {
    render(<AtriumLaunchpad />);
    answerSession(Response.json({ sub: 'u-2', platform_admin: false }));
    await settle();
    expect(planLookups).toBe(1);
    expect(screen.getByRole('button', { name: 'Open Karafiel in Atrium' })).toBeEnabled();
    expect(screen.queryByTestId('atrium-launchpad-tile-karafiel-skeleton')).not.toBeInTheDocument();
  });
});
