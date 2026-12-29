import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { crmEmailReview } from '@selva/ui';
import { useApprovals } from '../useApprovals';

const { api, demo } = vi.hoisted(() => ({ api: vi.fn(), demo: vi.fn() }));
let receive: (event: unknown) => void;
vi.mock('@/lib/api', () => ({ apiFetch: api, isDemo: demo }));
vi.mock('@/lib/analytics/posthog', () => ({ trackEvent: vi.fn() }));
vi.mock('@/hooks/useLiveSocket', () => ({
  useLiveSocket: (_channel: string, _url: string, options: { onMessage: typeof receive }) => {
    receive = options.onMessage;
    return true;
  },
}));

const stub = {
  id: 'review',
  agent_id: 'assistant',
  status: 'pending',
  action_category: 'email_send',
  action_type: 'email_send',
  payload: { review_kind: 'crm_email', preview_required: true },
};
const detail = {
  ...stub,
  payload: {
    review_kind: 'crm_email',
    action: 'email',
    category: 'email_send',
    action_category: 'email_send',
    recipient: 'review@example.invalid',
    subject: 'Subject',
    draft_content: 'Draft text',
    task_id: 'pending',
    reasoning: 'Please review',
  },
};
const ok = (body: unknown) => ({ ok: true, json: async () => body });
const announce = () => receive({ type: 'approval_request', payload: stub });

function deferredRead() {
  let finish!: (response: unknown) => void;
  api.mockReturnValueOnce(
    new Promise((resolve) => {
      finish = resolve;
    }),
  );
  return async (value: unknown) =>
    act(async () => {
      finish(ok(value));
    });
}

describe('private CRM approval previews', () => {
  beforeEach(() => {
    api.mockReset();
    demo.mockReset().mockReturnValue(false);
  });

  it.each(['approval_batch', 'approval_request'])(
    'loads only the matching pending draft for %s',
    async (type) => {
      api.mockResolvedValueOnce(ok(detail));
      const { result, rerender } = renderHook(() => useApprovals());
      await act(async () => {
        receive({ type, payload: type === 'approval_batch' ? [stub] : stub });
      });
      rerender();
      expect(api).toHaveBeenCalledTimes(1);
      expect(api).toHaveBeenCalledWith('/api/v1/approvals/review', {
        method: 'GET',
        cache: 'no-store',
      });
      const request = result.current.pendingApprovals[0]!;
      expect(request.payload).toEqual(detail.payload);
      expect(crmEmailReview(request)?.complete).toBe(true);
      expect(await result.current.approve(request.id)).toBe(false);
      expect(api).toHaveBeenCalledTimes(1);
    },
  );

  it('does not load unrelated, already complete, resolved or demo requests', async () => {
    const { rerender } = renderHook(() => useApprovals());
    await act(async () => {
      receive({
        type: 'approval_batch',
        payload: [{ ...stub, payload: {} }, detail, { ...stub, status: 'denied' }],
      });
    });
    demo.mockReturnValue(true);
    rerender();
    await act(async () => {
      announce();
    });
    expect(api).not.toHaveBeenCalled();
  });

  it.each([
    { id: 'other' },
    { agent_id: 'other' },
    { status: 'approved' },
    { action_type: 'other' },
    { action_category: 'other' },
    { payload: stub.payload },
    { payload: { ...detail.payload, subject: ' ' } },
    { payload: { ...detail.payload, preview_required: true } },
  ])('discards mismatched or incomplete details without another read', async (fields) => {
    api.mockResolvedValueOnce(ok({ ...detail, ...fields }));
    const { result } = renderHook(() => useApprovals());
    await act(async () => {
      announce();
    });
    expect(result.current.pendingApprovals[0]?.payload).toEqual(stub.payload);
    expect(api).toHaveBeenCalledTimes(1);
  });

  it.each(['http', 'network', 'json'])(
    'keeps denial available after a failed %s read',
    async (kind) => {
      if (kind === 'network') api.mockRejectedValueOnce(new Error('offline'));
      else
        api.mockResolvedValueOnce({
          ok: kind === 'json',
          json: async () => {
            throw new Error('invalid');
          },
        });
      const { result } = renderHook(() => useApprovals());
      await act(async () => {
        announce();
      });
      const request = result.current.pendingApprovals[0]!;
      expect(crmEmailReview(request)?.complete).toBe(false);
      expect(await result.current.approve(request.id, undefined, request)).toBe(false);
      expect(api).toHaveBeenCalledTimes(1);
      api.mockResolvedValueOnce(ok({}));
      await act(async () => {
        expect(await result.current.deny(request.id)).toBe(true);
      });
      expect(api.mock.calls[1]?.[0]).toMatch(/\/deny$/);
      expect(JSON.parse(api.mock.calls[1]?.[1].body)).toEqual({});
    },
  );

  it('never restores a resolved request', async () => {
    const finish = deferredRead();
    const { result } = renderHook(() => useApprovals());
    act(() => {
      announce();
    });
    act(() => {
      receive({ type: 'approval_resolved', payload: { id: stub.id } });
    });
    await finish(detail);
    expect(result.current.pendingApprovals).toEqual([]);
  });

  it.each(['approval_batch', 'approval_request'])(
    'ignores an earlier response after replacement by %s',
    async (type) => {
      const earlier = deferredRead();
      const latest = deferredRead();
      const { result } = renderHook(() => useApprovals());
      act(() => {
        announce();
      });
      act(() => {
        receive({ type, payload: type === 'approval_batch' ? [stub] : stub });
      });
      expect(api).toHaveBeenCalledTimes(2);
      await latest(detail);
      await earlier({ ...detail, payload: { ...detail.payload, subject: 'Expired' } });
      expect(result.current.pendingApprovals[0]?.payload).toEqual(detail.payload);
    },
  );
});
