import { buildRobotsTxt } from '@/lib/seo/crawl';

// A route handler, not Next's robots.ts: the file depends on the request host,
// and the metadata convention cannot write the comment the app host's file has.
export const dynamic = 'force-dynamic';

export function GET(request: Request): Response {
  return new Response(buildRobotsTxt(request.headers.get('host') ?? ''), {
    headers: {
      'Content-Type': 'text/plain; charset=utf-8',
      'Cache-Control': 'public, max-age=0, must-revalidate',
    },
  });
}
