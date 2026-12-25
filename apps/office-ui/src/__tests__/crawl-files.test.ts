import { readFileSync, readdirSync } from 'node:fs';
import path from 'node:path';
import { describe, it, expect, vi } from 'vitest';
import { unstable_getResponseFromNextConfig } from 'next/experimental/testing/server';
import { NextRequest } from 'next/server';
import nextConfig from '../../next.config.js';
import { GET as robotsRoute } from '../app/robots.txt/route';
import { middleware } from '../middleware';
import {
  BLOCKED_AI_CRAWLERS,
  CRAWL_FILE_PATHS,
  MARKETING_DISALLOW,
  PUBLIC_UNLISTED_PATHS,
  SITEMAP_PATHS,
  buildLlmsTxt,
  buildRobotsTxt,
  buildSitemap,
} from '@/lib/seo/crawl';

const PROD = { appUrl: 'https://app.selva.town', marketingUrl: 'https://selva.town' };
const STAGING = {
  appUrl: 'https://staging.selva.town',
  marketingUrl: 'https://staging.selva.town',
};

function req(url: string, host: string): NextRequest {
  return new NextRequest(new URL(url), { headers: { host } });
}

describe('crawl files reach the app instead of the login redirect (J1 F8)', () => {
  for (const crawlPath of CRAWL_FILE_PATHS) {
    it(`passes ${crawlPath} through on selva.town and app.selva.town`, async () => {
      for (const host of ['selva.town', 'app.selva.town']) {
        const res = await middleware(req(`https://${host}${crawlPath}`, host));
        expect(res.headers.get('location')).toBeNull();
      }
    });

    it(`still 301s www.selva.town${crawlPath} to the apex`, async () => {
      const res = await middleware(req(`https://www.selva.town${crawlPath}`, 'www.selva.town'));
      expect(res.status).toBe(301);
      expect(new URL(res.headers.get('location')!).host).toBe('selva.town');
    });
  }

  it('keeps app routes behind the login redirect', async () => {
    const res = await middleware(req('https://selva.town/office', 'selva.town'));
    expect(new URL(res.headers.get('location')!).pathname).toBe('/login');
  });
});

/** What next.config.js adds to a response, resolved by Next's own matcher. */
async function configRobotsTag(url: string): Promise<string | null> {
  const host = new URL(url).host;
  const res = await unstable_getResponseFromNextConfig({ url, nextConfig, headers: { host } });
  return res.headers.get('x-robots-tag');
}

describe('X-Robots-Tag', () => {
  const PATHS = [
    '/',
    '/office',
    '/login',
    '/login/',
    '/login?redirect=%2Foffice',
    '/demo',
    '/api/health',
    '/api/nexus/agents',
    '/robots.txt',
    '/_next/static/chunks/main.js',
    '/assets/selva-card-v1.png',
    '/no/such/page',
  ];

  it.each(PATHS)('keeps app.selva.town out of search engines: %s', async (route) => {
    expect(await configRobotsTag(`https://app.selva.town${route}`)).toBe('noindex, nofollow');
  });

  it.each(PATHS)('never appears on selva.town or www.selva.town: %s', async (route) => {
    expect(await configRobotsTag(`https://selva.town${route}`)).toBeNull();
    expect(await configRobotsTag(`https://www.selva.town${route}`)).toBeNull();
  });

  it('covers the addresses the middleware redirects on app.selva.town', async () => {
    for (const [route, target] of [
      ['/', '/office'],
      ['/office', '/login'],
    ]) {
      const url = `https://app.selva.town${route}`;
      const res = await middleware(req(url, 'app.selva.town'));
      expect(res.status).toBe(307);
      expect(new URL(res.headers.get('location')!).pathname).toBe(target);
      expect(await configRobotsTag(url)).toBe('noindex, nofollow');
    }
  });

  it('is not added by the middleware on the public site', async () => {
    for (const host of ['selva.town', 'www.selva.town']) {
      const res = await middleware(req(`https://${host}/`, host));
      expect(res.headers.get('x-robots-tag')).toBeNull();
    }
  });
});

