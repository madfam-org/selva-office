/** @type {import('next').NextConfig} */
const nextConfig = {
  output: 'standalone',
  transpilePackages: ['@selva/ui', '@selva/shared-types', '@janua/nextjs-sdk'],
  // The admin app stays out of search engines. Next.js applies these headers
  // before the middleware and the filesystem, so redirects, API answers,
  // static files and 404s carry them too; the middleware skips static files.
  // public/robots.txt must keep `User-agent: *` open, or a crawler never
  // fetches a page and never reads this header.
  async headers() {
    return [
      {
        // Not '/:path*': that pattern misses the redirect of `/login/` to `/login`.
        source: '/(.*)',
        headers: [{ key: 'X-Robots-Tag', value: 'noindex, nofollow' }],
      },
    ];
  },
};
module.exports = nextConfig;
