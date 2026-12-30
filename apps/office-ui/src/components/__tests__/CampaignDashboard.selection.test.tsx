import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';

import { CampaignDashboard } from '../campaigns/CampaignDashboard';

const { request, refresh, toast } = vi.hoisted(() => ({
  request: vi.fn(),
  refresh: vi.fn(),
  toast: vi.fn(),
}));
vi.mock('@/lib/api', () => ({ apiFetch: request }));
vi.mock('@/game/PhaserGame', () => ({ gameEventBus: { emit: vi.fn() } }));
vi.mock('@/hooks/useToast', () => ({ useToast: () => ({ addToast: toast }) }));
vi.mock('@/hooks/useTaskBoard', () => ({ useTaskBoard: () => ({ board: null, refresh }) }));
vi.mock('@/hooks/useScheduledActions', () => ({ useScheduledActions: () => ({ actions: [] }) }));
vi.mock('@/hooks/useSchedules', () => ({ useSchedules: () => ({ schedules: [] }) }));

const pack = {
  sku_key: 'A',
  audience: 'First audience',
  ga_readiness: 'ready',
  value_prop: 'First copy',
  last_verified_at: '2026-01-01T00:00:00Z',
  proof_points: [{ label: 'Fixture', source: 'Example' }],
  do_not_claim: ['unverified'],
};
const revised = { ...pack, audience: 'Changed audience', value_prop: 'Revised copy' };
const other = { ...pack, sku_key: 'B', audience: 'Other audience', value_prop: 'Other copy' };
const button = (name: string) => screen.getByRole('button', { name });
const active = () => screen.getByRole('combobox', { name: 'Active SKU' });
const draft = () => screen.getByLabelText(/Draft variants/);
const summary = () => screen.getByLabelText('Campaign outcome summary');
const select = (value: string) => fireEvent.change(active(), { target: { value } });
const schedule = () => button('Submit for scheduling review');
const feedback = () => button('Push to Tulana');

async function load(accepted: typeof pack[], failed = false) {
  fireEvent.click(button('Import'));
  fireEvent.change(screen.getByRole('textbox'), {
    target: { value: JSON.stringify(accepted.length ? accepted : [pack]) },
  });
  request.mockResolvedValueOnce(new Response(JSON.stringify({
    accepted,
    rejected: accepted.length ? [] : [{ sku_key: 'A', errors: ['Missing evidence'] }],
    ranked_sku_keys: accepted.map((item) => item.sku_key),
    dispatched_task_ids: [],
  }), { status: failed ? 503 : 200 }));
  fireEvent.click(button('Import Tulana Pack'));
  await screen.findByRole('button', { name: 'Import Tulana Pack' });
  fireEvent.click(button('Handoff & Feedback'));
}

function expectManualImports(count: number) {
  expect(request).toHaveBeenCalledTimes(count);
  for (const [path, init] of request.mock.calls) {
    expect(path).toBe('/api/v1/campaigns/import-tulana-pack');
    const body = JSON.parse(init.body);
    expect(body).not.toHaveProperty('dispatch_tasks');
    expect(body).not.toHaveProperty('planning_mode');
  }
  expect(refresh).not.toHaveBeenCalled();
}

beforeEach(() => {
  vi.resetAllMocks();
  render(<CampaignDashboard open onClose={vi.fn()} />);
});

it.each([other, revised])('requires a current selection on replacement by $audience', async (row) => {
  await load([pack]);
  expect(active()).toHaveValue('A');
  expect(screen.getByText(pack.value_prop)).toBeVisible();
  await load([row]);
  expect(active()).toHaveValue('');
  expect(screen.queryByText(pack.value_prop)).toBeNull();
  expect(schedule()).toBeDisabled();
  expect(feedback()).toBeDisabled();
  select(row.sku_key);
  expect(screen.getByText(row.value_prop)).toBeVisible();
  expect(screen.getByText(row.audience)).toBeVisible();
  expect(schedule()).toBeDisabled();
  fireEvent.change(draft(), { target: { value: 'New draft for this selection' } });
  expect(schedule()).toBeEnabled();
  expectManualImports(2);
});

