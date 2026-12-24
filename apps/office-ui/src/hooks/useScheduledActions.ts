'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import {
  listScheduledActions,
  updateScheduledActionHitl,
} from '@/components/campaigns/api';
import type { HitlDecision, ScheduledActionRow } from '@/components/campaigns/types';
import { isDemo } from '@/lib/api';

const POLL_INTERVAL_MS = 15000;

interface ScheduledActionsState {
  actions: ScheduledActionRow[];
  /** True until the first answer, so a later refresh does not move the list. */
  loading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
  /** Approves or denies a queued post. Throws the reason when it is refused. */
  decide: (actionId: string, decision: HitlDecision) => Promise<void>;
}

/** The latest posts, and every post still in the queue however old it is. */
export function useScheduledActions(): ScheduledActionsState {
  const [actions, setActions] = useState<ScheduledActionRow[]>([]);
  const [loading, setLoading] = useState(() => !isDemo());
  const [error, setError] = useState<string | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | undefined>(undefined);

  const refresh = useCallback(async () => {
    if (isDemo()) return;
    try {
      const [latest, queued] = await Promise.all([
        listScheduledActions(),
        listScheduledActions('pending', 200),
      ]);
      const byId = new Map([...latest, ...queued].map((action) => [action.id, action]));
      setActions(
        [...byId.values()].sort(
          (a, b) => Date.parse(b.scheduled_for) - Date.parse(a.scheduled_for),
        ),
      );
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load scheduled actions');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (isDemo()) return undefined;
    void refresh();
    pollRef.current = setInterval(() => {
      void refresh();
    }, POLL_INTERVAL_MS);
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
    };
  }, [refresh]);

  const decide = useCallback(
    async (actionId: string, decision: HitlDecision) => {
      try {
        await updateScheduledActionHitl(actionId, decision);
      } finally {
        await refresh();
      }
    },
    [refresh],
  );

  return { actions, loading, error, refresh, decide };
}
