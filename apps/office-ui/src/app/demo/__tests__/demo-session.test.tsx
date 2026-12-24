import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import DemoPage from '../page';

vi.mock('@/components/OfficeExperience', () => ({
  OfficeExperience: ({ mode }: { mode: string }) => <div>office: {mode}</div>,
}));
vi.mock('@/components/PreJoinScreen', () => ({
  PreJoinScreen: () => null,
  shouldSkipPreJoin: () => true,
}));

describe('entering the demo', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    document.cookie = 'janua-session=; path=/; max-age=0';
  });

  it('opens the demo office for a visitor', () => {
    render(<DemoPage />);
    fireEvent.click(screen.getByRole('button', { name: 'Enter Demo' }));
    expect(screen.getByText('office: demo')).toBeInTheDocument();
  });

  it('does not open a real office as a demo for someone signed in', () => {
    // The browser drops a script's write over an httpOnly cookie, without an error.
    vi.spyOn(document, 'cookie', 'set').mockImplementation(() => undefined);
    render(<DemoPage />);
    fireEvent.click(screen.getByRole('button', { name: 'Enter Demo' }));
    expect(screen.queryByText('office: demo')).toBeNull();
    expect(screen.getByRole('link', { name: 'Open your office' })).toHaveAttribute('href', '/office');
  });
});
