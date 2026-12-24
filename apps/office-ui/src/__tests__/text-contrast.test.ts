// Guards the contrast of small text (WCAG 1.4.3, 4.5:1) in both themes.
//
// `slate-*`, `indigo-*`, `white` and the status hues are re-pointed at theme
// variables, so one class is two colours: `text-white` is the page ink, light at
// night and dark by day. The rules, set out in tailwind.config.ts:
//
//   a solid accent fill   `text-accent-fg`, and `hover:bg-accent-hover`
//   a solid status fill   `text-solid-fg`, on a 700 or 800 step
//   a status tint         a 900 or 950 step, with a 200, 300 or 400 text step
//   grey text             `text-slate-500` is the faintest that reads
//
// The ratios come from globals.css and tailwind.config.ts, so a change to a
// theme value is measured too.
import { readFileSync, readdirSync } from 'node:fs';
import path from 'node:path';
import resolveConfig from 'tailwindcss/resolveConfig';
import { describe, expect, it } from 'vitest';
import tailwindConfig, { statusVars } from '../../tailwind.config';

const SRC = path.resolve(__dirname, '..');
const UI = path.resolve(SRC, '../../../packages/ui/src');
const MIN_RATIO = 4.5;
const THEMES = ['night', 'day'] as const;

/** What a page or panel is painted with, and so what lies under a tint. */
const SURFACES = ['slate-950', 'slate-900', 'slate-800'];

type Theme = (typeof THEMES)[number];
type Rgb = [number, number, number];

// ── Colours ────────────────────────────────────────────────────────────────

