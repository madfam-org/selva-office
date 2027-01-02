import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { OfficeExperienceProps } from '@/components/OfficeExperience';

const apiFetch = vi.fn();
const mounts = vi.fn();
const replace = vi.fn();
const skipPreJoin = vi.fn(() => true);

vi.mock('@/lib/api', () => ({ apiFetch: (...args: unknown[]) => apiFetch(...args) }));
vi.mock('next/navigation', () => ({ useRouter: () => ({ replace }) }));
vi.mock('@/components/PreJoinScreen', () => ({
  PreJoinScreen: () => <p>Pre-join</p>,
  shouldSkipPreJoin: () => skipPreJoin(),
}));
vi.mock('@/components/OfficeExperience', async () => {
  const { useEffect } = await import('react');
  return {
    OfficeExperience: ({ voiceMode, onChangeVoiceMode }: OfficeExperienceProps) => {
      useEffect(() => {
        mounts();
      }, []);
      return (
        <button type="button" onClick={onChangeVoiceMode}>
          office voice {voiceMode}
        </button>
      );
    },
  };
});

import OfficePage from '../page';

const PHRASE = 'I confirm the agent identifies itself';

function json(body: unknown) {
  return { ok: true, status: 200, json: async () => body, text: async () => '' };
}

function status(voice_mode: string) {
  return { voice_mode, onboarding_complete: true, clause_version: 'v1' };
}

describe('OfficePage outbound voice', () => {
  beforeEach(() => {
    mounts.mockClear();
    replace.mockClear();
    skipPreJoin.mockReturnValue(true);
    apiFetch.mockReset();
    apiFetch.mockImplementation(async (path: string, init?: RequestInit) => {
      if (init?.method === 'PUT') return json(status('agent_identified'));
      if (path.includes('/preview/')) {
        const mode = path.split('/').pop();
        return json({
          mode,
          label: 'Label',
          typed_phrase: PHRASE,
          heads_up: 'Heads up',
          clause_body: 'Clause',
          clause_version: 'v1',
        });
      }
      return json(status('dyad_selva_plus_user'));
    });
  });

  afterEach(() => {
    window.history.replaceState({}, '', '/');
  });

  it.each([
    [401, /session expired/i],
    [403, /does not have access/i],
    [503, /couldn’t check/i],
  ] as const)('stops on a failed access check (%s) without mounting the office', async (code, message) => {
    apiFetch.mockResolvedValueOnce({ ok: false, status: code });
    render(<OfficePage />);
    expect(await screen.findByRole('alert')).toHaveTextContent(message);
    expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', '/login?redirect=%2Foffice');
    expect(replace).not.toHaveBeenCalled();
    expect(mounts).not.toHaveBeenCalled();
    expect(apiFetch).toHaveBeenCalledTimes(1);
  });

  it('allows manual recovery after an invalid status and only then enters the office', async () => {
    apiFetch.mockResolvedValueOnce(json({ onboarding_complete: 'yes' }));
    render(<OfficePage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Try again' }));
    await screen.findByText('office voice dyad_selva_plus_user');
    expect(mounts).toHaveBeenCalledTimes(1);
    expect(apiFetch).toHaveBeenCalledTimes(2);
  });

  it('consumes the entry flag without skipping pre-join', async () => {
    window.history.replaceState({}, '', '/office?sso=1');
    skipPreJoin.mockReturnValue(false);
    render(<OfficePage />);
    await screen.findByText('Pre-join');
    expect(window.location.pathname + window.location.search).toBe('/office');
    expect(mounts).not.toHaveBeenCalled();
  });

  it('still requires onboarding before joining', async () => {
    apiFetch.mockResolvedValueOnce(json({ onboarding_complete: false, voice_mode: null }));
    render(<OfficePage />);
    await waitFor(() => expect(replace).toHaveBeenCalledWith('/onboarding'));
    expect(mounts).not.toHaveBeenCalled();
  });

  it('hands the voice control to the office and adds no button over it', async () => {
    render(<OfficePage />);
    await screen.findByText('office voice dyad_selva_plus_user');
    expect(screen.getAllByRole('button')).toHaveLength(1);
  });

  it('shows the new choice after a change without leaving the room', async () => {
    render(<OfficePage />);
    fireEvent.click(await screen.findByText('office voice dyad_selva_plus_user'));
    expect(screen.getByRole('dialog')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Choose your outbound voice'), {
      target: { value: 'agent_identified' },
    });
    fireEvent.change(await screen.findByLabelText('Type the phrase below to confirm'), {
      target: { value: PHRASE },
    });
    await waitFor(() => expect(screen.getByText('Save voice mode')).toBeEnabled());
    fireEvent.click(screen.getByText('Save voice mode'));

    expect(await screen.findByText('office voice agent_identified')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(mounts).toHaveBeenCalledTimes(1);
  });
});
