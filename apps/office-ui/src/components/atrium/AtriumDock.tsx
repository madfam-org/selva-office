'use client';

/**
 * AtriumDock — sidebar launcher for the Atrium.
 *
 * Renders a full-height strip of platform icons on the left edge of the
 * office shell. Clicking an icon opens (or focuses) the corresponding
 * EcosystemWindow. Tiles get shorter on short screens so that all of them fit.
 * Upright phones have no room for the strip, so there it waits behind a tab.
 *
 * The dock respects admin gating: non-admin operators only see
 * non-adminOnly entries, and the link to an admin console shows only
 * when the operator is an admin AND the entry has an adminUrl.
 *
 * Tile layout: each platform shows the first letter of its name in
 * a colored tile (color derived from tier). Hovering reveals the
 * full name + tagline as a tooltip-style label.
 */

import { useCallback, useState, type CSSProperties } from 'react';
import {
  ATRIUM_CATALOG,
  resolveLaunchUrl,
  visibleCatalog,
  type AtriumPlatform,
  type PlatformTier,
} from '@/lib/atrium/catalog';
import { useAtriumStore } from '@/stores/atrium-windows';
import { useIsMadfamAdmin } from '@/hooks/useIsMadfamAdmin';

const TIER_COLORS: Record<PlatformTier, { bg: string; ring: string }> = {
  'self-serve': {
    bg: 'bg-emerald-700',
    ring: 'ring-emerald-400',
  },
  platform: {
    bg: 'bg-violet-600',
    ring: 'ring-violet-400',
  },
  'ecosystem-service': {
    bg: 'bg-sky-700',
    ring: 'ring-sky-400',
  },
};

interface AtriumDockProps {
  /** Optional className extension for layout integration. */
  className?: string;
}

export function AtriumDock({ className = '' }: AtriumDockProps) {
  const isAdmin = useIsMadfamAdmin();
  const open = useAtriumStore((s) => s.open);
  const focus = useAtriumStore((s) => s.focus);
  const focusedSlug = useAtriumStore((s) => s.focusedSlug);
  const windows = useAtriumStore((s) => s.windows);

  // Upright phones only: everywhere else the strip is always there.
  const [openOnPhone, setOpenOnPhone] = useState(false);

  const visible = visibleCatalog(isAdmin);

  const handleLaunch = useCallback(
    (entry: AtriumPlatform) => {
      const url = resolveLaunchUrl(entry, 'app');
      if (!url) return;
      setOpenOnPhone(false);
      // If already open, focus to bring to front.
      if (windows[entry.slug]) {
        focus(entry.slug);
        return;
      }
      open({
        slug: entry.slug,
        url,
        title: entry.displayName,
        variant: 'app',
      });
    },
    [windows, open, focus],
  );

  return (
    <div className="flex h-full items-center">
      <nav
        id="atrium-dock"
        data-testid="atrium-dock"
        aria-label="Atrium platform launcher"
        style={{ '--tiles': Math.max(visible.length, 1) } as CSSProperties}
        className={`pointer-events-auto h-full w-14 flex-col items-center gap-1 border-r border-edge bg-slate-900/95 py-1.5 backdrop-blur-sm md:flex low:flex [@media(max-height:480px)]:overflow-y-auto ${
          openOnPhone ? 'flex' : 'hidden'
        } ${className}`}
      >
        <div className="px-1 pb-1 text-center font-mono text-[8px] uppercase tracking-widest text-slate-400">
          Atrium
        </div>
        {ATRIUM_CATALOG.length > 0 && visible.length === 0 && (
          <div className="px-2 py-1 text-[10px] text-slate-500" data-testid="atrium-dock-empty">
            No platforms available
          </div>
        )}
        {visible.map((entry) => {
          const launchableUrl = resolveLaunchUrl(entry, 'app');
          const disabled = !launchableUrl;
          const isOpen = !!windows[entry.slug];
          const isFocused = focusedSlug === entry.slug;
          const colors = TIER_COLORS[entry.tier];
          const showAdmin = isAdmin && !!entry.adminUrl && !disabled;

          return (
            <div key={entry.slug} className="group relative">
              <button
                type="button"
                onClick={() => !disabled && handleLaunch(entry)}
                disabled={disabled}
                data-testid={`atrium-dock-${entry.slug}`}
                data-tier={entry.tier}
                data-open={isOpen ? 'true' : 'false'}
                aria-label={
                  disabled
                    ? `${entry.displayName} (unavailable)`
                    : isOpen
                      ? `Focus ${entry.displayName}`
                      : `Open ${entry.displayName} in Atrium`
                }
                className={`flex h-[clamp(1.75rem,calc((100dvh-var(--office-nav,0px)-2.5rem)/var(--tiles)-0.25rem),2.5rem)] w-10 items-center justify-center rounded font-mono text-sm font-bold transition ${
                  disabled
                    ? 'cursor-not-allowed bg-slate-800 text-slate-600 opacity-50'
                    : `${colors.bg} text-solid-fg hover:scale-105 hover:brightness-110 active:scale-95`
                } ${
                  isFocused
                    ? `ring-2 ring-offset-1 ring-offset-slate-900 ${colors.ring}`
                    : ''
                } ${isOpen && !isFocused ? 'brightness-90' : ''} focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300`}
              >
                {entry.displayName.charAt(0).toUpperCase()}
              </button>
              {/* Hover label. It ignores the pointer unless it holds the admin
                  link: then it starts at the tile's edge, so the pointer can cross
                  to the link without the label closing. Focus on the tile opens it
                  too, but on the office page Tab belongs to the map explorer, so
                  by keyboard the way to these links is /atrium. */}
              <div
                className={`absolute left-full top-0 z-50 hidden whitespace-nowrap pl-8 text-[11px] md:pl-2 low:pl-2 group-hover:block group-has-[:focus-visible]:block ${
                  showAdmin ? 'pointer-events-auto' : 'pointer-events-none'
                }`}
              >
                <div className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-slate-100 shadow-lg">
                  <div role="tooltip">
                    <div className="font-medium">{entry.displayName}</div>
                    <div className="text-slate-400">{entry.tagline}</div>
                    {disabled && (
                      <div className="mt-0.5 italic text-slate-500">unavailable</div>
                    )}
                  </div>
                  {showAdmin && (
                    <a
                      href={entry.adminUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="my-1 block rounded bg-amber-500/20 px-2 py-1 font-medium text-amber-300 hover:bg-amber-500/30 focus:outline-none focus-visible:ring-2 focus-visible:ring-amber-300"
                      data-testid={`atrium-dock-${entry.slug}-admin`}
                      aria-label={`Open ${entry.displayName} admin console in a new tab`}
                    >
                      Admin ↗
                    </a>
                  )}
                </div>
              </div>
            </div>
          );
        })}
      </nav>
      <button
        type="button"
        onClick={() => setOpenOnPhone((v) => !v)}
        aria-expanded={openOnPhone}
        aria-controls="atrium-dock"
        aria-label={openOnPhone ? 'Hide Atrium platforms' : 'Show Atrium platforms'}
        className="pointer-events-auto relative z-50 flex h-20 w-6 items-center justify-center rounded-r-lg border border-l-0 border-edge bg-surface-raised font-mono text-[8px] uppercase tracking-widest text-ink-muted md:hidden low:hidden"
      >
        <span className="[writing-mode:vertical-rl]">{openOnPhone ? 'Close' : 'Atrium'}</span>
      </button>
    </div>
  );
}
