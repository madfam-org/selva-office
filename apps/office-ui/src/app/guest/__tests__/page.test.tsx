import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { renderToString } from 'react-dom/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const push = vi.hoisted(() => vi.fn());
// No useSearchParams here: a page that calls it while rendering is left out of
// the server HTML, and these tests would fail.
vi.mock('next/navigation', () => ({ useRouter: () => ({ push }) }));

import GuestPage from '../page';

const fetchMock = vi.fn();
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const calls = (part: string) => fetchMock.mock.calls.filter(([url]) => String(url).includes(part));
const joinBody = () =>
  JSON.parse(fetchMock.mock.calls.find(([, init]) => init?.method === 'POST')![1].body);

describe('/guest', () => {
  beforeEach(() => {
    push.mockClear();
    fetchMock.mockReset();
    fetchMock.mockImplementation(async (url: string) =>
      url.includes('/validate/') ? json({ org_name: 'Test Org' }) : json({ access_token: 't' }),
    );
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    document.cookie = 'janua-session=; path=/; max-age=0';
    window.history.replaceState({}, '', '/');
  });

  it('is in the server HTML, closed until the invite has been read', () => {
    const server = document.createElement('div');
    server.innerHTML = renderToString(<GuestPage />);
    expect(server.querySelector('h1')).toHaveTextContent('Join as Guest');
    // Pressing Enter does not submit a form whose submit button is disabled.
    expect(server.querySelector('button[type=submit]')).toBeDisabled();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('checks the invite once and joins with it', async () => {
    window.history.replaceState({}, '', '/guest?invite=abc');
    render(<GuestPage />);
    expect(screen.getByRole('button')).toHaveTextContent('Validating invite...');
    expect(screen.getByRole('button')).toBeDisabled();
    expect(await screen.findByText('Invited to Test Org')).toBeInTheDocument();
    expect(calls('/validate/abc')).toHaveLength(1);

    fireEvent.change(screen.getByLabelText('Display Name'), { target: { value: ' Ana ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Join Office' }));
    await waitFor(() => expect(push).toHaveBeenCalledWith('/office'));
    expect(joinBody()).toEqual({ display_name: 'Ana', invite_token: 'abc' });
  });

  it('keeps a name typed before the page became interactive', async () => {
    window.history.replaceState({}, '', '/guest');
    const container = document.body.appendChild(document.createElement('div'));
    container.innerHTML = renderToString(<GuestPage />);
    container.querySelector('input')!.value = 'Ana';
    render(<GuestPage />, { container, hydrate: true });

    expect(screen.getByLabelText('Display Name')).toHaveValue('Ana');
    fireEvent.click(screen.getByRole('button', { name: 'Join Office' }));
    await waitFor(() => expect(push).toHaveBeenCalledWith('/office'));
    expect(joinBody()).toMatchObject({ display_name: 'Ana' });
  });

  it('opens at once without an invite', async () => {
    window.history.replaceState({}, '', '/guest');
    render(<GuestPage />);
    expect(screen.getByRole('button', { name: 'Join Office' })).toBeEnabled();
    expect(calls('/validate/')).toHaveLength(0);

    fireEvent.change(screen.getByLabelText('Display Name'), { target: { value: 'Ana' } });
    fireEvent.click(screen.getByRole('button', { name: 'Join Office' }));
    await waitFor(() => expect(push).toHaveBeenCalledWith('/office'));
    expect(joinBody()).not.toHaveProperty('invite_token');
  });

  it('says so when the invite is not valid', async () => {
    window.history.replaceState({}, '', '/guest?invite=old');
    fetchMock.mockResolvedValue(json({}, 404));
    render(<GuestPage />);
    expect(await screen.findByText('This invite link is invalid or has expired.')).toBeInTheDocument();
  });
});
