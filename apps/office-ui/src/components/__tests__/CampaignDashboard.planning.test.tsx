import { act, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';

import { useCampaigns } from '@/hooks/useCampaigns';

import { CampaignDashboard } from '../campaigns/CampaignDashboard';

const { request, toast, refresh } = vi.hoisted(() => ({
  request: vi.fn(),
  toast: vi.fn(),
  refresh: vi.fn(),
}));
vi.mock('@/lib/api', () => ({ apiFetch: request }));
vi.mock('@/game/PhaserGame', () => ({ gameEventBus: { emit: vi.fn() } }));
vi.mock('@/hooks/useToast', () => ({ useToast: () => ({ addToast: toast }) }));
vi.mock('@/hooks/useTaskBoard', () => ({ useTaskBoard: () => ({ board: null, refresh }) }));
vi.mock('@/hooks/useScheduledActions', () => ({ useScheduledActions: () => ({ actions: [] }) }));
vi.mock('@/hooks/useSchedules', () => ({ useSchedules: () => ({ schedules: [] }) }));

const pack = {
  sku_key: 'demo',
  audience: 'reviewers',
  ga_readiness: 'ready',
  last_verified_at: '2026-01-01T00:00:00Z',
  proof_points: [{ label: 'Fixture', source: 'Example' }],
  do_not_claim: ['unverified'],
};
const raw = JSON.stringify([pack]);
const button = (name: string) => screen.getByRole('button', { name });
const planning = () => screen.getByRole('checkbox', { name: /planning/i });
const paste = (value = raw) => fireEvent.change(screen.getByRole('textbox'), { target: { value } });
const submit = () => fireEvent.click(button('Import and request planning'));
const success = (ids: string[] = []) =>
  new Response(JSON.stringify({
    accepted: [pack], rejected: [], ranked_sku_keys: ['demo'], dispatched_task_ids: ids,
  }));
const open = () => {
  const show = (visible: boolean) => <CampaignDashboard open={visible} onClose={vi.fn()} />;
  const { rerender } = render(show(true));
  return () => {
    rerender(show(false));
    rerender(show(true));
  };
};
function holdResponse() {
  let reply!: (response: Response) => void;
  request.mockReturnValueOnce(new Promise<Response>((resolve) => { reply = resolve; }));
  return (response: Response) => act(async () => { reply(response); });
}
function checkRequest(index: number, plan: boolean) {
  const [route, init] = request.mock.calls[index];
  expect(route).toBe('/api/v1/campaigns/import-tulana-pack');
  expect(init.method).toBe('POST');
  expect(init.headers['Idempotency-Key']).toMatch(/^tulana-import-ui:/);
  expect(JSON.parse(init.body)).toEqual({
    packs: [pack],
    allow_blocked: false,
    ...(plan ? { planning_mode: 'review_only' } : {}),
  });
}

beforeEach(() => {
  vi.resetAllMocks();
});

it('ignores pasted flags and imports without requesting a plan or switching to tasks', async () => {
  request.mockResolvedValueOnce(success());
  open();
  expect(planning()).not.toBeChecked();
  paste(JSON.stringify({
    packs: [pack], dispatch_tasks: true, planning_mode: 'review_only', allow_blocked: true,
  }));
  fireEvent.click(button('Import Tulana Pack'));
  expect(await screen.findByText('Last import')).toBeVisible();
  expect(request).toHaveBeenCalledTimes(1);
  checkRequest(0, false);
  expect(refresh).not.toHaveBeenCalled();
});

it('binds the opt-in to the current JSON, import options and open tab', () => {
  const reopen = open();
  expect(planning()).toBeDisabled();
  paste();
  fireEvent.click(planning());
  expect(planning()).toBeChecked();
  paste(raw + ' ');
  expect(planning()).not.toBeChecked();
  fireEvent.click(planning());
  fireEvent.click(screen.getByRole('checkbox', { name: /blocked/i }));
  expect(planning()).not.toBeChecked();
  fireEvent.click(planning());
  fireEvent.click(button('Campaign Tasks'));
  fireEvent.click(button('Import'));
  expect(planning()).not.toBeChecked();
  fireEvent.click(planning());
  reopen();
  expect(screen.getByRole('textbox')).toHaveValue('');
  expect(planning()).not.toBeChecked();
  expect(request).not.toHaveBeenCalled();
});

it('requests tasks once, waits for task IDs, then requires a fresh choice', async () => {
  const reply = holdResponse();
  open();
  paste();
  expect(planning()).toHaveAccessibleName(/for review only/i);
  expect(planning()).toHaveAccessibleDescription(/AI.*human review.*separately/i);
  fireEvent.click(planning());
  const action = button('Import and request planning');
  fireEvent.click(action);
  fireEvent.click(action);
  expect(action).toBeDisabled();
  expect(planning()).not.toBeChecked();
  expect(planning()).toBeDisabled();
  expect(screen.getByRole('textbox')).toBeDisabled();
  expect(request).toHaveBeenCalledTimes(1);
  checkRequest(0, true);
  expect(refresh).not.toHaveBeenCalled();
  await reply(success(['task']));
  expect(refresh).toHaveBeenCalledTimes(1);
  expect(button('Campaign Tasks')).toHaveAttribute('aria-current', 'page');
  fireEvent.click(button('Import'));
  expect(planning()).not.toBeChecked();
  expect(request).toHaveBeenCalledTimes(1);
});

it('warns without retrying when an older API accepts an import but ignores the choice', async () => {
  request.mockResolvedValueOnce(success());
  open();
  paste();
  fireEvent.click(planning());
  submit();
  expect(await screen.findByText('Last import')).toBeVisible();
  expect(toast).toHaveBeenCalledWith(expect.stringMatching(/check Campaign Tasks/i), 'warning');
  expect(toast).not.toHaveBeenCalledWith(expect.anything(), 'success');
  expect(request).toHaveBeenCalledTimes(1);
  checkRequest(0, true);
  expect(refresh).not.toHaveBeenCalled();
  expect(planning()).not.toBeChecked();
});

it('never infers task creation from the request alone', async () => {
  request.mockResolvedValueOnce(new Response(JSON.stringify({
    accepted: [], rejected: [{ sku_key: 'demo', errors: ['Missing proof'] }],
    ranked_sku_keys: [], dispatched_task_ids: [],
  })));
  open();
  paste();
  fireEvent.click(planning());
  submit();
  expect(await screen.findByText(/Missing proof/)).toBeVisible();
  expect(planning()).not.toBeChecked();
  expect(refresh).not.toHaveBeenCalled();
  expect(toast).not.toHaveBeenCalledWith(expect.anything(), 'success');
});

it('resets planning after a parse error or uncertain response without echoing the payload', async () => {
  open();
  paste('private fixture');
  fireEvent.click(planning());
  submit();
  expect(request).not.toHaveBeenCalled();
  expect(planning()).not.toBeChecked();
  expect(JSON.stringify(toast.mock.calls)).not.toContain('private fixture');
  paste();
  request.mockRejectedValueOnce(new Error('private fixture'));
  fireEvent.click(planning());
  submit();
  expect(await screen.findByRole('alert')).toHaveTextContent(/check Campaign Tasks/i);
  expect(screen.queryByText('private fixture')).toBeNull();
  expect(planning()).not.toBeChecked();
  expect(screen.getByRole('textbox')).toHaveValue(raw);
  request.mockResolvedValueOnce(success());
  fireEvent.click(button('Import Tulana Pack'));
  await waitFor(() => expect(screen.queryByRole('alert')).toBeNull());
  expect(await screen.findByText('Last import')).toBeVisible();
  checkRequest(0, true);
  checkRequest(1, false);
  expect(request).toHaveBeenCalledTimes(2);
});

it.each([true, false])('ignores a closed import during a new one (old success %s)', async (ok) => {
  const old = holdResponse();
  const current = holdResponse();
  const reopen = open();
  paste();
  fireEvent.click(planning());
  submit();
  reopen();
  paste();
  fireEvent.click(button('Import Tulana Pack'));
  await old(ok ? success(['prior']) : new Response(null, { status: 503 }));
  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.queryByText('Last import')).toBeNull();
  expect(planning()).toBeDisabled();
  expect(refresh).not.toHaveBeenCalled();
  expect(toast).not.toHaveBeenCalled();
  await current(success());
  expect(screen.getByText('Last import')).toBeVisible();
  expect(request).toHaveBeenCalledTimes(2);
  checkRequest(0, true);
  checkRequest(1, false);
});

it('keeps the chosen tab if a requested task is confirmed later', async () => {
  const reply = holdResponse();
  open();
  paste();
  fireEvent.click(planning());
  submit();
  fireEvent.click(button('Handoff & Feedback'));
  await reply(success(['task']));
  expect(button('Handoff & Feedback')).toHaveAttribute('aria-current', 'page');
  expect(refresh).toHaveBeenCalledTimes(1);
  expect(request).toHaveBeenCalledTimes(1);
});

it('locks the import before the button can re-render and retires replies on unmount', async () => {
  const reply = holdResponse();
  const { result, unmount } = renderHook(() => useCampaigns());
  const body = {
    packs: [{ ...pack, ga_readiness: 'ready' as const }], planning_mode: 'review_only' as const,
  };
  let pending!: ReturnType<typeof result.current.importPacks>;
  await act(async () => {
    pending = result.current.importPacks(body);
    expect(await result.current.importPacks(body)).toBeNull();
  });
  expect(request).toHaveBeenCalledTimes(1);
  unmount();
  await reply(success(['prior']));
  expect(await pending).toBeNull();
});
