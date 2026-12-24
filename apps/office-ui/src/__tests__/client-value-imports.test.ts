// A server component that imports a plain value (a string, a number, a helper)
// from a `'use client'` module gets a reference to a JavaScript chunk instead of
// the value. Rendered into the page, it makes hydration wait for that chunk, and
// fail with React error 418 when the chunk is late. Only components may cross.
//
// Checks the direct imports of every server file under src/app.
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const SRC = path.resolve(__dirname, '..');

function sourceFiles(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) return entry.name === '__tests__' ? [] : sourceFiles(full);
    return /\.tsx?$/.test(entry.name) ? [full] : [];
  });
}

const isClientModule = (source: string) =>
  /^\s*(?:(?:\/\*[\s\S]*?\*\/|\/\/[^\n]*\n)\s*)*['"]use client['"]/.test(source);

/** The project file an import points at, or undefined for a package. */
function resolveImport(from: string, specifier: string): string | undefined {
  if (!/^(@\/|\.)/.test(specifier)) return undefined;
  const base = specifier.startsWith('@/')
    ? path.join(SRC, specifier.slice(2))
    : path.resolve(path.dirname(from), specifier);
  return [`${base}.tsx`, `${base}.ts`, `${base}/index.tsx`, `${base}/index.ts`].find((file) => existsSync(file));
}

/** The names a file imports from client modules, without types. */
function clientImports(file: string): string[] {
  const source = readFileSync(file, 'utf8');
  return [...source.matchAll(/import\s+(?!type\s)([^;'"]+?)\s+from\s+['"]([^'"]+)['"]/g)].flatMap((match) => {
    const target = resolveImport(file, match[2]);
    if (!target || !isClientModule(readFileSync(target, 'utf8'))) return [];
    return match[1]
      .replace(/[{}]/g, ',')
      .split(',')
      .map((name) => name.trim().split(/\s+as\s+/)[0])
      .filter((name) => name && !name.startsWith('type '));
  });
}

const isComponentName = (name: string) => /^[A-Z][A-Za-z0-9]*$/.test(name) && /[a-z]/.test(name);

const serverFiles = sourceFiles(path.join(SRC, 'app')).filter(
  (file) => !isClientModule(readFileSync(file, 'utf8')),
);

describe('imports from client modules in server files', () => {
  it('sees the root layout and its client providers', () => {
    expect(clientImports(path.join(SRC, 'app/layout.tsx'))).toContain('ThemeProvider');
  });

  it('are components only', () => {
    const values = serverFiles.flatMap((file) =>
      clientImports(file)
        .filter((name) => !isComponentName(name))
        .map((name) => `${path.relative(SRC, file)} imports ${name}`),
    );
    expect(values).toEqual([]);
  });
});
