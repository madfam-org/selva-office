'use client';

import { useEffect, useState } from 'react';

/** The signed-in person's id, or null while it is unknown. */
export function useSessionSubject(): string | null {
  const [subject, setSubject] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    fetch('/api/session', { credentials: 'same-origin' })
      .then((response) => (response.ok ? response.json() : null))
      .then((body: { sub?: unknown } | null) => {
        if (live && typeof body?.sub === 'string') setSubject(body.sub);
      })
      .catch(() => {
        // Records then show the id instead of "you".
      });
    return () => {
      live = false;
    };
  }, []);

  return subject;
}