const css = readFileSync(path.join(SRC, 'app/globals.css'), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');

/** The custom properties of one theme, as written. */
function themeVars(theme: Theme): Map<string, string> {
  const block = css.match(new RegExp(`\\[data-theme='${theme}'\\]\\s*\\{([^}]*)\\}`))?.[1] ?? '';
  return new Map([
    ...[...block.matchAll(/--([\w-]+):\s*([^;]+);/g)].map((m): [string, string] => [m[1], m[2].trim()]),
    ...Object.entries(statusVars(theme)).map(([name, value]): [string, string] => [name.slice(2), value]),
  ]);
}

const vars = { night: themeVars('night'), day: themeVars('day') };

/** `{ red: { 900: x }, accent: { DEFAULT: y } }` as `red-900` → x, `accent` → y. */
function flatten(palette: object, prefix = ''): [string, string][] {
  return Object.entries(palette).flatMap(([key, value]) => {
    const name = key === 'DEFAULT' ? prefix : [prefix, key].filter(Boolean).join('-');
    return typeof value === 'string' ? [[name, value] as [string, string]] : flatten(value, name);
  });
}

const resolved = resolveConfig(tailwindConfig).theme;
const palettes = {
  text: new Map(flatten(resolved.textColor)),
  bg: new Map(flatten(resolved.backgroundColor)),
  placeholder: new Map(flatten(resolved.placeholderColor)),
};

function toRgb(value: string, theme: Theme): Rgb {
  const variable = value.match(/var\(--([\w-]+)/)?.[1];
  if (variable) {
    const target = vars[theme].get(variable);
    if (!target) throw new Error(`--${variable} is not defined for the ${theme} theme`);
    return toRgb(target, theme);
  }
  if (value.startsWith('#')) {
    const hex = value.length === 4 ? value.replace(/[^#]/g, '$&$&') : value;
    return [1, 3, 5].map((i) => Number.parseInt(hex.slice(i, i + 2), 16)) as Rgb;
  }
  return value.match(/\d+/g)!.slice(0, 3).map(Number) as Rgb;
}

const over = (top: Rgb, alpha: number, below: Rgb) =>
  top.map((channel, i) => channel * alpha + below[i] * (1 - alpha)) as Rgb;

function luminance(color: Rgb): number {
  const [r, g, b] = color.map((channel) => {
    const c = channel / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

interface Color {
  name: string;
  value: string;
  alpha: number;
}

/** `text-red-300/80` or `text-[#fff]` → the colour it stands for, or null for `text-xs`. */
function parse(kind: keyof typeof palettes, className: string): Color | null {
  const [, name, alpha] = className.match(new RegExp(`^${kind}-(\\[.+\\]|[\\w-]+)(?:/(\\d+))?$`)) ?? [];
  const value = name?.startsWith('[') ? name.slice(1, -1) : name && palettes[kind].get(name);
  if (!value || !/^(rgb|#)/.test(value)) return null;
  return { name: className, value, alpha: alpha ? Number(alpha) / 100 : 1 };
}

const surface = (name: string) => palettes.bg.get(name)!;

/** The lowest contrast of a text colour on a fill, over every surface that shows through it. */
function contrast(text: Color, fill: Color | null, theme: Theme): number {
  const below = fill?.alpha === 1 ? [fill.value] : SURFACES.map(surface);
  return Math.min(
    ...below.map((value) => {
      const page = toRgb(value, theme);
      const ground = fill ? over(toRgb(fill.value, theme), fill.alpha, page) : page;
      const ink = over(toRgb(text.value, theme), text.alpha, ground);
      const [hi, lo] = [luminance(ink), luminance(ground)].sort((a, b) => b - a);
      return (hi + 0.05) / (lo + 0.05);
    }),
  );
}

interface Pair {
  where: string;
  themes: readonly Theme[];
  text: Color;
  fill?: Color;
}

/** Measures one pair in its themes; returns what falls short. */
const shortfalls = ({ where, themes, text, fill }: Pair) =>
  themes.flatMap((theme) => {
    const ratio = contrast(text, fill ?? null, theme);
    if (ratio >= MIN_RATIO) return [];
    return [`${where} (${theme}): ${text.name} on ${fill?.name ?? 'the page'} is ${ratio.toFixed(2)}:1`];
  });

// ── The class strings of the components ────────────────────────────────────

function componentFiles(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) return entry.name === '__tests__' ? [] : componentFiles(full);
    return entry.name.endsWith('.tsx') ? [full] : [];
  });
}

/** Files whose root is pinned with `data-theme="night"`, so the day values never apply. */
const PINNED = [
  'app/login/page.tsx',
  'app/jumanji/coming-soon/page.tsx',
  'components/easter-eggs/JumanjiPortalModal.tsx',
].map((file) => path.join(SRC, file));

/** Every quoted string, with the classes in it. */
const strings = [...componentFiles(SRC), ...componentFiles(UI)].flatMap((file) =>
  readFileSync(file, 'utf8')
    .split('\n')
    .flatMap((line, i) =>
      [...line.matchAll(/'[^']*'|"[^"]*"/g), ...line.matchAll(/`[^`]*`/g)].map((m) => ({
        where: `${path.relative(path.resolve(SRC, '../../..'), file)}:${i + 1}`,
        themes: PINNED.includes(file) ? (['night'] as const) : THEMES,
        classes: m[0].slice(1, -1).split(/\s+/),
      })),
    ),
);

const find = (kind: 'text' | 'bg', classes: string[], prefix = '') =>
  classes
    .filter((c) => c.startsWith(prefix))
    .map((c) => parse(kind, c.slice(prefix.length)))
    .find((color) => color !== null) ?? null;

/** Every class string that sets both a text colour and a fill, at rest or on hover. */
const labels = strings.flatMap(({ where, themes, classes }) => {
  const rest = { text: find('text', classes), fill: find('bg', classes) };
  const hover = {
    text: find('text', classes, 'hover:') ?? rest.text,
    fill: find('bg', classes, 'hover:') ?? rest.fill,
  };
  const hovers = hover.text !== rest.text || hover.fill !== rest.fill;
  return [
    { where, themes, classes, ...rest },
    ...(hovers ? [{ where: `${where} hover`, themes, classes, ...hover }] : []),
  ].flatMap(({ text, fill, ...rest }) => (text && fill ? [{ ...rest, text, fill }] : []));
});

const ACCENT_FILL = /^bg-(indigo-[1-7]00|accent(-hover)?)$/;
const STATUS_FILL =
  /^bg-(red|orange|amber|green|emerald|teal|cyan|sky|blue|violet|purple|fuchsia|pink|rose)-[5-8]00$/;

describe('text contrast in both themes', () => {
  it('finds the labels to measure', () => {
    expect(labels.filter(({ fill }) => ACCENT_FILL.test(fill.name)).length).toBeGreaterThan(30);
    expect(labels.filter(({ fill }) => STATUS_FILL.test(fill.name)).length).toBeGreaterThan(30);
    expect(labels.filter(({ fill }) => /-9[05]0/.test(fill.name)).length).toBeGreaterThan(30);
  });

  it('reads on its own fill, at rest and on hover', () => {
    expect(labels.flatMap(shortfalls)).toEqual([]);
  });

  it('reads on every page surface when it has no fill of its own', () => {
    // Label and one-off colours belong to a fill that may come from another string.
    const labelOnly = /^text-(black|solid-fg|accent-fg|\[.+\])$/;
    const bare = strings
      .filter(({ classes }) => !classes.some((c) => /^bg-/.test(c)))
      .flatMap(({ where, themes, classes }) =>
        classes.flatMap((c) => {
          const text = parse('text', c.replace(/^hover:/, ''));
          return text && !labelOnly.test(text.name) ? [{ where, themes, text }] : [];
        }),
      );
    expect(bare.length).toBeGreaterThan(500);
    expect(bare.flatMap(shortfalls)).toEqual([]);
  });

  it('keeps placeholders readable', () => {
    const used = strings.flatMap(({ where, themes, classes }) =>
      classes.flatMap((c) => {
        const text = parse('placeholder', c) ?? parse('text', c.replace(/^placeholder:/, ''));
        return text && c.startsWith('placeholder') ? [{ where, themes, text }] : [];
      }),
    );
    expect(used.length).toBeGreaterThan(5);
    expect(used.flatMap(shortfalls)).toEqual([]);
    // Fields that set no placeholder colour get this one, not Tailwind's grey.
    expect(css).toMatch(/textarea::placeholder\s*\{\s*color: rgb\(var\(--ink-faint\)\)/);
  });

  it('still pins the files it reads at night only', () => {
    for (const file of PINNED) expect(readFileSync(file, 'utf8')).toContain('data-theme="night"');
  });

  it('never labels a solid status fill with the page ink, which turns dark by day', () => {
    const inked = labels.filter(
      ({ text, fill }) => STATUS_FILL.test(fill.name) && /^text-(white|ink|slate-)/.test(text.name),
    );
    expect(inked.map(({ where }) => where)).toEqual([]);
  });

  it('never fades text or a solid fill, which lets the page through', () => {
    const faded = [
      ...labels.filter(({ fill }) => /^bg-(indigo-[1-7]00|accent(-hover)?)\/[7-9]\d$/.test(fill.name)),
      ...labels.filter(
        ({ classes, fill }) => fill.alpha === 1 && classes.some((c) => /^hover:opacity-/.test(c)),
      ),
      ...strings.filter(
        ({ classes }) => classes.includes('animate-pulse') && find('text', classes) !== null,
      ),
    ];
    expect(faded.map(({ where }) => where)).toEqual([]);
  });
});