describe('robots', () => {
  it('gives selva.town real rules and a Sitemap line', () => {
    expect(buildRobotsTxt('selva.town', PROD)).toBe(
      [
        'User-Agent: *',
        'Allow: /',
        'Disallow: /api/',
        'Disallow: /artifacts',
        'Disallow: /atrium',
        'Disallow: /bundles',
        'Disallow: /catalog',
        'Disallow: /dragon-eggs',
        'Disallow: /guest',
        'Disallow: /jumanji',
        'Disallow: /login',
        'Disallow: /office',
        'Disallow: /onboarding',
        'Disallow: /settings',
        'Disallow: /status',
        '',
        'Sitemap: https://selva.town/sitemap.xml',
        '',
      ].join('\n'),
    );
  });

  it('lets search crawlers fetch app.selva.town, so they can read the noindex header', () => {
    const groups = buildRobotsTxt('app.selva.town', PROD).trimEnd().split('\n\n');
    expect(groups).toHaveLength(3);
    expect(groups[0].split('\n').every((line) => line.startsWith('# '))).toBe(true);
    expect(groups[0]).toContain('X-Robots-Tag: noindex, nofollow');
    expect(groups[2]).toBe('User-agent: *\nAllow: /');
  });

  it('blocks the nine AI crawlers on app.selva.town', () => {
    expect([...BLOCKED_AI_CRAWLERS]).toEqual([
      'ClaudeBot',
      'anthropic-ai',
      'GPTBot',
      'OAI-SearchBot',
      'ChatGPT-User',
      'PerplexityBot',
      'Google-Extended',
      'CCBot',
      'Applebot-Extended',
    ]);
    expect(buildRobotsTxt('app.selva.town', PROD).split('\n\n')[1]).toBe(
      [...BLOCKED_AI_CRAWLERS.map((bot) => `User-agent: ${bot}`), 'Disallow: /'].join('\n'),
    );
  });

  it('serves the admin app the same text', () => {
    const adminRobots = path.resolve(__dirname, '../../../admin/public/robots.txt');
    expect(readFileSync(adminRobots, 'utf8')).toBe(buildRobotsTxt('app.selva.town', PROD));
  });

  it('closes unknown hosts', () => {
    for (const host of ['admin.selva.town', 'www.selva.town', '']) {
      expect(buildRobotsTxt(host, PROD)).toBe('User-Agent: *\nDisallow: /\n');
    }
  });

  it('closes staging, where the marketing and app hosts are the same', () => {
    expect(buildRobotsTxt('staging.selva.town', STAGING)).toBe('User-Agent: *\nDisallow: /\n');
  });

  it('answers 200 text and picks the file by request host', async () => {
    vi.stubEnv('NEXT_PUBLIC_APP_URL', PROD.appUrl);
    vi.stubEnv('NEXT_PUBLIC_MARKETING_URL', PROD.marketingUrl);
    try {
      for (const host of ['app.selva.town', 'selva.town']) {
        const res = robotsRoute(req(`https://${host}/robots.txt`, host));
        expect(res.status).toBe(200);
        expect(res.headers.get('content-type')).toBe('text/plain; charset=utf-8');
        expect(await res.text()).toBe(buildRobotsTxt(host, PROD));
      }
    } finally {
      vi.unstubAllEnvs();
    }
  });

  it('classifies every top-level route as listed, public-unlisted or disallowed', () => {
    const appDir = path.resolve(__dirname, '../app');
    const routes = readdirSync(appDir, { withFileTypes: true })
      .filter(
        (entry) => entry.isDirectory() && !entry.name.startsWith('(') && !entry.name.includes('.'),
      )
      .map((entry) => `/${entry.name}`);
    const known = new Set<string>([
      ...SITEMAP_PATHS,
      ...PUBLIC_UNLISTED_PATHS,
      ...MARKETING_DISALLOW.map((p) => p.replace(/\/$/, '')),
    ]);
    expect(routes.filter((route) => !known.has(route))).toEqual([]);
  });
});

describe('sitemap', () => {
  it('lists only public marketing pages, absolute on selva.town', () => {
    expect(buildSitemap(PROD).map((entry) => entry.url)).toEqual([
      'https://selva.town/',
      'https://selva.town/pricing',
    ]);
  });
});

describe('llms.txt', () => {
  it('follows the convention and stays public', () => {
    const llms = buildLlmsTxt(PROD);
    expect(llms.startsWith('# Selva\n')).toBe(true);
    expect(llms).toMatch(/^> /m);
    expect(llms).toContain('## Links');
    expect(llms).toContain('(https://selva.town/pricing)');
    expect(llms).toContain('(https://app.selva.town/demo)');
    expect(llms).not.toMatch(/\$\s?\d|MXN|USD/);
    expect(llms).not.toMatch(/admin\.|api\.selva|gw\.selva|inference\.|localhost|svc\.cluster/);
  });
});
