import type { Config } from 'tailwindcss';
import colors from 'tailwindcss/colors';
import plugin from 'tailwindcss/plugin';

/**
 * Status hues (approve, deny, warn, live…), themed only where contrast needs it.
 *
 *   100–500 as text    night: Tailwind's own values. Day: their dark mirror.
 *   900–950 as a tint  night: Tailwind's own values. Day: their pale mirror.
 *   500–800 as a fill  the same in both themes, so the label is `text-solid-fg`,
 *                      never `text-white`, which turns into dark ink by day.
 *
 * On a surface that stays dark by day, put `data-theme="night"` on it.
 */
const STATUS_HUES = [
  'red',
  'orange',
  'amber',
  'green',
  'emerald',
  'teal',
  'cyan',
  'sky',
  'blue',
  'violet',
  'purple',
  'fuchsia',
  'pink',
  'rose',
] as const;
const DAY_TEXT = { 100: 950, 200: 900, 300: 900, 400: 800, 500: 800 } as const;
const DAY_TINT = { 900: 100, 950: 50 } as const;

type Shades = Record<number, string>;

const triplet = (hex: string) =>
  [1, 3, 5].map((i) => Number.parseInt(hex.slice(i, i + 2), 16)).join(' ');

/** `--red-400: 248 113 113` … for every themed step. */
export const statusVars = (theme: 'night' | 'day') =>
  Object.fromEntries(
    STATUS_HUES.flatMap((hue) =>
      Object.entries({ ...DAY_TEXT, ...DAY_TINT }).map(([step, mirror]) => [
        `--${hue}-${step}`,
        triplet((colors[hue] as Shades)[theme === 'night' ? Number(step) : mirror]!),
      ]),
    ),
  );

/** The Tailwind classes that read those variables, for one group of steps. */
const statusColors = (steps: object) =>
  Object.fromEntries(
    STATUS_HUES.map((hue) => [
      hue,
      Object.fromEntries(
        Object.keys(steps).map((step) => [step, `rgb(var(--${hue}-${step}) / <alpha-value>)`]),
      ),
    ]),
  );

