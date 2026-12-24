'use client';

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from 'react';

import { DAY_START_HOUR, NIGHT_START_HOUR, STORAGE_KEY } from '@/lib/theme-init';

/**
 * Tropical solarpunk day/night theming.
 *
 * Modes:
 *  - 'auto'  — follows the local clock (day 07:00–18:59, night otherwise),
 *              re-evaluated every minute so dawn/dusk flips live.
 *  - 'day' / 'night' — explicit operator override, persisted.
 *
 * The resolved theme lands on <html data-theme="…">, which drives the
 * CSS-variable palettes in globals.css. A matching inline script in the
 * root layout sets the attribute pre-hydration to avoid a theme flash.
 */

export type ThemeMode = 'auto' | 'day' | 'night';
export type ResolvedTheme = 'day' | 'night';

export function resolveByClock(date: Date = new Date()): ResolvedTheme {
  const h = date.getHours();
  return h >= DAY_START_HOUR && h < NIGHT_START_HOUR ? 'day' : 'night';
}

function readStoredMode(): ThemeMode {
  try {
    // Guard the METHOD, not just the global — some runtimes expose a
    // localStorage object without getItem.
    if (
      typeof localStorage === 'undefined' ||
      typeof localStorage.getItem !== 'function'
    ) {
      return 'auto';
    }
    const raw = localStorage.getItem(STORAGE_KEY);
    return raw === 'day' || raw === 'night' || raw === 'auto' ? raw : 'auto';
  } catch {
    return 'auto';
  }
}

interface ThemeContextValue {
  mode: ThemeMode;
  resolved: ResolvedTheme;
  setMode: (mode: ThemeMode) => void;
}

const ThemeContext = createContext<ThemeContextValue>({
  mode: 'auto',
  resolved: 'night',
  setMode: () => undefined,
});

export function useTheme(): ThemeContextValue {
  return useContext(ThemeContext);
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [mode, setModeState] = useState<ThemeMode>('auto');
  // What the clock says. Null until the browser has been asked, so the server
  // and the first client render agree.
  const [clock, setClock] = useState<ResolvedTheme | null>(null);

  // A saved choice always wins over the clock.
  const resolved = mode === 'auto' ? (clock ?? 'night') : mode;

  useEffect(() => {
    const tick = () => setClock(resolveByClock());
    setModeState(readStoredMode());
    tick();
    const id = setInterval(tick, 60_000);
    return () => clearInterval(id);
  }, []);

  // Until the saved mode and the clock are read, the theme the inline script
  // stamped is the right one: leave it alone.
  useEffect(() => {
    if (clock === null) return;
    document.documentElement.setAttribute('data-theme', resolved);
  }, [clock, resolved]);

  const setMode = useCallback((next: ThemeMode) => {
    setModeState(next);
    setClock(resolveByClock());
    try {
      if (
        typeof localStorage !== 'undefined' &&
        typeof localStorage.setItem === 'function'
      ) {
        localStorage.setItem(STORAGE_KEY, next);
      }
    } catch {
      /* storage unavailable — override lives for the session only */
    }
  }, []);

  return (
    <ThemeContext.Provider value={{ mode, resolved, setMode }}>
      {children}
    </ThemeContext.Provider>
  );
}
