import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { UsageProvider } from '../UsageProvider';

vi.mock('../ThemeProvider', () => ({
  useTheme: () => ({ resolved: document.documentElement.dataset.theme }),
}));

const origin = 'https://artwork.example.invalid';
const provider = 'engine-a';
const label = 'engine-a · model-a';
const file = (character: string) => character.repeat(64) + '.svg';
const valid = () => ({
  name: 'Example Labs',
  provider,
  expires_at: Math.floor(Date.now() / 1000) + 90,
  light: { file: file('a'), treatment: 'bare' },
  dark: { file: file('b'), treatment: 'tile' },
});
const row = (mark: unknown, registration = provider) => (
  <UsageProvider provider={registration} mark={mark}>{label}</UsageProvider>
);

beforeEach(() => {
  vi.stubEnv('NEXT_PUBLIC_METRICS_MARK_ORIGIN', origin);
  document.documentElement.dataset.theme = 'night';
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllEnvs();
  vi.useRealTimers();
  delete document.documentElement.dataset.theme;
});

describe('UsageProvider', () => {
  it.each(['', 'http://artwork.invalid', origin + '/', origin + ':443', origin + '?x',
    'https://user@artwork.invalid', 'https://127.0.0.1'])('rejects an unpinned origin %s', (value) => {
    vi.stubEnv('NEXT_PUBLIC_METRICS_MARK_ORIGIN', value);
    expect(render(row(valid())).container.innerHTML).toBe(label);
  });

  it('leaves an absent, malformed, mismatched or expired registration alone', () => {
    const view = render(row(null));
    for (const value of [
      undefined,
      1,
      {},
      { ...valid(), provider: 'engine-b' },
      { ...valid(), name: '' },
      { ...valid(), expires_at: 1 },
      { ...valid(), expires_at: valid().expires_at + 301 },
    ]) {
      view.rerender(row(value));
      expect(view.container.innerHTML).toBe(label);
    }
  });

  it.each([
    '../' + file('a'),
    'https://foreign.invalid/' + file('a'),
    file('a').toUpperCase(),
    file('a') + '?size=40',
    file('a') + '#x',
    file('a').replace('svg', 'gif'),
    file('a') + '\n',
  ])('does not assign a malformed asset %s', (bad) => {
    const mark = valid();
    mark.light.file = bad;
    const { container } = render(row(mark));
    expect(container.querySelector('img')).toBeNull();
    expect(screen.getByText('Example Labs')).toBeVisible();
    expect(screen.getByText('E')).toHaveAttribute('aria-hidden', 'true');
  });

  it('checks the treatment and dark asset separately', () => {
    const mark = valid();
    mark.dark.treatment = 'unknown';
    const { container } = render(row(mark));
    expect(container.querySelector('img')).toBeNull();
  });

  it('follows the theme without a referrer and isolates replacement images', async () => {
    const view = render(row(valid()));
    const image = () => view.container.querySelector('img')!;
    const old = image();
    expect(old).toHaveAttribute('src', origin + '/m/' + file('b'));
    expect(old).toHaveAttribute('alt', '');
    expect(old).toHaveAttribute('aria-hidden', 'true');
    expect(old).toHaveAttribute('width', '20');
    expect(old).toHaveAttribute('referrerpolicy', 'no-referrer');
    expect(old).toHaveAttribute('crossorigin', 'anonymous');
    const attrs = old.getAttributeNames();
    expect(attrs.indexOf('referrerpolicy')).toBeLessThan(attrs.indexOf('src'));
    document.documentElement.dataset.theme = 'day';
    view.rerender(row(valid()));
    await waitFor(() => expect(image()).toHaveAttribute('src', origin + '/m/' + file('a')));
    const next = image();
    expect(next).not.toBe(old);
    fireEvent.error(old);
    expect(image()).toBe(next);
    fireEvent.error(next);
    expect(image()).toBeNull();
    expect(screen.getByText('Example Labs')).toBeVisible();
    view.rerender(row({ ...valid(), provider: 'engine-b' }, 'engine-b'));
    expect(image()).toBeTruthy();
  });

  it('uses an initial for a cached failure even when currentSrc is empty', () => {
    vi.spyOn(HTMLImageElement.prototype, 'complete', 'get').mockReturnValue(true);
    vi.spyOn(HTMLImageElement.prototype, 'naturalWidth', 'get').mockReturnValue(0);
    vi.spyOn(HTMLImageElement.prototype, 'currentSrc', 'get').mockReturnValue('');
    expect(render(row(valid())).container.querySelector('img')).toBeNull();
    expect(screen.getByText('E')).toBeVisible();
  });

  it('expires while open without needing a second request', () => {
    vi.useFakeTimers();
    const { container } = render(row(valid()));
    expect(container.querySelector('img')).toBeTruthy();
    act(() => { vi.advanceTimersByTime(90_000); });
    expect(container.innerHTML).toBe(label);
  });
});
