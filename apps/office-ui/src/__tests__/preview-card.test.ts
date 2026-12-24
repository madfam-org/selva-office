// Guards the link-preview picture of selva.town: the tags on the public pages,
// the exact file behind them, and that nobody has to sign in to fetch it.
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import type { Metadata } from 'next';
import { unstable_doesMiddlewareMatch } from 'next/experimental/testing/server';
import { NextRequest } from 'next/server';
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest';
import { config as middlewareConfig, middleware } from '../middleware';
import { PREVIEW_CARD_PATH, buildPreviewCard } from '@/lib/seo/preview-card';

// Only the metadata of the layout is read here, never its markup.
vi.mock('next/font/google', () => ({
  Inter: () => ({ variable: '' }),
  Press_Start_2P: () => ({ variable: '' }),
}));
vi.mock('@janua/nextjs-sdk', () => ({ JanuaProvider: () => null }));

// The approved picture. A new picture gets a new file name and a new hash here.
const CARD_SHA256 = '327c0d83a62cba09f77fe8d2918b32c1158d7792b8931a7b4649c8bba76fa73e';
const CARD_ALT =
  'Selva: autonomous agent platform. A desk in a clearing with an agent at work beside it.';
const CARD_URL = 'https://selva.town/assets/selva-card-v1.png';

describe('preview card tags', () => {
  let layout: Metadata;
  let pages: Record<string, Metadata>;

  beforeAll(async () => {
    vi.stubEnv('NEXT_PUBLIC_APP_URL', 'https://app.selva.town');
    vi.stubEnv('NEXT_PUBLIC_MARKETING_URL', 'https://selva.town');
    vi.resetModules();
    layout = (await import('../app/layout')).metadata;
    pages = {
      '/': (await import('../app/page')).metadata,
      '/pricing': (await import('../app/pricing/page')).metadata,
      // Client-rendered pages such as /demo export no metadata of their own.
      '/demo': {},
    };
  });

  afterAll(() => {
    vi.unstubAllEnvs();
  });

  for (const route of ['/', '/pricing', '/demo']) {
    it(`declares the picture on ${route}`, () => {
      // Next.js merges metadata per top-level key: a page's own `openGraph`
      // replaces the layout's, images included.
      const merged: Metadata = { ...layout, ...pages[route] };
      expect(merged.openGraph?.images).toEqual([
        { url: CARD_URL, width: 1200, height: 630, type: 'image/png', alt: CARD_ALT },
      ]);
      expect(merged.twitter).toEqual({
        card: 'summary_large_image',
        images: [{ url: CARD_URL, alt: CARD_ALT }],
      });
    });
  }

  it('follows the deployment host, so staging never points at production', () => {
    const [image] = buildPreviewCard({
      appUrl: 'https://staging.selva.town',
      marketingUrl: 'https://staging.selva.town',
    }).openGraphImages;
    expect(image.url).toBe('https://staging.selva.town/assets/selva-card-v1.png');
  });
});

describe('preview card file', () => {
  const file = readFileSync(path.resolve(__dirname, '../../public', `.${PREVIEW_CARD_PATH}`));

  it('is the approved picture, byte for byte', () => {
    expect(createHash('sha256').update(file).digest('hex')).toBe(CARD_SHA256);
  });

  it('is a PNG of the declared size', () => {
    expect(file.subarray(1, 4).toString('latin1')).toBe('PNG');
    expect([file.readUInt32BE(16), file.readUInt32BE(20)]).toEqual([1200, 630]);
  });
});

describe('preview card access', () => {
  /** True when a request without a session gets past the middleware. */
  async function reachableSignedOut(pathname: string): Promise<boolean> {
    const url = `https://selva.town${pathname}`;
    if (!unstable_doesMiddlewareMatch({ config: middlewareConfig, url })) return true;
    const res = await middleware(new NextRequest(url, { headers: { host: 'selva.town' } }));
    return res.headers.get('x-middleware-next') === '1';
  }

  it('is served without a session', async () => {
    expect(await reachableSignedOut(PREVIEW_CARD_PATH)).toBe(true);
  });

  it('would notice a gated path', async () => {
    expect(await reachableSignedOut('/office')).toBe(false);
  });
});
