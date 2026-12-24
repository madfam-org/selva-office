/**
 * Who may see the page. The API decides, so these tests answer its requests
 * and leave the session cookie as a real sign-in leaves it: httpOnly, which to
 * a script is the same as absent.
 */

import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import DragonEggsPage from '../page';

const fetchMock = vi.fn<typeof fetch>();
const refusal = () =>
  Response.json({ detail: 'dragon-egg API is admin-only in Phase 1.' }, { status: 403 });

function expectClosed() {
  expect(screen.queryByRole('heading', { name: 'Dragon eggs' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /lay an egg/i })).not.toBeInTheDocument();
}

describe('DragonEggsPage admin gate', () => {
  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal('fetch', fetchMock);
    expect(document.cookie).not.toContain('janua-session');
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('opens for whoever the API serves', async () => {
    fetchMock.mockImplementation(async () => Response.json([]));
    render(<DragonEggsPage />);
    expect(await screen.findByRole('heading', { name: 'Dragon eggs' })).toBeInTheDocument();
    expect(fetchMock.mock.calls[0]?.[0]).toBe('/api/nexus/api/v1/dragon-eggs');
    expect(screen.getAllByRole('button', { name: /lay an egg/i }).length).toBeGreaterThan(0);
  });

  it('shows the refusal panel to anyone the API refuses', async () => {
    fetchMock.mockImplementation(async () => refusal());
    render(<DragonEggsPage />);
    expect(await screen.findByText(/not authorized/i)).toBeInTheDocument();
    expectClosed();
  });

  it('stays closed until the API has answered', () => {
    fetchMock.mockReturnValue(new Promise(() => undefined));
    render(<DragonEggsPage />);
    expect(screen.getByText('Loading…')).toBeInTheDocument();
    expectClosed();
  });

  it('stays closed when the API cannot be asked, says so, and lets the person retry', async () => {
    fetchMock.mockResolvedValueOnce(
      Response.json({ detail: 'Authentication service unavailable' }, { status: 503 }),
    );
    render(<DragonEggsPage />);
    expect(await screen.findByText('Dragon eggs did not load')).toBeInTheDocument();
    expect(screen.getByText(/authentication service unavailable/i)).toBeInTheDocument();
    expect(screen.queryByText(/not authorized/i)).not.toBeInTheDocument();
    expectClosed();

    fetchMock.mockImplementation(async () => Response.json([]));
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('heading', { name: 'Dragon eggs' })).toBeInTheDocument();
  });

  it('closes when the API starts refusing', async () => {
    fetchMock.mockImplementationOnce(async () => Response.json([]));
    render(<DragonEggsPage />);
    await screen.findByRole('heading', { name: 'Dragon eggs' });

    fetchMock.mockImplementation(async () => refusal());
    fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'laid' } });
    expect(await screen.findByText(/not authorized/i)).toBeInTheDocument();
    expectClosed();
  });

  it('keeps the page open when a later request only fails', async () => {
    fetchMock.mockImplementationOnce(async () => Response.json([]));
    render(<DragonEggsPage />);
    await screen.findByRole('heading', { name: 'Dragon eggs' });

    fetchMock.mockImplementation(async () => Response.json({ detail: 'Try later' }, { status: 503 }));
    fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'laid' } });
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('Try later'));
    expect(screen.getByRole('heading', { name: 'Dragon eggs' })).toBeInTheDocument();
  });
});
