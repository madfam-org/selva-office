import { fireEvent, render, screen, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';

import { CampaignDashboard } from '../campaigns/CampaignDashboard';

const { mutate, toast } = vi.hoisted(() => ({ mutate: vi.fn(), toast: vi.fn() }));
const state = vi.hoisted(() => ({ previous: false }));
vi.mock('@/lib/api', () => ({ apiFetch: mutate }));
vi.mock('@/game/PhaserGame', () => ({ gameEventBus: { emit: vi.fn() } }));
vi.mock('@/hooks/useToast', () => ({ useToast: () => ({ addToast: toast }) }));
vi.mock('@/hooks/useTaskBoard', () => ({ useTaskBoard: () => ({ board: null, refresh: mutate }) }));
vi.mock('@/hooks/useScheduledActions', () => ({ useScheduledActions: () => ({ actions: [] }) }));
vi.mock('@/hooks/useSchedules', () => ({ useSchedules: () => ({ schedules: [] }) }));
vi.mock('@/hooks/useCampaigns', () => {
  const pack = { sku_key: 'sample', audience: 'Example audience', ga_readiness: 'ready' };
  return {
    parseTulanaImportJson: mutate,
    useCampaigns: () => ({
      status: 'success',
      lastImport: { accepted: [pack], rejected: [], dispatched_task_ids: [] },
      lastHandoff: state.previous
        ? {
            handoff_id: 'previous-handoff',
            task_id: 'previous-task',
            status: 'queued',
            message: 'CRM handoff queued (HITL)',
          }
        : null,
      importPacks: mutate,
      submitHandoff: mutate,
      submitSchedule: mutate,
      submitFeedback: mutate,
      reset: vi.fn(),
    }),
  };
});

it('does not imply a historical receipt on a fresh draft', () => {
  state.previous = false;
  render(<CampaignDashboard open onClose={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', { name: 'Handoff & Feedback' }));
  const handoff = screen.getByRole('region', { name: 'CRM handoff' });
  expect(handoff).toHaveTextContent('Phynd CRM handoff unavailable');
  expect(handoff).toHaveTextContent(/recipient.*agent.*human approval/);
  expect(handoff).not.toHaveTextContent(/receipt|queue|delivery/);
  expect(screen.getByRole('combobox', { name: 'Active SKU' })).toBeEnabled();
  expect(screen.getByRole('combobox', { name: 'Platform' })).toBeEnabled();
  expect(screen.getByRole('textbox', { name: 'Subreddit' })).toBeEnabled();
  expect(screen.getByRole('textbox', { name: 'Campaign outcome summary' })).toBeEnabled();
  expect(within(handoff).queryByRole('button')).toBeNull();
  expect(mutate).not.toHaveBeenCalled();
  expect(toast).not.toHaveBeenCalled();
});

it('keeps CRM unavailable after editing a draft with a previous queue receipt', () => {
  state.previous = true;
  render(<CampaignDashboard open onClose={vi.fn()} />);
  const openActions = () =>
    fireEvent.click(screen.getByRole('button', { name: 'Handoff & Feedback' }));
  openActions();
  expect(screen.getByDisplayValue('sample (Example audience)')).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText(/Draft variants/), { target: { value: 'Edited copy' } });
  fireEvent.click(screen.getByRole('button', { name: 'Campaign Tasks' }));
  openActions();

  const handoff = screen.getByRole('region', { name: 'CRM handoff' });
  expect(handoff).toHaveTextContent('Phynd CRM handoff unavailable');
  expect(handoff).toHaveTextContent(/recipient.*agent.*human approval/);
  expect(handoff).toHaveTextContent(/earlier request.*queue/);
  expect(handoff).toHaveTextContent(/cannot confirm this draft.*import.*delivery/);
  expect(within(handoff).queryByRole('button')).toBeNull();
  expect(screen.queryByRole('button', { name: /Submit CRM Handoff/i })).toBeNull();
  expect(screen.queryByText(/CRM handoff queued/i)).toBeNull();
  expect(screen.getByLabelText(/Draft variants/)).toHaveValue('Edited copy');
  expect(screen.getByRole('button', { name: 'Submit for scheduling review' })).toBeEnabled();
  expect(screen.getByRole('button', { name: 'Push to Tulana' })).toBeEnabled();
  expect(mutate).not.toHaveBeenCalled();
  expect(toast).not.toHaveBeenCalled();
});
