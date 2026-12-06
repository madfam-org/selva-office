// Guards the standing rule on the MADFAM ecosystem banner (2026-12-06): it never
// renders inside the app (the office, sign-in, guest join, onboarding, settings,
// admin, the office demo); only on the landing paths of
// src/lib/ecosystem-banner-surfaces.ts.
//
// Since owner ruling CS-3 (2026-12-06, RFC 0079) the list is empty: the banner
// renders on no route at all until a single-offer placement is ruled.
//
// The guard fails when:
//   - a route starts rendering the banner without this file's pinned list
//     being changed too (two edits, so it cannot happen by accident);
//   - a path that looks like an app surface is put on the list at all;
//   - the banner component is imported anywhere but the one gated mount, or the
//     mount stops asking the gate.
import { readFileSync, readdirSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

import { isEcosystemBannerSurface } from '@/lib/ecosystem-banner-surfaces';

const SRC = path.resolve(__dirname, '..');
const APP = path.join(SRC, 'app');

function walk(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name);
    return entry.isDirectory() ? walk(full) : [full];
  });
}

/** Every page route of the app, as a URL path. Route groups `(name)` are not part of the URL. */
function pageRoutes(): string[] {
  return walk(APP)
    .filter((file) => /[\\/]page\.(tsx|ts|jsx|js)$/.test(file))
    .map((file) => {
      const segments = path
        .relative(APP, path.dirname(file))
        .split(path.sep)
        .filter((segment) => segment && !/^\(.*\)$/.test(segment));
      return `/${segments.join('/')}`;
    })
    .sort();
}

// The only routes that may render the banner: none since CS-3. Changing this
// list is a product decision (an owner-ruled single-offer placement), not a
// refactor.
const PINNED_BANNER_ROUTES: readonly string[] = [];

// Segments that mark an app surface. None may ever render the banner.
const APP_SURFACE =
  /(^|\/)(auth|login|log-in|signin|sign-in|signup|sign-up|register|guest|forgot-password|reset-password|onboarding|welcome|dashboard|office|atrium|account|settings|admin|dragon-eggs|billing|checkout|portal|artifacts|demo)(\/|$)/i;

describe('ecosystem banner surfaces', () => {
  it('reads the route tree (a guard that read nothing must not pass)', () => {
    const routes = pageRoutes();
    expect(routes.length).toBeGreaterThanOrEqual(12);
    for (const expected of ['/', '/login', '/office', '/onboarding', '/pricing']) {
      expect(routes).toContain(expected);
    }
  });

  it('renders on the pinned landing routes and on no other route', () => {
    expect(pageRoutes().filter((route) => isEcosystemBannerSurface(route))).toEqual(
      PINNED_BANNER_ROUTES,
    );
  });

  it('never lists an app surface, pinned or not', () => {
    for (const route of PINNED_BANNER_ROUTES) {
      expect(route).not.toMatch(APP_SURFACE);
    }
    for (const route of pageRoutes().filter((r) => APP_SURFACE.test(r))) {
      expect(isEcosystemBannerSurface(route), route).toBe(false);
    }
  });

  it('renders nothing in the office, on sign-in, guest join, onboarding or settings', () => {
    for (const appPath of [
      '/office',
      '/office/',
      '/atrium',
      '/login',
      '/guest',
      '/onboarding',
      '/settings/outbound-identity',
      '/dragon-eggs',
      '/demo',
      '/catalog',
      '/bundles',
      '/status',
    ]) {
      expect(isEcosystemBannerSurface(appPath), appPath).toBe(false);
    }
  });

  it('renders nothing on an unknown or missing path (default-deny)', () => {
    for (const unknown of [
      '/',
      '/pricing',
      '/a-route-added-later',
      '/pricing/teams',
      '',
      null,
      undefined,
    ]) {
      expect(isEcosystemBannerSurface(unknown), String(unknown)).toBe(false);
    }
  });

  it('has one mount, and that mount asks the gate', () => {
    const importers = walk(SRC)
      .filter((file) => /\.(tsx|ts)$/.test(file))
      .filter((file) => !file.includes(`${path.sep}vendor${path.sep}`))
      .filter((file) => !file.includes(`${path.sep}__tests__${path.sep}`))
      .filter((file) => /from ['"]@\/vendor\/ecosystem-banner['"]/.test(readFileSync(file, 'utf8')))
      .map((file) => path.relative(SRC, file).split(path.sep).join('/'));
    expect(importers).toEqual(['components/EcosystemBannerClient.tsx']);

    const mount = readFileSync(path.join(SRC, 'components', 'EcosystemBannerClient.tsx'), 'utf8');
    expect(mount).toMatch(/if \(!isEcosystemBannerSurface\(pathname\)\) return null;/);
    expect(mount).not.toMatch(/forceVisible/);
  });
});
