'use client';

/**
 * useEntitlements — single-responsibility hook that triggers a fetch of
 * the operator's MADFAM entitlements when the Atrium mounts.
 *
 * One request per Atrium mount, whatever the answer: the effect must not
 * depend on the store's status, or a refusal (`error`) starts the next request
 * at once and the page asks for ever. The store rejects concurrent fetches. Re-mounts (e.g. SPA route change)
 * re-poll, which is the simplest implementation path for Phase 1 — the
 * ADR § Phase 2 swaps this for a Server-Sent Events stream so changes
 * to a user's plan reach the UI without a re-mount.
 */

import { useEffect } from 'react';
import { useEntitlementsStore } from '@/stores/entitlements';

export function useEntitlements(): void {
  useEffect(() => {
    const { status, fetch } = useEntitlementsStore.getState();
    if (status !== 'ready') void fetch();
  }, []);
}
