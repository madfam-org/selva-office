'use client';

/**
 * useIsMadfamAdmin — default-deny admin gate for the Atrium.
 *
 * `true` only once the server has said this person is a MADFAM platform
 * administrator (`GET /api/session`, read from the verified session token).
 * While it is being asked, on any error and for guests it is `false`.
 *
 * The session cookie is httpOnly, so nothing here reads `document.cookie`: that
 * answered "not an admin" to every real sign-in.
 *
 * SECURITY NOTE: this is UI-side gating only. The real authorization
 * boundary is the target service (Janua, Karafiel admin, etc.), which checks
 * the person's role on every request. The hook exists so we don't show admin
 * entry points to people who clearly aren't admins.
 */

import { useSession } from './useSession';

export function useIsMadfamAdmin(): boolean {
  return useSession()?.platformAdmin === true;
}
