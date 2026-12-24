// Guards the text on solid accent fills (WCAG 1.4.3, 4.5:1) in both themes.
//
// `indigo-*` and `white` are re-pointed at theme variables (tailwind.config.ts),
// so `bg-indigo-600 text-white` is the page ink on the green accent: 2.4:1 at
// night, 3.1:1 by day. `text-accent-fg` is the colour made for that fill, and
// `hover:bg-accent-hover` the hover that keeps it readable.
//
// The ratios are computed from globals.css, so a change to a theme value is
// measured too.
import { readFileSync, readdirSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const SRC = path.resolve(__dirname, '..');
const MIN_RATIO = 4.5;

const css = readFileSync(path.join(SRC, 'app/globals.css'), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');

/** The custom properties of one theme block, as written. */
function themeVars(theme: string): Map<string, string> {
  const block = css.match(new RegExp(`\\[data-theme='${theme}'\\]\\s*\\{([^}]*)\\}`))?.[1] ?? '';
  return new Map([...block.matchAll(/--([\w-]+):\s*([^;]+);/g)].map((m) => [m[1], m[2].trim()]));
}

function luminance(vars: Map<string, string>, name: string): number {
  const value = vars.get(name);
  if (!value) throw new Error(`--${name} is not defined in globals.css`);
  const alias = value.match(/^var\(--([\w-]+)\)$/)?.[1];
  if (alias) return luminance(vars, alias);
  const [r, g, b] = value.split(/\s+/).map((channel) => {
    const c = Number(channel) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(vars: Map<string, string>, a: string, b: string): number {
  const [hi, lo] = [luminance(vars, a), luminance(vars, b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

const themes = { night: themeVars('night'), day: themeVars('day') };

/** The theme variable behind a Tailwind colour name. */
function variable(color: string): string {
  if (color === 'white') return 'base-white';
  return color.replace(/^indigo-/, 'accent-').replace(/^slate-/, 'tone-');
}

function componentFiles(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) return entry.name === '__tests__' ? [] : componentFiles(full);
    return entry.name.endsWith('.tsx') ? [full] : [];
  });
}

const FILL = /^bg-((?:indigo-[1-7]00|accent(?:-hover)?))(?:\/(\d+))?$/;
const TEXT = /^text-(white|accent-fg|ink(?:-muted)?|(?:indigo-[1-7]|slate-[1-9])00|slate-50|slate-950)$/;

interface AccentLabel {
  where: string;
  classes: string[];
}

/** Every class string that puts coloured text on an accent fill, at rest or on hover. */
const labels: AccentLabel[] = componentFiles(SRC).flatMap((file) =>
  readFileSync(file, 'utf8')
    .split('\n')
    .flatMap((line, i) =>
      [...line.matchAll(/'[^']*'|"[^"]*"|`[^`]*`/g)]
        .map((m) => ({
          where: `${path.relative(SRC, file)}:${i + 1}`,
          classes: m[0].slice(1, -1).split(/\s+/),
        }))
        .filter(
          ({ classes }) =>
            classes.some((c) => FILL.test(c.replace(/^hover:/, ''))) &&
            classes.some((c) => TEXT.test(c.replace(/^hover:/, ''))),
        ),
    ),
);

const find = (classes: string[], pattern: RegExp, prefix = '') =>
  classes
    .filter((c) => c.startsWith(prefix))
    .map((c) => c.slice(prefix.length).match(pattern))
    .find(Boolean);

describe('text on solid accent fills', () => {
  it('finds the accent buttons', () => {
    expect(labels.length).toBeGreaterThan(30);
  });

  it.each(['night', 'day'] as const)('reads at 4.5:1 or more at rest and on hover (%s)', (theme) => {
    const failures = labels.flatMap(({ where, classes }) => {
      const rest = { fill: find(classes, FILL), text: find(classes, TEXT) };
      const hover = {
        fill: find(classes, FILL, 'hover:') ?? rest.fill,
        text: find(classes, TEXT, 'hover:') ?? rest.text,
      };
      return Object.entries({ rest, hover }).flatMap(([state, { fill, text }]) => {
        if (!fill || !text || fill[2]) return []; // a near-solid tint fails the next test
        const ratio = contrast(themes[theme], variable(text[1]), variable(fill[1]));
        return ratio >= MIN_RATIO ? [] : [`${where} ${state}: ${text[0]} on ${fill[0]} is ${ratio.toFixed(2)}:1`];
      });
    });
    expect(failures).toEqual([]);
  });

  it('never fades a solid fill, which lets the page through and lowers the contrast', () => {
    const faded = labels.filter(({ classes }) => {
      const fills = classes.map((c) => c.replace(/^hover:/, '').match(FILL)).filter((m) => m !== null);
      const solid = fills.some((m) => !m[2]);
      return fills.some((m) => Number(m[2]) >= 70) || (solid && classes.some((c) => /^hover:opacity-/.test(c)));
    });
    expect(faded.map(({ where }) => where)).toEqual([]);
  });
});
