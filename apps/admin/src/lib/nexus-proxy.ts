/**
 * Same-origin proxy to the Nexus API.
 *
 * The session token lives in an httpOnly cookie that browser JS cannot read,
 * so `apiFetch` (lib/api.ts) calls `/api/nexus/<nexus path>` on this origin
 * and the route handler attaches `Authorization: Bearer <token>` server-side.
 *
 * Only `/api/v1/...` paths are forwarded, to one fixed upstream; cookies are
 * never forwarded upstream and upstream `Set-Cookie` headers are dropped.
 */

export const NEXUS_PROXY_PREFIX = '/api/nexus';

/** Request headers never forwarded upstream. */
const DROPPED_REQUEST_HEADERS = new Set([
  'authorization',
  'cookie',
  'host',
  'connection',
  'keep-alive',
  'proxy-authorization',
  'proxy-connection',
  'te',
  'trailer',
  'transfer-encoding',
  'upgrade',
  'content-length',
  'accept-encoding',
  'origin',
  'referer',
]);

/** Response headers never passed back to the browser. */
const DROPPED_RESPONSE_HEADERS = new Set([
  'set-cookie',
  'connection',
  'keep-alive',
  'transfer-encoding',
  'content-encoding',
  'content-length',
]);

/**
 * Map the catch-all segments to an upstream path, or null when the path is
 * outside `/api/v1/` or contains dot segments / empty segments.
 */
export function upstreamPath(segments: string[] | undefined): string | null {
  if (!segments || segments.length < 3) return null;
  if (segments[0] !== 'api' || segments[1] !== 'v1') return null;
  for (const segment of segments) {
    if (!segment || segment === '.' || segment === '..') return null;
    if (segment.includes('/') || segment.includes('\\')) return null;
  }
  return `/${segments.map(encodeURIComponent).join('/')}`;
}

export interface ProxyOptions {
  upstreamBase: string;
  token: string | null | undefined;
}

/** Redirect statuses that keep the method and body (the ones Starlette emits). */
const METHOD_PRESERVING_REDIRECTS = new Set([307, 308]);

/**
 * When the upstream answers with a redirect that only appends a trailing
 * slash to the requested path (Starlette's `redirect_slashes` for routes
 * declared as `/`), return the slash-terminated target on the same fixed
 * upstream; otherwise null.
 *
 * The Location header itself is never followed: it carries the upstream's own
 * idea of scheme and host (plain http behind the ingress), which the browser
 * would refuse as mixed content, and this app's routing strips trailing
 * slashes before they reach this proxy, so the browser cannot ask for the
 * canonical path itself.
 */
export function trailingSlashTarget(target: URL, upstream: Response): URL | null {
  if (!METHOD_PRESERVING_REDIRECTS.has(upstream.status)) return null;
  const location = upstream.headers.get('location');
  if (!location) return null;

  let resolved: URL;
  try {
    resolved = new URL(location, target);
  } catch {
    return null;
  }
  if (target.pathname.endsWith('/')) return null;
  if (resolved.pathname !== `${target.pathname}/`) return null;
  if (resolved.search !== target.search) return null;

  const next = new URL(target);
  next.pathname = `${target.pathname}/`;
  return next;
}

export async function proxyToNexus(
  request: Request,
  segments: string[] | undefined,
  { upstreamBase, token }: ProxyOptions,
): Promise<Response> {
  const path = upstreamPath(segments);
  if (!path) {
    return Response.json({ error: 'not_found' }, { status: 404 });
  }
  if (!token) {
    return Response.json(
      { error: 'unauthorized', detail: 'valid session required' },
      { status: 401, headers: { 'WWW-Authenticate': 'Bearer' } },
    );
  }

  const incoming = new URL(request.url);
  const target = new URL(`${upstreamBase.replace(/\/+$/, '')}${path}`);
  target.search = incoming.search;

  const headers = new Headers();
  request.headers.forEach((value, key) => {
    if (!DROPPED_REQUEST_HEADERS.has(key.toLowerCase())) headers.set(key, value);
  });
  headers.set('Authorization', `Bearer ${token}`);

  const method = request.method.toUpperCase();
  const hasBody = method !== 'GET' && method !== 'HEAD';
  const body = hasBody ? await request.arrayBuffer() : undefined;

  const send = (url: URL) =>
    fetch(url, { method, headers, body, redirect: 'manual', cache: 'no-store' });

  let upstream: Response;
  try {
    upstream = await send(target);
    const slashTarget = trailingSlashTarget(target, upstream);
    if (slashTarget) {
      // Drain the (empty) redirect body rather than cancel it: inside a route
      // handler Next's patched fetch may hand back one branch of a tee'd body,
      // and cancelling a single tee branch never settles, so the follow-up
      // request was never sent.
      await upstream.arrayBuffer();
      upstream = await send(slashTarget);
    }
  } catch {
    return Response.json({ error: 'upstream_unavailable' }, { status: 502 });
  }

  const responseHeaders = new Headers();
  upstream.headers.forEach((value, key) => {
    if (!DROPPED_RESPONSE_HEADERS.has(key.toLowerCase())) responseHeaders.set(key, value);
  });
  responseHeaders.set('Cache-Control', 'no-store');

  return new Response(upstream.body, {
    status: upstream.status,
    statusText: upstream.statusText,
    headers: responseHeaders,
  });
}
