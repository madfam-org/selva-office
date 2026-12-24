/**
 * Guest invitations: what the office's server and the browser both know.
 *
 * Janua keeps the invitations and decides who may manage them. The browser asks
 * this app (`/api/guest-invites`), whose server asks Janua with the session
 * (see lib/guest-invites-server.ts).
 */

export const GUEST_INVITES_PATH = '/api/guest-invites';

/** Janua's limits. */
export const MAX_LABEL_LENGTH = 255;
export const MAX_VISIT_HOURS = 24;
export const MAX_LINK_HOURS = 720;

export interface GuestInvite {
  id: string;
  /** Who it is for, in the administrator's words. */
  label: string;
  /** The first characters of the code: tells two invitations apart, opens nothing. */
  codePrefix: string;
  /** How many guests may join with it. 0 is no limit. */
  maxUses: number;
  useCount: number;
  /** How long each guest may stay. */
  visitHours: number;
  /** When the link stops working. Null is never. */
  expiresAt: string | null;
  revoked: boolean;
}

/** The answer to creating one, the only time the code itself is given. */
export interface CreatedGuestInvite extends GuestInvite {
  code: string;
}

export interface NewGuestInvite {
  label: string;
  maxUses: number;
  visitHours: number;
  linkHours: number;
}

export type GuestInviteState = 'open' | 'revoked' | 'expired' | 'used-up';

export function guestInviteState(invite: GuestInvite, now = Date.now()): GuestInviteState {
  if (invite.revoked) return 'revoked';
  if (invite.expiresAt && Date.parse(invite.expiresAt) <= now) return 'expired';
  if (invite.maxUses > 0 && invite.useCount >= invite.maxUses) return 'used-up';
  return 'open';
}

/** The address a guest opens. The page is this app's, not Janua's. */
export function guestInviteLink(origin: string, code: string): string {
  return `${origin}/guest?invite=${encodeURIComponent(code)}`;
}
