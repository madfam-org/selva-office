import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import config from '../../tailwind.config';

const SRC = join(__dirname, '..');
const css = readFileSync(join(SRC, 'app/globals.css'), 'utf8');
const components = readdirSync(join(SRC, 'components'), { recursive: true, encoding: 'utf8' })
  .filter((f) => f.endsWith('.tsx') && !f.includes('__tests__'))
  .map((f) => readFileSync(join(SRC, 'components', f), 'utf8'));

// The panels of /office line up because they all measure from the same edges.
describe('the edges of the office', () => {
  it('defines every edge that a panel reads', () => {
    const shell = css.match(/\.office-shell \{([^}]*)\}/)![1]!;
    const defined = new Set(shell.match(/--office-[a-z]+(?=:)/g));
    const read = new Set(components.flatMap((c) => c.match(/(?<=var\()--office-[a-z]+/g) ?? []));
    expect(read.size).toBeGreaterThan(3);
    expect([...read].filter((edge) => !defined.has(edge))).toEqual([]);
  });

  it('means the same low screen in Tailwind, in the stylesheet and in the page', () => {
    const { low } = config.theme!.screens as { low: { raw: string } };
    expect(css).toContain(`@media (min-width: 768px), ${low.raw} {`);
    expect(components.some((c) => c.includes(`matchMedia?.('${low.raw}')`))).toBe(true);
  });
});
