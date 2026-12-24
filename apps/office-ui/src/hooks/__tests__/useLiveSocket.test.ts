import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useApprovals } from '../useApprovals';
import { useEventStream } from '../useEventStream';

/** The two sockets of a signed-in person, whose session cookie no script can read. */

class FakeSocket {
  static opened: FakeSocket[] = [];
  onopen: (() => void) | null = null;
  onclose: ((event: { code: number }) => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  send = vi.fn();
  close = vi.fn();
  readonly url: URL;

  constructor(url: string) {
    this.url = new URL(url);
    FakeSocket.opened.push(this);
  }
}

const fetchMock = vi.fn<typeof fetch>();

/** Let pending answers arrive, then let `ms` pass. */
const pass = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms));

function answerWithTickets() {
  let n = 0;
  fetchMock.mockImplementation(async () =>
    Response.json({ ticket: `ticket-${++n}`, expires_in: 30 }, { status: 201 }),
  );
}

function readableSession(claims: object) {
  document.cookie = `janua-session=e30.${btoa(JSON.stringify(claims))}.sig; path=/`;
}

beforeEach(() => {
  vi.useFakeTimers();
  FakeSocket.opened = [];
  fetchMock.mockReset();
  vi.stubGlobal('WebSocket', FakeSocket);
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
  document.cookie = 'janua-session=; path=/; max-age=0';
});

describe.each([
  ['approvals', useApprovals],
  ['events', useEventStream],
] as const)('the %s socket', (channel, useHook) => {
  it('opens with a ticket for its own channel, and never with a token', async () => {
    answerWithTickets();
    const { result } = renderHook(() => useHook());
    await pass();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe('/api/nexus/api/v1/realtime/tickets');
    expect(init).toMatchObject({ method: 'POST', body: JSON.stringify({ channel }) });

    const [socket] = FakeSocket.opened;
    expect(socket?.url.pathname).toBe(`/api/v1/${channel}/ws`);
    expect(Object.fromEntries(socket!.url.searchParams)).toEqual({ ticket: 'ticket-1' });

    expect(result.current.connected).toBe(false);
    act(() => socket!.onopen?.());
    expect(result.current.connected).toBe(true);
  });

  it('asks for a new ticket each time it reconnects', async () => {
    answerWithTickets();
    const { result } = renderHook(() => useHook());
    await pass();
    act(() => FakeSocket.opened[0]!.onopen?.());
    act(() => FakeSocket.opened[0]!.onclose?.({ code: 1006 }));
    expect(result.current.connected).toBe(false);

    await pass(5_000);
    expect(FakeSocket.opened.map((s) => s.url.searchParams.get('ticket'))).toEqual([
      'ticket-1',
      'ticket-2',
    ]);
  });

  it('stays closed while nobody is signed in, and asks again every minute', async () => {
    fetchMock.mockImplementation(async () => new Response(null, { status: 401 }));
    renderHook(() => useHook());
    await pass(59_000);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(FakeSocket.opened).toHaveLength(0);

    answerWithTickets();
    await pass(3_000);
    expect(FakeSocket.opened).toHaveLength(1);
  });

  it.each([
    ['fails', async () => new Response(null, { status: 503 })],
    ['cannot be reached', () => Promise.reject(new TypeError('Failed to fetch'))],
  ])('tries again later when the server %s', async (_, failure) => {
    fetchMock.mockImplementationOnce(failure);
    renderHook(() => useHook());
    await pass(500);
    expect(FakeSocket.opened).toHaveLength(0);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    answerWithTickets();
    await pass(5_000);
    expect(FakeSocket.opened).toHaveLength(1);
  });

  it('opens nothing when the page is left before the ticket arrives', async () => {
    let answer: (response: Response) => void = () => undefined;
    fetchMock.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    const { unmount } = renderHook(() => useHook());
    unmount();
    answer(Response.json({ ticket: 'late', expires_in: 30 }, { status: 201 }));
    await pass(120_000);
    expect(FakeSocket.opened).toHaveLength(0);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('gives a guest the token they already hold', async () => {
    readableSession({ sub: 'g-1', roles: ['guest'] });
    renderHook(() => useHook());
    await pass();
    expect(fetchMock).not.toHaveBeenCalled();
    expect([...FakeSocket.opened[0]!.url.searchParams.keys()]).toEqual(['token']);
  });

  it('is not used by the demo', async () => {
    readableSession({ sub: 'd-1', roles: ['demo'] });
    renderHook(() => useHook());
    await pass(120_000);
    expect(fetchMock).not.toHaveBeenCalled();
    expect(FakeSocket.opened).toHaveLength(0);
  });
});
