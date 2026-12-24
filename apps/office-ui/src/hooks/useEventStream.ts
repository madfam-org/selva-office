'use client';

import { useState, useCallback } from 'react';
import type { EventCategory, WireTaskEvent } from '@selva/shared-types';
import { useLiveSocket } from '@/hooks/useLiveSocket';
import { apiFetch, isDemo } from '@/lib/api';

function resolveWsBaseUrl(): string {
  if (process.env.NEXT_PUBLIC_EVENTS_WS_URL) return process.env.NEXT_PUBLIC_EVENTS_WS_URL;
  const apiUrl = process.env.NEXT_PUBLIC_API_URL;
  if (apiUrl) return apiUrl.replace(/^http/, 'ws') + '/api/v1/events/ws';
  return 'ws://localhost:4300/api/v1/events/ws';
}
const WS_BASE_URL = resolveWsBaseUrl();

const MAX_IN_MEMORY = 500;

export interface EventFilters {
  eventCategory: EventCategory | null;
  eventType: string | null;
  taskId: string | null;
  agentId: string | null;
  searchQuery: string;
}

interface EventStreamState {
  // Wire shape from /api/v1/events and the WS event stream (snake_case).
  // Consumers (OpsFeed) already read snake_case fields; the previous
  // hand-written `TaskEvent` was a structural shadow of `TaskEventResponse`.
  events: WireTaskEvent[];
  connected: boolean;
  filters: EventFilters;
  setFilters: (filters: Partial<EventFilters>) => void;
  loadMore: () => Promise<void>;
  hasMore: boolean;
  loading: boolean;
}

/**
 * React hook for the real-time event stream.
 * Connects to the nexus-api events WebSocket, listens for task_event messages,
 * and provides filtering and pagination.
 */
export function useEventStream(): EventStreamState {
  const [allEvents, setAllEvents] = useState<WireTaskEvent[]>([]);
  const [hasMore, setHasMore] = useState(true);
  const [loading, setLoading] = useState(false);
  const [filters, setFiltersState] = useState<EventFilters>({
    eventCategory: null,
    eventType: null,
    taskId: null,
    agentId: null,
    searchQuery: '',
  });

  const connected = useLiveSocket('events', WS_BASE_URL, {
    enabled: !isDemo(),
    onMessage: (data) => {
      const message = data as { type: string; payload: unknown };

      switch (message.type) {
        case 'event_batch':
          setAllEvents(message.payload as WireTaskEvent[]);
          break;
        case 'task_event': {
          const taskEvent = message.payload as WireTaskEvent;
          setAllEvents((prev) => {
            // Avoid duplicates
            if (prev.some((e) => e.id === taskEvent.id)) return prev;
            return [taskEvent, ...prev].slice(0, MAX_IN_MEMORY);
          });
          break;
        }
      }
    },
  });

  const loadMore = useCallback(async () => {
    if (loading || !hasMore) return;
    setLoading(true);
    try {
      const params = new URLSearchParams({
        limit: '50',
        offset: String(allEvents.length),
      });
      const res = await apiFetch(`/api/v1/events?${params}`);
      if (res.ok) {
        const older = (await res.json()) as WireTaskEvent[];
        if (older.length < 50) setHasMore(false);
        setAllEvents((prev) => {
          const ids = new Set(prev.map((e) => e.id));
          const deduped = older.filter((e) => !ids.has(e.id));
          return [...prev, ...deduped];
        });
      }
    } catch {
      // Silently fail
    } finally {
      setLoading(false);
    }
  }, [allEvents.length, loading, hasMore]);

  const setFilters = useCallback((partial: Partial<EventFilters>) => {
    setFiltersState((prev) => ({ ...prev, ...partial }));
  }, []);

  // Apply client-side filters
  const events = allEvents.filter((e) => {
    if (filters.eventCategory && e.event_category !== filters.eventCategory) return false;
    if (filters.eventType && e.event_type !== filters.eventType) return false;
    if (filters.taskId && e.task_id !== filters.taskId) return false;
    if (filters.agentId && e.agent_id !== filters.agentId) return false;
    if (filters.searchQuery) {
      const q = filters.searchQuery.toLowerCase();
      const searchable = [
        e.event_type,
        e.node_id,
        e.provider,
        e.model,
        e.error_message,
        e.graph_type,
      ]
        .filter(Boolean)
        .join(' ')
        .toLowerCase();
      if (!searchable.includes(q)) return false;
    }
    return true;
  });

  return { events, connected, filters, setFilters, loadMore, hasMore, loading };
}
