import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { VoiceMode } from '@/hooks/useVoiceMode';
import { HUD } from '../HUD';
import { SimplifiedView } from '../SimplifiedView';
import { VoiceModeButton } from '../VoiceModeButton';

const simpleViewProps = {
  departments: [],
  pendingApprovals: [],
  chatMessages: [],
  onSendChat: vi.fn(),
  onApprove: vi.fn(),
  onDeny: vi.fn(),
  onDispatchTask: vi.fn(),
  onOpenMarketplace: vi.fn(),
  onToggleViewMode: vi.fn(),
  colyseusConnected: true,
  approvalsConnected: true,
};

const hudProps = {
  activeAgentCount: 0,
  pendingApprovalCount: 0,
  colyseusConnected: true,
  approvalsConnected: true,
  onToggleViewMode: vi.fn(),
};

describe('VoiceModeButton', () => {
  it.each<[VoiceMode, string]>([
    ['user_direct', 'Voice: As me'],
    ['dyad_selva_plus_user', 'Voice: Co-branded'],
    ['agent_identified', 'Voice: Selva agent'],
  ])('names %s in plain words', (mode, text) => {
    render(<VoiceModeButton mode={mode} onClick={vi.fn()} className="" />);
    const button = screen.getByRole('button');
    expect(button).toHaveTextContent(text);
    expect(button.getAttribute('aria-label')).toContain(text);
  });

  it('sits in the simple view header, in the same row as its neighbours', () => {
    const onChangeVoiceMode = vi.fn();
    render(
      <SimplifiedView
        {...simpleViewProps}
        voiceMode="dyad_selva_plus_user"
        onChangeVoiceMode={onChangeVoiceMode}
      />,
    );
    const button = within(screen.getByRole('banner')).getByRole('button', { name: /^Voice:/ });
    expect(button.parentElement).toBe(screen.getByText('Skills').parentElement);
    expect(button.className).not.toMatch(/\b(fixed|absolute)\b/);
    fireEvent.click(button);
    expect(onChangeVoiceMode).toHaveBeenCalledTimes(1);
  });

  it('sits beside the view switch in the game view', () => {
    const onChangeVoiceMode = vi.fn();
    render(
      <HUD {...hudProps} voiceMode="dyad_selva_plus_user" onChangeVoiceMode={onChangeVoiceMode} />,
    );
    const button = screen.getByRole('button', { name: /^Voice:/ });
    expect(button.parentElement).toBe(screen.getByText('Simple View').parentElement);
    expect(button.className).not.toMatch(/\b(fixed|absolute)\b/);
    fireEvent.click(button);
    expect(onChangeVoiceMode).toHaveBeenCalledTimes(1);
  });

  it('is absent where there is no voice to change, such as the demo', () => {
    render(
      <>
        <HUD {...hudProps} />
        <SimplifiedView {...simpleViewProps} />
      </>,
    );
    expect(screen.queryByRole('button', { name: /^Voice:/ })).not.toBeInTheDocument();
  });
});
