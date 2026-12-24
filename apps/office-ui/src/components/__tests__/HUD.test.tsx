import { render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { HUD } from '../HUD';
import { MediaControls } from '../MediaControls';

describe('HUD', () => {
  // Panels used to float at fixed offsets over the HUD and cover it. In its grid
  // they cannot: whatever grows pushes the rest along.
  it('lays out the controls, the call and the personal settings in its own grid', () => {
    render(
      <HUD
        activeAgentCount={5}
        pendingApprovalCount={0}
        colyseusConnected
        approvalsConnected
        userName="Aldo"
        onToggleViewMode={vi.fn()}
        controls={<button>Ops Feed</button>}
        callControls={
          <MediaControls
            audioEnabled
            videoEnabled
            onToggleAudio={vi.fn()}
            onToggleVideo={vi.fn()}
            visible
          />
        }
        videos={<div data-testid="videos" />}
        personal={<button>Avatar</button>}
      />,
    );
    const hud = screen.getByRole('group', { name: 'Game HUD' });
    expect(hud).toHaveClass('grid');
    for (const panel of [
      within(hud).getByRole('button', { name: 'Ops Feed' }),
      within(hud).getByRole('button', { name: 'Avatar' }),
      within(hud).getByRole('button', { name: 'Mute microphone' }),
      within(hud).getByRole('button', { name: /approval queue/ }),
      within(hud).getByTestId('videos'),
    ]) {
      for (let el: HTMLElement | null = panel; el && el !== hud; el = el.parentElement) {
        expect(el.className).not.toMatch(/(^|\s)(\w+:)?(absolute|fixed)(\s|$)/);
      }
    }
  });
});
