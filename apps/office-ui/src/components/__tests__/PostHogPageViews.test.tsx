import { render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const nav = vi.hoisted(() => ({ pathname: '/', search: new URLSearchParams() }));
vi.mock('next/navigation', () => ({
  usePathname: () => nav.pathname,
  useSearchParams: () => nav.search,
}));

const posthog = vi.hoisted(() => ({
  __loaded: false,
  init: vi.fn(),
  capture: vi.fn(),
  people: { set_once: vi.fn() },
}));
vi.mock('posthog-js', () => ({ default: posthog }));

/** The key is read when the module loads, so each test loads it again. */
async function loadTracker(key: string) {
  vi.resetModules();
  vi.stubEnv('NEXT_PUBLIC_POSTHOG_KEY', key);
  return (await import('../PostHogPageViews')).PostHogPageViews;
}

const pageViews = () => posthog.capture.mock.calls.filter(([event]) => event === '$pageview').length;

function visit(address: string) {
  const url = new URL(address, 'http://localhost');
  window.history.replaceState({}, '', address);
  nav.pathname = url.pathname;
  nav.search = url.searchParams;
}

describe('PostHogPageViews', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    posthog.__loaded = false;
    posthog.init.mockImplementation(() => {
      posthog.__loaded = true;
    });
    visit('/');
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    window.history.replaceState({}, '', '/');
  });

  it('renders nothing and sends the first page view, after starting PostHog', async () => {
    const Tracker = await loadTracker('phc_test');
    const { container } = render(<Tracker />);
    expect(container).toBeEmptyDOMElement();
    expect(pageViews()).toBe(1);
    expect(posthog.init.mock.invocationCallOrder[0]).toBeLessThan(
      posthog.capture.mock.invocationCallOrder[0],
    );
  });

  it('sends one page view per navigation, and none for a plain re-render', async () => {
    const Tracker = await loadTracker('phc_test');
    const { rerender } = render(<Tracker />);
    rerender(<Tracker />);
    expect(pageViews()).toBe(1);

    visit('/pricing');
    rerender(<Tracker />);
    expect(pageViews()).toBe(2);

    visit('/pricing?plan=team');
    rerender(<Tracker />);
    expect(pageViews()).toBe(3);
    expect(posthog.init).toHaveBeenCalledTimes(1);
  });

  it('records where a first visit came from', async () => {
    visit('/?utm_source=news&utm_medium=email');
    const Tracker = await loadTracker('phc_test');
    render(<Tracker />);
    expect(posthog.people.set_once).toHaveBeenCalledExactlyOnceWith({
      first_utm_source: 'news',
      first_utm_medium: 'email',
      first_utm_campaign: undefined,
    });
  });

  it('sends nothing without a key', async () => {
    visit('/?utm_source=news');
    const Tracker = await loadTracker('');
    render(<Tracker />);
    expect(posthog.init).not.toHaveBeenCalled();
    expect(posthog.capture).not.toHaveBeenCalled();
    expect(posthog.people.set_once).not.toHaveBeenCalled();
  });
});
