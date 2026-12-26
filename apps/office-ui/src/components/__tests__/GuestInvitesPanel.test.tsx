import { Profiler } from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const emit = vi.hoisted(() => vi.fn());
vi.mock('@/game/PhaserGame', () => ({ gameEventBus: { emit } }));

import { GuestInvitesPanel } from '../GuestInvitesPanel';
import { useGuestInvites } from '@/hooks/useGuestInvites';
import type { GuestInvite } from '@/lib/guest-invites';

const invite = (changes: Partial<GuestInvite> = {}): GuestInvite => ({
  id: 'i1',
  label: 'Board visit',
  codePrefix: 'k3yk3yk3',
  maxUses: 5,
  useCount: 2,
  visitHours: 4,
  expiresAt: new Date(Date.now() + 86_400_000).toISOString(),
  revoked: false,
  ...changes,
});

let stored: GuestInvite[];
const fetchMock = vi.fn();
const writeText = vi.fn();
const onClose = vi.fn();
const refuse = (status: number) => fetchMock.mockImplementation(async () => new Response('{}', { status }));

/** The panel as the office shows it: only to someone the server has answered. */
function Office({ open = true }: { open?: boolean }) {
  const guests = useGuestInvites(true);
  return (
    <>
      <output>{String(guests.allowed)}</output>
      {guests.allowed && <GuestInvitesPanel open={open} onClose={onClose} guests={guests} />}
    </>
  );
}

