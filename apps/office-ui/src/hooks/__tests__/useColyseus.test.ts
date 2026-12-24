import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useColyseus } from '../useColyseus';

/** What the office connection presents, and when it gives up or tries again. */

const { joinOrCreate } = vi.hoisted(() => ({ joinOrCreate: vi.fn() }));
vi.mock('@colyseus/sdk', () => ({
  Client: class {
    joinOrCreate = joinOrCreate;
  },
}));

function fakeRoom() {
  let leaveListener: (code: number) => void = () => undefined;
  return {
    sessionId: 's-1',
    send: vi.fn(),
    leave: vi.fn(),
    onStateChange: vi.fn(),
    onMessage: vi.fn(),
    onError: vi.fn(),
    onLeave: (listener: (code: number) => void) => (leaveListener = listener),
    drop: (code: number) => leaveListener(code),
  };
}

const fetchMock = vi.fn<typeof fetch>();
const pass = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms));

beforeEach(() => {
  vi.useFakeTimers();
  fetchMock.mockReset();
  joinOrCreate.mockReset();
  vi.stubGlobal('fetch', fetchMock);
  let n = 0;
  fetchMock.mockImplementation(async () =>
    Response.json({ ticket: `ticket-${++n}`, expires_in: 30 }, { status: 201 }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
  document.cookie = 'janua-session=; path=/; max-age=0';
});

describe('entering the office', () => {
  it('uses a ticket when no script can read the session, and a new one to come back', async () => {
    const first = fakeRoom();
    joinOrCreate.mockResolvedValueOnce(first).mockResolvedValueOnce(fakeRoom());
    const { result } = renderHook(() => useColyseus({ playerName: 'Ada' }));
    await pass();

    expect(fetchMock.mock.calls[0]?.[1]?.body).toBe(JSON.stringify({ channel: 'office' }));
    expect(joinOrCreate).toHaveBeenLastCalledWith('office', { name: 'Ada', ticket: 'ticket-1' });
    expect(result.current.connected).toBe(true);

    act(() => first.drop(1006));
    expect(result.current.connected).toBe(false);
    await pass(5_000);
    expect(joinOrCreate).toHaveBeenLastCalledWith('office', { name: 'Ada', ticket: 'ticket-2' });
    expect(result.current.connected).toBe(true);
  });

  it('uses the token a guest or the demo already holds', async () => {
    document.cookie = 'janua-session=guest.jwt.sig; path=/';
    joinOrCreate.mockResolvedValue(fakeRoom());
    renderHook(() => useColyseus({ playerName: 'Gus' }));
    await pass();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(joinOrCreate).toHaveBeenCalledWith('office', { name: 'Gus', token: 'guest.jwt.sig' });
  });

  it('says the session has ended, and enters once the person is back', async () => {
    const signedIn = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async () => new Response(null, { status: 401 }));
    joinOrCreate.mockResolvedValue(fakeRoom());
    const { result } = renderHook(() => useColyseus());
    await pass(59_000);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(joinOrCreate).not.toHaveBeenCalled();
    expect(result.current.error).toMatch(/sign in again/i);

    fetchMock.mockImplementation(signedIn);
    await pass(3_000);
    expect(result.current).toMatchObject({ connected: true, error: null });
  });

  it('tries again later when there is no ticket or no seat', async () => {
    fetchMock.mockImplementationOnce(async () => new Response(null, { status: 503 }));
    joinOrCreate.mockRejectedValueOnce(new Error('full')).mockResolvedValueOnce(fakeRoom());
    const { result } = renderHook(() => useColyseus());
    await pass(500);
    expect(joinOrCreate).not.toHaveBeenCalled();
    await pass(3_500);
    expect(joinOrCreate).toHaveBeenCalledTimes(1);
    expect(result.current.error).toBe('full');
    await pass(6_000);
    expect(result.current.connected).toBe(true);
    expect(result.current.error).toBeNull();
  });

  it('gives its seat back when the page was left while joining', async () => {
    const room = fakeRoom();
    let seat: (value: unknown) => void = () => undefined;
    joinOrCreate.mockReturnValue(new Promise((resolve) => (seat = resolve)));
    const { unmount } = renderHook(() => useColyseus());
    await pass();
    unmount();
    seat(room);
    await pass(120_000);
    expect(room.leave).toHaveBeenCalledTimes(1);
    expect(joinOrCreate).toHaveBeenCalledTimes(1);
  });
});
