// @vitest-environment node
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { unstable_getResponseFromNextConfig } from 'next/experimental/testing/server';
import { NextRequest } from 'next/server';
import nextConfig from '../../next.config.js';
import { middleware } from '../middleware';

const ORIGIN = 'https://admin.selva.town';

/** What next.config.js adds to a response, resolved by Next's own matcher. */
async function configRobotsTag(route: string): Promise<string | null> {
  const res = await unstable_getResponseFromNextConfig({ url: `${ORIGIN}${route}`, nextConfig });
  return res.headers.get('x-robots-tag');
}

describe('X-Robots-Tag', () => {
  it.each([
    '/',
    '/login',
    '/login/',
    '/login?redirect=%2F',
    '/no-access',
    '/api/health',
    '/api/auth/sso',
    '/api/nexus/agents',
    '/robots.txt',
    '/_next/static/chunks/main.js',
    '/favicon.ico',
    '/no/such/page',
  ])('keeps the admin app out of search engines: %s', async (route) => {
    expect(await configRobotsTag(route)).toBe('noindex, nofollow');
  });

  it('covers the address the middleware redirects to the sign-in page', async () => {
    const res = await middleware(new NextRequest(`${ORIGIN}/`));
    expect(res.status).toBe(307);
    expect(new URL(res.headers.get('location')!).pathname).toBe('/login');
    expect(await configRobotsTag('/')).toBe('noindex, nofollow');
  });
});

describe('robots.txt', () => {
  const file = readFileSync(path.resolve(__dirname, '../../public/robots.txt'), 'utf8');
  const groups = file.trimEnd().split('\n\n');

  it('is not behind the sign-in', async () => {
    const res = await middleware(new NextRequest(`${ORIGIN}/robots.txt`));
    expect(res.headers.get('x-middleware-next')).toBe('1');
    expect(res.headers.get('location')).toBeNull();
  });

  it('lets search crawlers fetch pages, so they can read the noindex header', () => {
    expect(groups).toHaveLength(3);
    expect(groups[0].split('\n').every((line) => line.startsWith('# '))).toBe(true);
    expect(groups[0]).toContain('X-Robots-Tag: noindex, nofollow');
    expect(groups[2]).toBe('User-agent: *\nAllow: /');
  });

  it('blocks the nine AI crawlers', () => {
    expect(groups[1].split('\n')).toEqual([
      'User-agent: ClaudeBot',
      'User-agent: anthropic-ai',
      'User-agent: GPTBot',
      'User-agent: OAI-SearchBot',
      'User-agent: ChatGPT-User',
      'User-agent: PerplexityBot',
      'User-agent: Google-Extended',
      'User-agent: CCBot',
      'User-agent: Applebot-Extended',
      'Disallow: /',
    ]);
  });
});
