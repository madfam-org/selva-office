/**
 * One deployment serves the public site (selva.town) and the application
 * (app.selva.town). Only the application stays out of search engines, so the
 * X-Robots-Tag header below is tied to this host and never to selva.town.
 */
const APP_HOST_PATTERN = 'app\\.selva\\.town';

/** @type {import('next').NextConfig} */
const nextConfig = {
  output: 'standalone',
  transpilePackages: ['@selva/ui', '@selva/shared-types', '@janua/nextjs-sdk'],
  experimental: {
    clientTraceMetadata: ['sentry-trace', 'baggage'],
  },
  // Next.js applies these headers before the middleware and the filesystem, so
  // redirects, API answers, static files and 404s carry them too; the
  // middleware skips static files. Only Next's own 308s that tidy an address
  // (`/login/`, `//login`) go without; the page they lead to carries the
  // header. The robots.txt of this host must keep `User-agent: *` open
  // (src/lib/seo/crawl.ts), or a crawler never fetches a page and never reads
  // this header.
  async headers() {
    return [
      {
        source: '/:path*',
        has: [{ type: 'host', value: APP_HOST_PATTERN }],
        headers: [{ key: 'X-Robots-Tag', value: 'noindex, nofollow' }],
      },
    ];
  },
};

if (process.env.SENTRY_AUTH_TOKEN && process.env.SENTRY_ORG) {
  const { withSentryConfig } = require('@sentry/nextjs');

  module.exports = withSentryConfig(nextConfig, {
    org: process.env.SENTRY_ORG,
    project: process.env.SENTRY_PROJECT || 'selva-office-ui',
    url: process.env.SENTRY_URL || 'https://sentry.io/',
    authToken: process.env.SENTRY_AUTH_TOKEN,
    silent: !process.env.CI,
    widenClientFileUpload: true,
    tunnelRoute: '/monitoring',
    webpack: {
      treeshake: {
        removeDebugLogging: true,
      },
      automaticVercelMonitors: false,
    },
  });
} else {
  module.exports = nextConfig;
}