const config: Config = {
  content: [
    './src/**/*.{js,ts,jsx,tsx,mdx}',
    '../../packages/ui/src/**/*.{js,ts,jsx,tsx}',
  ],
  theme: {
    screens: {
      xs: '360px',
      sm: '640px',
      md: '768px',
      lg: '1024px',
      xl: '1280px',
      '2xl': '1536px',
      landscape: { raw: '(orientation: landscape) and (max-height: 500px)' },
      // A phone on its side. Not `landscape:`, which Tailwind also gives to every
      // screen that is wider than tall.
      low: { raw: '(orientation: landscape) and (max-height: 500px)' },
    },
    extend: {
      fontFamily: {
        pixelFont: ['"Press Start 2P"', 'monospace'],
      },
      fontSize: {
        'retro-xs': ['7px', { lineHeight: '12px' }],
        'retro-sm': ['8px', { lineHeight: '14px' }],
        'retro-base': ['10px', { lineHeight: '16px' }],
        'retro-lg': ['12px', { lineHeight: '18px' }],
      },
      colors: {
        // ── Tropical solarpunk day/night ──────────────────────────────
        // The primitive palettes are re-pointed at theme variables
        // (globals.css) so every existing slate-* / indigo-* /
        // text-white class follows the active data-theme. Night keeps
        // the historical dark reading; day inverts the tone ramp.
        slate: {
          50: 'rgb(var(--tone-50) / <alpha-value>)',
          100: 'rgb(var(--tone-100) / <alpha-value>)',
          200: 'rgb(var(--tone-200) / <alpha-value>)',
          300: 'rgb(var(--tone-300) / <alpha-value>)',
          400: 'rgb(var(--tone-400) / <alpha-value>)',
          500: 'rgb(var(--tone-500) / <alpha-value>)',
          600: 'rgb(var(--tone-600) / <alpha-value>)',
          700: 'rgb(var(--tone-700) / <alpha-value>)',
          800: 'rgb(var(--tone-800) / <alpha-value>)',
          900: 'rgb(var(--tone-900) / <alpha-value>)',
          950: 'rgb(var(--tone-950) / <alpha-value>)',
        },
        white: 'rgb(var(--base-white) / <alpha-value>)',
        indigo: {
          100: 'rgb(var(--accent-100) / <alpha-value>)',
          200: 'rgb(var(--accent-200) / <alpha-value>)',
          300: 'rgb(var(--accent-300) / <alpha-value>)',
          400: 'rgb(var(--accent-400) / <alpha-value>)',
          500: 'rgb(var(--accent-500) / <alpha-value>)',
          600: 'rgb(var(--accent-600) / <alpha-value>)',
          700: 'rgb(var(--accent-700) / <alpha-value>)',
          800: 'rgb(var(--accent-800) / <alpha-value>)',
          900: 'rgb(var(--accent-900) / <alpha-value>)',
          950: 'rgb(var(--accent-950) / <alpha-value>)',
        },
        // Semantic aliases for NEW components (preferred over raw tones).
        surface: {
          DEFAULT: 'rgb(var(--surface) / <alpha-value>)',
          raised: 'rgb(var(--surface-raised) / <alpha-value>)',
          overlay: 'rgb(var(--surface-overlay) / <alpha-value>)',
        },
        ink: {
          DEFAULT: 'rgb(var(--ink) / <alpha-value>)',
          muted: 'rgb(var(--ink-muted) / <alpha-value>)',
          faint: 'rgb(var(--ink-faint) / <alpha-value>)',
        },
        // Text on a solid status fill (`bg-emerald-700`, `bg-red-800`…).
        'solid-fg': 'rgb(var(--solid-fg) / <alpha-value>)',
        edge: 'rgb(var(--edge) / <alpha-value>)',
        accent: {
          DEFAULT: 'rgb(var(--accent) / <alpha-value>)',
          hover: 'rgb(var(--accent-hover) / <alpha-value>)',
          fg: 'rgb(var(--accent-fg) / <alpha-value>)',
        },
        solar: 'rgb(var(--solar) / <alpha-value>)',
        semantic: {
          success: '#10b981',
          'success-light': '#34d399',
          'success-dark': '#047857',
          error: '#ef4444',
          'error-light': '#f87171',
          'error-dark': '#991b1b',
          warning: '#f59e0b',
          info: '#22d3ee',
        },
        solarpunk: {
          wood: '#8b7355',
          'wood-dark': '#6b5a42',
          'wood-light': '#a89878',
          bamboo: '#c8b896',
          'bamboo-light': '#e8dcc4',
          moss: '#4a9e6e',
          'moss-dark': '#2d7a4a',
          leaf: '#68b684',
          'leaf-light': '#a8d8b9',
          solar: '#f6d55c',
          'solar-dark': '#d4a43a',
          sky: '#87ceeb',
          earth: '#5d4037',
          glass: '#a8dadc',
          bloom: '#ff6f61',
          glow: '#a8d8b9',
          sand: '#9a8a6a',
        },
        // Pixelact-compatible CSS variable references (scoped under .pixelact)
        pixelact: {
          bg: 'var(--pixelact-bg, #1e293b)',
          fg: 'var(--pixelact-fg, #f8fafc)',
          border: 'var(--pixelact-border, #475569)',
          primary: 'var(--pixelact-primary, #6366f1)',
          'primary-fg': 'var(--pixelact-primary-fg, #ffffff)',
          muted: 'var(--pixelact-muted, #334155)',
          'muted-fg': 'var(--pixelact-muted-fg, #94a3b8)',
          accent: 'var(--pixelact-accent, #818cf8)',
        },
      },
      // Text and tints need their own values where the palette above is made for
      // borders, dots and fills: the same step cannot do both jobs in two themes.
      textColor: {
        ...statusColors(DAY_TEXT),
        slate: {
          400: 'rgb(var(--ink-muted) / <alpha-value>)',
          500: 'rgb(var(--ink-faint) / <alpha-value>)',
          600: 'rgb(var(--ink-faint) / <alpha-value>)',
        },
        indigo: {
          200: 'rgb(var(--accent-text-200) / <alpha-value>)',
          300: 'rgb(var(--accent-text-300) / <alpha-value>)',
          400: 'rgb(var(--accent-text-400) / <alpha-value>)',
        },
        semantic: {
          'success-light': 'rgb(var(--emerald-400) / <alpha-value>)',
          'error-light': 'rgb(var(--red-400) / <alpha-value>)',
        },
        solarpunk: {
          solar: 'rgb(var(--solar-text) / <alpha-value>)',
          glass: 'rgb(var(--glass-text) / <alpha-value>)',
        },
      },
      placeholderColor: {
        slate: {
          500: 'rgb(var(--ink-faint) / <alpha-value>)',
          600: 'rgb(var(--ink-faint) / <alpha-value>)',
        },
      },
      backgroundColor: statusColors(DAY_TINT),
      gradientColorStops: {
        ...statusColors(DAY_TINT),
        // The landing headline: large type, so 3:1 is enough and it can stay vivid.
        title: {
          leaf: 'rgb(var(--title-leaf) / <alpha-value>)',
          sun: 'rgb(var(--title-sun) / <alpha-value>)',
        },
      },
      // Z-index design system:
      //  - backdrop-below-hud (19): panel backdrops that sit *below* the HUD
      //    chrome (DashboardPanel, OpsFeed sliding panels). Click-to-close
      //    layer; must not occlude the HUD toggle buttons.
      //  - hud (20): top-level HUD chrome and persistent in-canvas overlays.
      //  - video (30): proximity-video bubbles (above HUD, below dialogs).
      //  - backdrop (40): full-screen dim backdrop for non-modal overlays
      //    (CoWebsitePanel sliding iframe, SkillMarketplace).
      //  - modal-backdrop (49): dim backdrop that pairs with `modal`.
      //  - modal (50): centered modal dialogs (MetricsDashboard, ApprovalModal,
      //    AvatarEditor) and right-side drawers behaving as dialogs
      //    (ApprovalPanel, CalendarPanel, AdminPanel, TaskDispatchPanel).
      //  - toast (60): transient notifications. Must remain above all modals
      //    so action feedback is never hidden behind dialogs.
      //  - banner (70): demo/system banner. Sits above toast intentionally;
      //    Toast offsets itself when this banner is active so they coexist.
      zIndex: {
        'backdrop-below-hud': '19',
        hud: '20',
        video: '30',
        backdrop: '40',
        'modal-backdrop': '49',
        modal: '50',
        toast: '60',
        banner: '70',
      },
      boxShadow: {
        pixel:
          '0 0 0 2px #000, 0 0 0 4px #475569, inset 0 0 0 1px rgba(255,255,255,0.08)',
        'pixel-accent':
          '0 0 0 2px #000, 0 0 0 4px #6366f1, inset 0 0 0 1px rgba(255,255,255,0.1)',
        // Pixelact 3D press effects
        'pixelact-raised':
          '2px 2px 0px 0px #000, inset -1px -1px 0px 0px rgba(0,0,0,0.3), inset 1px 1px 0px 0px rgba(255,255,255,0.15)',
        'pixelact-pressed':
          'inset 2px 2px 0px 0px rgba(0,0,0,0.3), inset -1px -1px 0px 0px rgba(255,255,255,0.1)',
      },
    },
  },
  plugins: [
    plugin(({ addBase }) =>
      addBase({
        ":root, [data-theme='night']": statusVars('night'),
        ":root[data-theme='day']": statusVars('day'),
      }),
    ),
  ],
};

export default config;