beforeEach(() => {
  stored = [invite()];
  emit.mockClear();
  onClose.mockClear();
  writeText.mockReset().mockResolvedValue(undefined);
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
  fetchMock.mockReset().mockImplementation(async (url: string, init?: RequestInit) => {
    if (init?.method === 'POST') {
      const { label, maxUses, visitHours } = JSON.parse(String(init.body));
      const made = invite({ id: 'new', label, maxUses, visitHours, useCount: 0 });
      stored = [made, ...stored];
      return Response.json({ ...made, code: 'whole/code' }, { status: 201 });
    }
    if (init?.method === 'DELETE') return new Response(null, { status: 204 });
    return Response.json({ invites: stored });
  });
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => vi.unstubAllGlobals());

const openList = () => screen.getByRole('region', { name: 'Open invitations' });

describe('who is offered the panel', () => {
  it.each([401, 403, 429, 503])('nobody, when the server answers %i', async (status) => {
    refuse(status);
    render(<Office />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    await act(async () => {});
    expect(screen.getByText('false')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('nobody in the demo, which asks nothing', () => {
    function Demo() {
      return <output>{String(useGuestInvites(false).allowed)}</output>;
    }
    render(<Demo />);
    expect(screen.getByText('false')).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe('GuestInvitesPanel', () => {
  it('creates a link to this site, with safe choices already made, and copies it', async () => {
    render(<Office />);
    const dialog = await screen.findByRole('dialog', { name: 'Invite guests' });
    fireEvent.change(screen.getByLabelText('Who is it for?'), { target: { value: ' Ana ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create invitation' }));

    const field = await screen.findByLabelText<HTMLInputElement>('Link for Ana');
    const link = `${window.location.origin}/guest?invite=whole%2Fcode`;
    expect(field).toHaveValue(link);
    const [, init] = fetchMock.mock.calls.find(([, i]) => i?.method === 'POST')!;
    expect(JSON.parse(init.body)).toEqual({ label: 'Ana', maxUses: 1, visitHours: 4, linkHours: 168 });

    const copy = screen.getByRole('button', { name: 'Copy link' });
    expect(copy).toHaveFocus();
    fireEvent.click(copy);
    expect(await within(dialog).findByText('Copied. Send it to your guest.')).toBeInTheDocument();
    expect(writeText).toHaveBeenCalledWith(link);
    expect(within(openList()).getByText('Ana')).toBeInTheDocument();
  });

  it('focuses Copy link in the same commit that removes the form', async () => {
    // Observe the first commit with the link, before passive effects can move focus.
    let firstFocus: Element | null | undefined;
    const observe = () => {
      if (firstFocus === undefined && screen.queryByLabelText('Link for your guest')) {
        firstFocus = document.activeElement;
      }
    };
    render(
      <Profiler id="invites" onRender={observe}>
        <Office />
      </Profiler>,
    );
    const create = await screen.findByRole('button', { name: 'Create invitation' });
    create.focus();
    fireEvent.click(create);
    const copy = await screen.findByRole('button', { name: 'Copy link' });
    expect(firstFocus).toBe(copy);
    expect(copy).toHaveFocus();
  });

  it('selects the link when the browser does not allow copying', async () => {
    writeText.mockRejectedValue(new Error('denied'));
    render(<Office />);
    fireEvent.click(await screen.findByRole('button', { name: 'Create invitation' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Copy link' }));
    expect(await screen.findByText(/did not allow copying/)).toBeInTheDocument();
    const field = screen.getByLabelText<HTMLInputElement>('Link for your guest');
    expect(field.selectionEnd! - field.selectionStart!).toBe(field.value.length);
  });

  it('keeps a new link when the panel is closed and opened again', async () => {
    const { rerender } = render(<Office />);
    fireEvent.click(await screen.findByRole('button', { name: 'Create invitation' }));
    await screen.findByRole('button', { name: 'Copy link' });
    rerender(<Office open={false} />);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    rerender(<Office />);
    expect(await screen.findByRole('button', { name: 'Copy link' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'New invitation' }));
    expect(screen.getByLabelText('Who is it for?')).toHaveValue('');
  });

  it('keeps what was typed when creating fails', async () => {
    render(<Office />);
    const label = await screen.findByLabelText('Who is it for?');
    fireEvent.change(label, { target: { value: 'Ana' } });
    refuse(429);
    fireEvent.click(screen.getByRole('button', { name: 'Create invitation' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Wait a minute and try again.');
    expect(label).toHaveValue('Ana');
    expect(screen.getByRole('button', { name: 'Create invitation' })).toBeEnabled();
  });

  it('revokes only after asking, and moves it to the ended ones', async () => {
    render(<Office />);
    fireEvent.click(await screen.findByRole('button', { name: 'Revoke Board visit' }));
    expect(fetchMock.mock.calls.some(([, i]) => i?.method === 'DELETE')).toBe(false);
    expect(screen.getByRole('button', { name: 'Keep it' })).toHaveFocus();

    fireEvent.click(screen.getByRole('button', { name: 'Revoke link' }));
    expect(await screen.findByText('Board visit revoked.')).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith('/api/guest-invites/i1', expect.objectContaining({ method: 'DELETE' }));
    expect(within(openList()).getByText(/No open invitations/)).toBeInTheDocument();
    expect(screen.getByText('Ended (1)')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Open invitations' })).toHaveFocus();
  });

  describe('when the list read on opening answers after a change', () => {
    /** Holds that answer, made before the change, until the test lets it arrive. */
    const holdSecondList = () => {
      const answer = fetchMock.getMockImplementation()!;
      let arrive = () => {};
      let reads = 0;
      fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
        const response = await answer(url, init);
        if (!init?.method && ++reads === 2) await new Promise<void>((resolve) => (arrive = resolve));
        return response;
      });
      return async () => {
        expect(reads).toBe(2);
        await act(async () => arrive());
      };
    };

    it('keeps a revoked link among the ended ones', async () => {
      const listArrives = holdSecondList();
      render(<Office />);
      fireEvent.click(await screen.findByRole('button', { name: 'Revoke Board visit' }));
      fireEvent.click(screen.getByRole('button', { name: 'Revoke link' }));
      expect(await screen.findByText('Ended (1)')).toBeInTheDocument();

      await listArrives();
      expect(within(openList()).getByText(/No open invitations/)).toBeInTheDocument();
      expect(screen.getByText('Ended (1)')).toBeInTheDocument();
    });

    it('keeps a new link among the open ones', async () => {
      const listArrives = holdSecondList();
      render(<Office />);
      fireEvent.change(await screen.findByLabelText('Who is it for?'), { target: { value: 'Ana' } });
      fireEvent.click(screen.getByRole('button', { name: 'Create invitation' }));
      expect(await within(openList()).findByText('Ana')).toBeInTheDocument();

      await listArrives();
      expect(within(openList()).getByText('Ana')).toBeInTheDocument();
    });
  });

  it('separates the links that work from the ones that ended', async () => {
    stored = [
      invite({ id: 'a', label: '', useCount: 0 }),
      invite({ id: 'b', label: 'Any number', maxUses: 0, useCount: 7, expiresAt: null }),
      invite({ id: 'c', label: 'Full', maxUses: 2 }),
      invite({ id: 'd', label: 'Old', expiresAt: new Date(Date.now() - 1000).toISOString() }),
      invite({ id: 'e', label: 'Taken back', revoked: true }),
    ];
    render(<Office />);
    await screen.findByRole('dialog');
    expect(within(openList()).getAllByRole('listitem')).toHaveLength(2);
    expect(within(openList()).getByText('Invitation k3yk3yk3…')).toBeInTheDocument();
    expect(within(openList()).getByText('7 used, no limit · no end date · 4 h visits')).toBeInTheDocument();
    expect(screen.getByText('Ended (3)')).toBeInTheDocument();
    for (const why of ['Used up', 'Expired', 'Revoked']) expect(screen.getByText(why)).toBeInTheDocument();
  });

  it('keeps the list and offers to try again when a later reading fails', async () => {
    const { rerender } = render(<Office open={false} />);
    await screen.findByText('true');
    refuse(503);
    rerender(<Office />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Invitations are not available right now.');
    expect(within(openList()).getByText('Board visit')).toBeInTheDocument();
    fetchMock.mockImplementation(async () => Response.json({ invites: stored }));
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
  });

  it('holds the office keys while it is open and closes with Escape', async () => {
    const { rerender } = render(<Office />);
    await screen.findByRole('dialog');
    await waitFor(() => expect(emit).toHaveBeenLastCalledWith('chat-focus', true));
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
    rerender(<Office open={false} />);
    expect(emit).toHaveBeenLastCalledWith('chat-focus', false);
  });
});
