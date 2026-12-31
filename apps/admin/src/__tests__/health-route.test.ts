// @vitest-environment node
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { GET } from '../app/api/health/route';

const API = 'https://api.example.test';

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  vi.stubEnv('NEXT_PUBLIC_API_URL', API);
  fetchMock = vi.fn();
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

// The pods' own probes call this route, so every case also expects a 200: an
// API that is down must be reported here, never restart the admin.
describe('GET /api/health', () => {
  it('asks nexus-api at the address it serves', async () => {
    fetchMock.mockResolvedValue(new Response('{}', { status: 200 }));

    const res = await GET();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe(`${API}/api/v1/health/health`);
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ status: 'ok', api: 'connected' });
  });

  it('reports an API that answers with an error', async () => {
    fetchMock.mockResolvedValue(new Response('', { status: 503 }));

    const res = await GET();

    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ status: 'degraded', api: 'unreachable' });
  });

  it('reports an API that does not answer', async () => {
    fetchMock.mockRejectedValue(new Error('timeout'));

    const res = await GET();

    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ status: 'degraded', api: 'unreachable' });
  });
});
