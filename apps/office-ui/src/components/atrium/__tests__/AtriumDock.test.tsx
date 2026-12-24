import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AtriumDock } from '../AtriumDock';
import { ATRIUM_CATALOG, resolveLaunchUrl } from '@/lib/atrium/catalog';
import { useAtriumStore } from '@/stores/atrium-windows';

vi.mock('@/hooks/useIsMadfamAdmin', () => ({ useIsMadfamAdmin: () => false }));

const platform = ATRIUM_CATALOG.find((p) => !p.adminOnly && resolveLaunchUrl(p, 'app'))!;

beforeEach(() => useAtriumStore.getState()._reset());

describe('AtriumDock on an upright phone', () => {
  it('waits behind a tab that opens and closes it', () => {
    render(<AtriumDock />);
    const dock = screen.getByTestId('atrium-dock');
    expect(dock).toHaveClass('hidden', 'md:flex');

    const tab = screen.getByRole('button', { name: 'Show Atrium platforms' });
    expect(tab).toHaveAttribute('aria-expanded', 'false');
    expect(tab).toHaveAttribute('aria-controls', dock.id);

    fireEvent.click(tab);
    expect(dock).not.toHaveClass('hidden');
    fireEvent.click(screen.getByRole('button', { name: 'Hide Atrium platforms' }));
    expect(dock).toHaveClass('hidden');
  });

  it('gets out of the way when a platform opens', () => {
    render(<AtriumDock />);
    fireEvent.click(screen.getByRole('button', { name: 'Show Atrium platforms' }));
    fireEvent.click(screen.getByTestId(`atrium-dock-${platform.slug}`));
    expect(useAtriumStore.getState().windows[platform.slug]).toBeDefined();
    expect(screen.getByTestId('atrium-dock')).toHaveClass('hidden');
  });
});
