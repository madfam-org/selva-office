/**
 * The office server's side of guest invitations: asks Janua with the session
 * token, which the browser cannot read.
 *
 * The organization is the one in the verified session, never one the browser
 * names. Janua checks on every call that the person owns or administers it.
 */

import type { NextRequest } from 'next/server';
import {
  MAX_LABEL_LENGTH,
  MAX_LINK_HOURS,
  MAX_VISIT_HOURS,
  type GuestInvite,
  type NewGuestInvite,
} from './guest-invites';
import { januaIssuerUrl } from './janua-oauth';
import { SESSION_COOKIE, verifySessionToken } from './verify-session';

const TIMEOUT_MS = 10_000;
const UUID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

/** The invitation as Janua writes it. */
interface JanuaInvite {
  id: string;
  label: string;
  token_prefix: string;
  max_uses: number;
  use_count: number;
  guest_ttl_hours: number;
  expires_at: string | null;
  revoked: boolean;
}

function answer(body: unknown, status = 200): Response {
  return Response.json(body, { status, headers: { 'Cache-Control': 'no-store' } });
}

function refusal(error: string, status: number): Response {
  return answer({ error }, status);
}

function toInvite(invite: JanuaInvite): GuestInvite {
  return {
    id: invite.id,
    label: invite.label,
    codePrefix: invite.token_prefix,
    maxUses: invite.max_uses,
    useCount: invite.use_count,
    visitHours: invite.guest_ttl_hours,
    expiresAt: invite.expires_at,
    revoked: invite.revoked,
  };
}

/** Janua's answer, or the refusal to pass on instead of it. */
async function askJanua(
  request: NextRequest,
  init: { method: 'GET' | 'POST' | 'DELETE'; path?: string; body?: unknown },
): Promise<{ ok: Response } | { refused: Response }> {
  const token = request.cookies.get(SESSION_COOKIE)?.value;
  const session = await verifySessionToken(token);
  if (session.status !== 'ok') return { refused: refusal('unauthorized', 401) };

  const org = session.claims.org_id;
  if (session.kind !== 'user' || typeof org !== 'string' || !UUID.test(org)) {
    return { refused: refusal('not_administrator', 403) };
  }

  let response: Response;
  try {
    response = await fetch(
      `${januaIssuerUrl()}/api/v1/organizations/${org}/guest-invites${init.path ?? ''}`,
      {
        method: init.method,
        headers: {
          Authorization: `Bearer ${token}`,
          Accept: 'application/json',
          ...(init.body ? { 'Content-Type': 'application/json' } : {}),
        },
        body: init.body ? JSON.stringify(init.body) : undefined,
        cache: 'no-store',
        redirect: 'error',
        signal: AbortSignal.timeout(TIMEOUT_MS),
      },
    );
  } catch {
    return { refused: refusal('unavailable', 503) };
  }

  if (response.ok) return { ok: response };
  // Janua answers 404 both to a person who does not administer the organization
  // and for an invitation that is not there. Only a path names an invitation.
  if (response.status === 404) {
    return {
      refused: init.path ? refusal('not_found', 404) : refusal('not_administrator', 403),
    };
  }
  if (response.status === 400 || response.status === 422) {
    return { refused: refusal('invalid', 400) };
  }
  if (response.status === 429) return { refused: refusal('busy', 429) };
  // A 401 lands here too: the session was valid a moment ago, so it is Janua
  // that does not take it, and signing in again would not help.
  // eslint-disable-next-line no-console
  console.warn(`Janua answered ${response.status} to a guest invitation request`);
  return { refused: refusal('unavailable', 503) };
}

export async function listGuestInvites(request: NextRequest): Promise<Response> {
  const result = await askJanua(request, { method: 'GET' });
  if ('refused' in result) return result.refused;
  const { invites } = (await result.ok.json()) as { invites: JanuaInvite[] };
  return answer({ invites: invites.map(toInvite) });
}

function wholeNumber(value: unknown, min: number, max: number): value is number {
  return Number.isInteger(value) && (value as number) >= min && (value as number) <= max;
}

function readNewInvite(body: unknown): NewGuestInvite | null {
  if (body === null || typeof body !== 'object') return null;
  const { label, maxUses, visitHours, linkHours } = body as Record<string, unknown>;
  if (typeof label !== 'string' || label.trim().length > MAX_LABEL_LENGTH) return null;
  if (!wholeNumber(maxUses, 0, 10_000)) return null;
  if (!wholeNumber(visitHours, 1, MAX_VISIT_HOURS)) return null;
  // Janua also takes no end date. A link that never stops working is not offered.
  if (!wholeNumber(linkHours, 1, MAX_LINK_HOURS)) return null;
  return { label: label.trim(), maxUses, visitHours, linkHours };
}

export async function createGuestInvite(request: NextRequest): Promise<Response> {
  // A form on another site can send a body, but not with this content type.
  const isJson = request.headers.get('content-type')?.startsWith('application/json');
  const wanted = isJson ? readNewInvite(await request.json().catch(() => null)) : null;
  if (!wanted) return refusal('invalid', 400);

  const result = await askJanua(request, {
    method: 'POST',
    body: {
      label: wanted.label,
      max_uses: wanted.maxUses,
      guest_ttl_hours: wanted.visitHours,
      expires_in_hours: wanted.linkHours,
    },
  });
  if ('refused' in result) return result.refused;
  const created = (await result.ok.json()) as JanuaInvite & { token: string };
  return answer({ ...toInvite(created), code: created.token }, 201);
}

export async function revokeGuestInvite(request: NextRequest, id: string): Promise<Response> {
  if (!UUID.test(id)) return refusal('not_found', 404);
  const result = await askJanua(request, { method: 'DELETE', path: `/${id}` });
  if ('refused' in result) return result.refused;
  return new Response(null, { status: 204, headers: { 'Cache-Control': 'no-store' } });
}
