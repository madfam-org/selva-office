'use client';

import { useSession } from './useSession';

/** The signed-in person's id, or null while it is unknown. */
export function useSessionSubject(): string | null {
  return useSession()?.subject ?? null;
}
