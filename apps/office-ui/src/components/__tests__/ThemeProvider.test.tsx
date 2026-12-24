// The inline script in <head> picks the theme before the first paint, and
// ThemeProvider takes over once React runs. They must agree at every hour, or
// the page changes colour after it loads and drops the operator's saved choice.
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { renderToString } from 'react-dom/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { STORAGE_KEY, THEME_INIT_SCRIPT } from '@/lib/theme-init';
import { ThemeProvider } from '../ThemeProvider';
import { ThemeToggle } from '../ThemeToggle';

const HOURS = Array.from({ length: 24 }, (_, hour) => hour);
const SAVED = [null, 'auto', 'day', 'night', 'not-a-mode'] as const;
const html = document.documentElement;
const theme = () => html.getAttribute('data-theme');

const app = (
  <ThemeProvider>
    <ThemeToggle />
  </ThemeProvider>
);

function setClock(hour: number, minute = 30) {
  vi.setSystemTime(new Date(2026, 11, 23, hour, minute));
}

function save(mode: string | null) {
  if (mode === null) localStorage.removeItem(STORAGE_KEY);
  else localStorage.setItem(STORAGE_KEY, mode);
}

/** What the browser does before React: the server's attribute, then the script. */
function loadPage(): string | null {
  html.setAttribute('data-theme', 'night');
  new Function(THEME_INIT_SCRIPT)();
  return theme();
}

/** Mounts the app and returns every theme <html> had from then on, in order. */
function mountAndRecord(): (string | null)[] {
  const observer = new MutationObserver(() => undefined);
  observer.observe(html, { attributeFilter: ['data-theme'], attributeOldValue: true });
  render(app);
  const seen = [...observer.takeRecords().map((record) => record.oldValue), theme()];
  observer.disconnect();
  return seen;
}

beforeEach(() => {
  vi.useFakeTimers();
  localStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  localStorage.clear();
  html.removeAttribute('data-theme');
});

describe('ThemeProvider on load', () => {
  describe.each(SAVED)('with %s saved', (saved) => {
    /** Loads the page at that hour: the script's theme, then every theme after it. */
    function load(hour: number) {
      setClock(hour);
      save(saved);
      return { script: loadPage(), seen: mountAndRecord() };
    }

    it.each(HOURS)('ends on the theme of the inline script at %i h', (hour) => {
      const { script, seen } = load(hour);
      const byClock = hour >= 7 && hour < 19 ? 'day' : 'night';
      expect(script).toBe(saved === 'day' || saved === 'night' ? saved : byClock);
      expect(seen.at(-1)).toBe(script);
    });

    it.each(HOURS)('shows no other theme on the way at %i h', (hour) => {
      const { script, seen } = load(hour);
      expect(seen.filter((value) => value !== script)).toEqual([]);
    });
  });

  it('renders the same first markup at any hour and with any saved mode', () => {
    const markup = HOURS.flatMap((hour) =>
      SAVED.map((saved) => {
        setClock(hour);
        save(saved);
        return renderToString(app);
      }),
    );
    expect(new Set(markup).size).toBe(1);
  });
});

describe('ThemeProvider while the page is open', () => {
  const pass = (minutes: number) => act(() => vi.advanceTimersByTime(minutes * 60_000));

  it('follows dusk and dawn in auto mode', () => {
    setClock(18, 58);
    loadPage();
    render(app);
    expect(theme()).toBe('day');
    pass(3);
    expect(theme()).toBe('night');
    pass(12 * 60);
    expect(theme()).toBe('day');
  });

  it.each(['day', 'night'])('keeps a saved %s through dusk and dawn', (saved) => {
    setClock(18, 58);
    save(saved);
    loadPage();
    render(app);
    pass(3);
    expect(theme()).toBe(saved);
    pass(12 * 60);
    expect(theme()).toBe(saved);
  });

  it('saves each choice, applies it at once and keeps it after a reload', () => {
    setClock(23);
    loadPage();
    render(app);

    for (const [mode, expected] of [
      ['day', 'day'],
      ['night', 'night'],
      ['auto', 'night'],
    ]) {
      fireEvent.click(screen.getByRole('button'));
      expect(localStorage.getItem(STORAGE_KEY)).toBe(mode);
      expect(theme()).toBe(expected);

      cleanup();
      expect(loadPage()).toBe(expected);
      render(app);
      expect(theme()).toBe(expected);
      expect(screen.getByRole('button')).toHaveAccessibleName(
        new RegExp(`^Theme: ${mode}.*currently ${expected}`, 'i'),
      );
    }
  });

  it('reads the clock again when the choice goes back to auto', () => {
    setClock(12);
    save('night');
    loadPage();
    render(app);
    setClock(23); // The laptop slept through dusk: no timer has fired yet.
    fireEvent.click(screen.getByRole('button'));
    expect(theme()).toBe('night');
    setClock(12);
    pass(1);
    expect(theme()).toBe('day');
  });
});