it.each([other, revised])('keeps earlier text separate from $audience', async (row) => {
  await load([pack]);
  fireEvent.change(draft(), { target: { value: 'Earlier draft' } });
  fireEvent.change(summary(), { target: { value: 'Earlier summary' } });
  await load([row]);
  expect(active()).toHaveValue('');
  expect(draft()).toHaveAccessibleDescription(/previous selection/);
  expect(summary()).toHaveAccessibleDescription(/previous selection/);
  expect(button('Clear previous text')).toBeEnabled();
  expect(schedule()).toBeDisabled();
  select(row.sku_key);
  expect(screen.getByText(row.value_prop)).toBeVisible();
  expect(draft()).toHaveValue('Earlier draft');
  expect(summary()).toHaveValue('Earlier summary');
  expect(draft()).toHaveAttribute('readonly');
  expect(summary()).toHaveAttribute('readonly');
  expect(schedule()).toBeDisabled();
  expect(feedback()).toBeDisabled();
  fireEvent.click(button('Clear previous text'));
  expect(draft()).toHaveValue('');
  expect(summary()).toHaveValue('');
  expect(draft()).not.toHaveAttribute('readonly');
  expect(summary()).not.toHaveAttribute('readonly');
  expect(schedule()).toBeDisabled();
  fireEvent.change(draft(), { target: { value: 'New draft for this selection' } });
  expect(schedule()).toBeEnabled();
  expectManualImports(2);
});

it('allows returning to the same accepted row without losing text', async () => {
  await load([pack, other]);
  fireEvent.change(summary(), { target: { value: 'Summary for A' } });
  select('B');
  expect(feedback()).toBeDisabled();
  expect(schedule()).toBeDisabled();
  select('A');
  expect(summary()).toHaveValue('Summary for A');
  expect(feedback()).toBeEnabled();
  expectManualImports(1);
});

it('separates a refused request from a successful import with zero accepted SKUs', async () => {
  await load([pack]);
  fireEvent.change(draft(), { target: { value: 'Draft for A' } });
  await load([other], true);
  expect(active()).toHaveValue('A');
  expect(draft()).toHaveValue('Draft for A');
  expect(schedule()).toBeEnabled();
  await load([]);
  expect(active()).toHaveValue('');
  expect(screen.queryByText(pack.value_prop)).toBeNull();
  expect(draft()).toHaveValue('Draft for A');
  expect(schedule()).toBeDisabled();
  expect(feedback()).toBeDisabled();
  expectManualImports(3);
});

it('blocks ambiguous duplicate keys while leaving unambiguous SKUs usable', async () => {
  await load([pack, revised, other]);
  expect(screen.getByText(/appears more than once/)).toBeVisible();
  expect(screen.queryByText(pack.value_prop)).toBeNull();
  expect(screen.queryByText(revised.value_prop)).toBeNull();
  expect(schedule()).toBeDisabled();
  expect(feedback()).toBeDisabled();
  select('B');
  expect(screen.getByText(other.value_prop)).toBeVisible();
  expect(schedule()).toBeDisabled();
  fireEvent.change(draft(), { target: { value: 'New draft for this selection' } });
  expect(schedule()).toBeEnabled();
  select('');
  expect(active()).toHaveValue('');
  expect(schedule()).toBeDisabled();
  expectManualImports(1);
});

it('requires a draft for this item even when feedback or imported copy is available', async () => {
  await load([pack, other]);
  expect(screen.getByText(pack.value_prop)).toBeVisible();
  fireEvent.change(summary(), { target: { value: 'Outcome only' } });
  expect(feedback()).toBeEnabled();
  for (const value of ['', ' \n\t', '---', '\t--- \n\n---\r\n', '\u200b\u200d\ufeff']) {
    fireEvent.change(draft(), { target: { value } });
    expect(schedule()).toBeDisabled();
    fireEvent.click(schedule());
  }
  fireEvent.change(draft(), { target: { value: 'A new draft' } });
  expect(schedule()).toBeEnabled();
  select('B');
  expect(schedule()).toBeDisabled();
  select('A');
  expect(schedule()).toBeEnabled();
  fireEvent.change(draft(), { target: { value: '' } });
  expect(schedule()).toBeDisabled();
  expect(feedback()).toBeEnabled();
  expectManualImports(1);
});
