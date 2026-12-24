'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import {
  GUEST_INVITES_PATH,
  type CreatedGuestInvite,
  type GuestInvite,
  type NewGuestInvite,
} from '@/lib/guest-invites';

const PROBLEMS: Record<number, string> = {
  400: 'Those options were not accepted. Check them and try again.',
  401: 'Your session ended. Sign in again to invite guests.',
  403: 'Only an administrator of your organization can invite guests.',
  404: 'That invitation no longer exists.',
  429: 'Too many requests. Wait a minute and try again.',
};
const UNAVAILABLE = 'Invitations are not available right now. Try again in a moment.';

/** Throws an error whose message can be shown as it is. */
async function send(path: string, init?: RequestInit): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(path, { credentials: 'same-origin', ...init });
  } catch {
    throw new Error(UNAVAILABLE);
  }
  if (!response.ok) throw new Error(PROBLEMS[response.status] ?? UNAVAILABLE);
  return response;
}

export interface GuestInvites {
  /** The server has listed the invitations, so this person may manage them. */
  allowed: boolean;
  invites: GuestInvite[];
  /** Why the last reading failed, for people. */
  problem: string | null;
  refresh: () => Promise<void>;
  /** Both throw an error whose message can be shown as it is. */
  create: (wanted: NewGuestInvite) => Promise<CreatedGuestInvite>;
  revoke: (id: string) => Promise<void>;
}

/**
 * The organization's guest invitations. `allowed` starts false and only the
 * server's answer makes it true, so nobody is offered a panel that would refuse
 * them.
 */
export function useGuestInvites(enabled: boolean): GuestInvites {
  const [invites, setInvites] = useState<GuestInvite[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  /** How many links were made or revoked here. A list asked for before the last one is out of date. */
  const changes = useRef(0);

  const refresh = useCallback(async () => {
    const before = changes.current;
    try {
      const response = await send(GUEST_INVITES_PATH);
      const body = (await response.json()) as { invites: GuestInvite[] };
      if (changes.current === before) setInvites(body.invites);
      setProblem(null);
    } catch (error) {
      setProblem(error instanceof Error ? error.message : UNAVAILABLE);
    }
  }, []);

  useEffect(() => {
    if (enabled) void refresh();
  }, [enabled, refresh]);

  const create = useCallback(async (wanted: NewGuestInvite) => {
    const response = await send(GUEST_INVITES_PATH, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(wanted),
    });
    const { code, ...invite } = (await response.json()) as CreatedGuestInvite;
    changes.current += 1;
    setInvites((current) => [invite, ...(current ?? [])]);
    return { ...invite, code };
  }, []);

  const revoke = useCallback(async (id: string) => {
    await send(`${GUEST_INVITES_PATH}/${id}`, { method: 'DELETE' });
    changes.current += 1;
    setInvites(
      (current) =>
        current?.map((invite) => (invite.id === id ? { ...invite, revoked: true } : invite)) ?? null,
    );
  }, []);

  return { allowed: invites !== null, invites: invites ?? [], problem, refresh, create, revoke };
}
