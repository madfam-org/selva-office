'use client';

import { useEffect, useState } from 'react';

export interface Session {
  /** The signed-in person's id. */
  subject: string | null;
  /** MADFAM platform administrator, exactly as the server read it. */
  platformAdmin: boolean;
}

/**
 * The signed-in person, from `GET /api/session`. Null while the answer is on
 * its way, and for good when there is none: callers treat null as "no".
 */
export function useSession(): Session | null {
  const [session, setSession] = useState<Session | null>(null);

  useEffect(() => {
    let live = true;
    fetch('/api/session', { credentials: 'same-origin' })
      .then((response) => (response.ok ? response.json() : null))
      .then((body: { sub?: unknown; platform_admin?: unknown } | null) => {
        if (!live || !body) return;
        setSession({
          subject: typeof body.sub === 'string' ? body.sub : null,
          platformAdmin: body.platform_admin === true,
        });
      })
      .catch(() => {
        // Unknown stays null.
      });
    return () => {
      live = false;
    };
  }, []);

  return session;
}
