'use client';

import { useEffect, useState } from 'react';

export interface Session {
  /** The signed-in person's id. */
  subject: string | null;
  /** MADFAM platform administrator, exactly as the server read it. */
  platformAdmin: boolean;
}

/**
 * The signed-in person, from `GET /api/session`. Null when the server says nobody
 * is, undefined while the answer is on its way or could not be had. Neither one
 * shows anything that needs a role.
 */
export function useSession(): Session | null | undefined {
  const [session, setSession] = useState<Session | null>();

  useEffect(() => {
    let live = true;
    fetch('/api/session', { credentials: 'same-origin' })
      .then(async (response) => {
        if (response.status === 401) {
          if (live) setSession(null);
          return;
        }
        if (!response.ok) return;
        const body = (await response.json()) as { sub?: unknown; platform_admin?: unknown };
        if (!live) return;
        setSession({
          subject: typeof body.sub === 'string' ? body.sub : null,
          platformAdmin: body.platform_admin === true,
        });
      })
      .catch(() => {
        // Unknown stays undefined.
      });
    return () => {
      live = false;
    };
  }, []);

  return session;
}
