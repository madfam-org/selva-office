'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import {
  ApiError,
  cancelSchedule,
  createSchedule,
  decideSchedule,
  listSchedules,
} from '@/components/campaigns/api';
import type { HitlDecision, Schedule, ScheduleCreate } from '@/components/campaigns/types';

const REFRESH_MS = 60_000;

/**
 * Whether the signed-in person administers their organization.
 *
 * The API decides: it serves the schedule list to exactly the people who may
 * approve a post, so its answer is the check. `unknown` means it could not be
 * asked.
 */
export type AdminAccess = 'checking' | 'admin' | 'member' | 'unknown';

export interface SchedulesState {
  schedules: Schedule[];
  access: AdminAccess;
  error: string | null;
  /** The moment of the last answer; upcoming runs are counted from it. */
  now: Date;
  refresh: () => Promise<void>;
  create: (body: ScheduleCreate) => Promise<void>;
  decide: (id: string, decision: HitlDecision) => Promise<void>;
  cancel: (id: string) => Promise<void>;
}

export function useSchedules(active: boolean): SchedulesState {
  const [schedules, setSchedules] = useState<Schedule[]>([]);
  const [access, setAccess] = useState<AdminAccess>('checking');
  const [error, setError] = useState<string | null>(null);
  const [now, setNow] = useState(() => new Date());
  const latest = useRef(0);

  const refresh = useCallback(async () => {
    const request = ++latest.current;
    try {
      const rows = await listSchedules();
      if (request !== latest.current) return; // a newer request has the answer
      setSchedules(rows);
      setAccess('admin');
      setError(null);
    } catch (err) {
      if (request !== latest.current) return;
      if (err instanceof ApiError && err.status === 403) {
        setSchedules([]);
        setAccess('member');
        setError(null);
      } else {
        setAccess((current) => (current === 'checking' ? 'unknown' : current));
        setError(err instanceof Error ? err.message : 'The request failed');
      }
    }
    setNow(new Date());
  }, []);

  useEffect(() => {
    if (!active) return undefined;
    void refresh();
    const timer = setInterval(() => void refresh(), REFRESH_MS);
    return () => clearInterval(timer);
  }, [active, refresh]);

  /** Runs a change, then reloads whether it worked or not: a refusal often means the list is old. */
  const change = useCallback(
    async (action: () => Promise<unknown>) => {
      try {
        await action();
      } finally {
        await refresh();
      }
    },
    [refresh],
  );

  const create = useCallback((body: ScheduleCreate) => change(() => createSchedule(body)), [change]);
  const decide = useCallback(
    (id: string, decision: HitlDecision) => change(() => decideSchedule(id, decision)),
    [change],
  );
  const cancel = useCallback((id: string) => change(() => cancelSchedule(id)), [change]);

  return { schedules, access, error, now, refresh, create, decide, cancel };
}
