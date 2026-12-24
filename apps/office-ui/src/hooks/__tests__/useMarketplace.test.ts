import { act, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { WireMarketplaceListResponse } from '@selva/shared-types';
import { useMarketplace } from '../useMarketplace';

const page = (entries: WireMarketplaceListResponse['entries']): WireMarketplaceListResponse => ({
  entries,
  total: entries.length,
  limit: 50,
  offset: 0,
});

const answer = (body: unknown) =>
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => body }));

describe('useMarketplace', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('takes the skills out of the page the API sends', async () => {
    const skill = {
      id: 's1',
      name: 'Code Review Pro',
      description: 'Reviews code',
      author: 'alice',
      version: '1.0.0',
      readme: null,
      download_url: null,
      category: 'coding',
      tags: [],
      downloads: 1,
      avg_rating: null,
      rating_count: 0,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    };
    answer(page([skill]));
    const { result } = renderHook(() => useMarketplace());
    await act(() => result.current.fetchEntries());
    expect(result.current.entries).toEqual([skill]);
    expect(result.current.status).toBe('idle');
  });

  it('has an empty list when nothing is published, which the panel says in words', async () => {
    answer(page([]));
    const { result } = renderHook(() => useMarketplace());
    await act(() => result.current.fetchEntries());
    expect(result.current.entries).toEqual([]);
  });
});
