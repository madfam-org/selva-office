/**
 * API client for the Nexus API (admin app).
 *
 * Requests go to this app's same-origin proxy (`/api/nexus/<path>`, see
 * app/api/nexus/[...path]/route.ts), which verifies the admin session and
 * attaches the Janua access token server-side from httpOnly cookies. The
 * token is never readable by browser JS.
 */

import { NEXUS_PROXY_PREFIX } from './nexus-proxy';

export async function apiFetch(
  path: string,
  init?: RequestInit,
): Promise<Response> {
  const headers = new Headers(init?.headers);
  if (!headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }

  return fetch(`${NEXUS_PROXY_PREFIX}${path}`, {
    ...init,
    headers,
    credentials: 'same-origin',
  });
}

/**
 * Nexus list endpoints answer with a page, `{ items, total, limit, offset }`.
 * These read one defensively: a bare array is accepted as the items, and any
 * other body yields an empty list.
 */
export function pageItems<T>(body: unknown): T[] {
  if (Array.isArray(body)) return body as T[];
  if (body && typeof body === 'object') {
    const items = (body as { items?: unknown }).items;
    if (Array.isArray(items)) return items as T[];
  }
  return [];
}

/** The `total` of a Nexus page, falling back to the number of items. */
export function pageTotal(body: unknown): number {
  if (body && typeof body === 'object' && !Array.isArray(body)) {
    const total = (body as { total?: unknown }).total;
    if (typeof total === 'number' && Number.isFinite(total)) return total;
  }
  return pageItems(body).length;
}

/** `GET /api/v1/billing/tokens` answers in snake_case. */
export interface ComputeTokenStatus {
  daily_limit: number;
  used: number;
  remaining: number;
  reset_at: string;
}
