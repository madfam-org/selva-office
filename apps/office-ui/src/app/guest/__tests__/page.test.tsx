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
const joins = () => fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST');

/** What each address answers; a test changes the one it is about. */
let answers: { session: () => Response; validate: () => Response; join: () => Response };

const visit = (search = '') => window.history.replaceState({}, '', `/guest${search}`);

async function join() {
  fireEvent.change(screen.getByLabelText('Display Name'), { target: { value: ' Ana ' } });
  fireEvent.click(await screen.findByRole('button', { name: 'Join Office' }));
}

describe('/guest', () => {
  beforeEach(() => {
    push.mockClear();
    answers = {
      session: () => json({ error: 'unauthorized' }, 401),
      validate: () => json({ valid: true, org_name: 'Test Org' }),
      join: () =>
        json({ access_token: 't', expires_at: new Date(Date.now() + 8 * 3_600_000).toISOString() }),
    };
    fetchMock.mockReset().mockImplementation(async (url: string) => {
      if (url === '/api/session') return answers.session();
      return url.includes('/validate/') ? answers.validate() : answers.join();
    });
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    document.cookie = 'janua-session=; path=/; max-age=0';
    window.history.replaceState({}, '', '/');
  });

  it('is in the server HTML, closed until the invitation has been read', () => {
    const server = document.createElement('div');
    server.innerHTML = renderToString(<GuestPage />);
    expect(server.querySelector('h1')).toHaveTextContent('Join as Guest');
    // Pressing Enter does not submit a form whose submit button is disabled.
    expect(server.querySelector('button[type=submit]')).toBeDisabled();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('checks the invitation once and joins with it', async () => {
    visit('?invite=abc');
    render(<GuestPage />);
    expect(screen.getByRole('button')).toHaveTextContent('Checking invitation...');
    expect(screen.getByRole('button')).toBeDisabled();
    expect(await screen.findByText('Invited to Test Org')).toBeInTheDocument();
    expect(calls('/validate/abc')).toHaveLength(1);

    await join();
    await waitFor(() => expect(push).toHaveBeenCalledWith('/office'));
    expect(JSON.parse(joins()[0][1].body)).toEqual({ display_name: 'Ana', invite_token: 'abc' });
  });

  it('keeps the session for as long as the visit lasts', async () => {
    const cookie = vi.spyOn(document, 'cookie', 'set');
    visit('?invite=abc');
    render(<GuestPage />);
    await screen.findByText('Invited to Test Org');
    await join();
    await waitFor(() => expect(push).toHaveBeenCalled());
    const maxAge = Number(cookie.mock.calls[0][0].match(/janua-session=t; .*max-age=(\d+)/)![1]);
    expect(maxAge).toBeGreaterThan(8 * 3600 - 60);
    expect(maxAge).toBeLessThanOrEqual(8 * 3600);
  });

  it('keeps a name typed before the page became interactive', async () => {
    visit('?invite=abc');
    const container = document.body.appendChild(document.createElement('div'));
    container.innerHTML = renderToString(<GuestPage />);
    container.querySelector('input')!.value = 'Ana';
    render(<GuestPage />, { container, hydrate: true });

    expect(screen.getByLabelText('Display Name')).toHaveValue('Ana');
    fireEvent.click(await screen.findByRole('button', { name: 'Join Office' }));
    await waitFor(() => expect(push).toHaveBeenCalledWith('/office'));
    expect(JSON.parse(joins()[0][1].body)).toMatchObject({ display_name: 'Ana' });
  });

  it('says that an invitation is needed when there is none', async () => {
    visit();
    render(<GuestPage />);
    expect(await screen.findByRole('heading')).toHaveTextContent('You need an invitation');
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('says that the invitation ended, which Janua answers with a 200', async () => {
    visit('?invite=old');
    answers.validate = () => json({ valid: false, org_name: null });
    render(<GuestPage />);
    expect(await screen.findByText('Invitation ended')).toBeInTheDocument();
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
  });

  it('says so when the last place was taken a moment before', async () => {
    visit('?invite=abc');
    answers.join = () => json({ detail: 'Invite has reached maximum uses' }, 410);
    render(<GuestPage />);
    await screen.findByText('Invited to Test Org');
    await join();
    expect(await screen.findByText('Invitation ended')).toBeInTheDocument();
    expect(push).not.toHaveBeenCalled();
  });

  it('offers to check again when Janua does not answer', async () => {
    visit('?invite=abc');
    answers.validate = () => json({}, 503);
    render(<GuestPage />);
    const again = await screen.findByRole('button', { name: 'Try again' });
    answers.validate = () => json({ valid: true, org_name: 'Test Org' });
    fireEvent.click(again);
    expect(await screen.findByText('Invited to Test Org')).toBeInTheDocument();
  });

  it('lets the guest try again when joining fails', async () => {
    visit('?invite=abc');
    answers.join = () => json({ detail: 'internal wording' }, 500);
    render(<GuestPage />);
    await screen.findByText('Invited to Test Org');
    await join();
    expect(await screen.findByRole('alert')).toHaveTextContent('Wait a moment and try again.');
    expect(screen.getByRole('button', { name: 'Join Office' })).toBeEnabled();
    expect(screen.getByLabelText('Display Name')).toHaveValue(' Ana ');
  });

  it('does not spend the invitation of someone who is signed in', async () => {
    visit('?invite=abc');
    answers.session = () => json({ sub: 'user-1', platform_admin: false });
    render(<GuestPage />);
    expect(await screen.findByText("You're signed in")).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open your office' })).toHaveAttribute('href', '/office');
    expect(calls('/auth/guest')).toHaveLength(0);
  });

  it('lets a guest whose visit is open back in with the link they used', async () => {
    document.cookie = 'janua-session=this-guest; path=/';
    answers.session = () => json({ sub: 'guest:1', platform_admin: false });
    answers.validate = () => json({ valid: false, org_name: null });
    visit('?invite=abc');
    render(<GuestPage />);
    expect(await screen.findByText('Your visit is still open')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Back to the office' })).toHaveAttribute('href', '/office');
  });

  it('lets a guest come in again with another invitation', async () => {
    document.cookie = 'janua-session=earlier-guest; path=/';
    answers.session = () => json({ sub: 'guest:1', platform_admin: false });
    visit('?invite=abc');
    render(<GuestPage />);
    expect(await screen.findByText('Invited to Test Org')).toBeInTheDocument();
  });
});
