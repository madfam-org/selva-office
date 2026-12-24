'use client';

import { useEffect, useRef, useState } from 'react';
import { getSessionToken } from '@/lib/api';
import { MAX_RECONNECT_DELAY_MS, SIGNED_OUT_RETRY_MS } from '@/lib/constants';
import { requestRealtimeTicket, type RealtimeChannel } from '@/lib/realtime-ticket';

interface LiveSocketOptions {
  /** False keeps the socket closed, as in the demo. */
  enabled: boolean;
  /** Receives each parsed message. `send` answers on the same socket. */
  onMessage: (message: unknown, send: (reply: object) => void) => void;
}

/**
 * An authenticated nexus-api WebSocket that reconnects with backoff.
 *
 * Browsers cannot set headers on a WebSocket, so the credential is a query
 * parameter: a fresh single-use ticket for a signed-in person, or the token
 * itself for a guest, who holds it in a readable cookie. With nobody signed in
 * the socket stays closed and asks again every minute.
 *
 * @returns whether the socket is open.
 */
export function useLiveSocket(
  channel: Exclude<RealtimeChannel, 'office'>,
  url: string,
  { enabled, onMessage }: LiveSocketOptions,
): boolean {
  const [connected, setConnected] = useState(false);
  const onMessageRef = useRef(onMessage);
  onMessageRef.current = onMessage;

  useEffect(() => {
    if (!enabled) return;

    let stopped = false;
    let attempts = 0;
    let socket: WebSocket | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const connectIn = (delay: number) => {
      if (stopped) return;
      timer = setTimeout(connect, delay + Math.random() * 1000);
    };

    const retry = () => {
      attempts++;
      connectIn(Math.min(MAX_RECONNECT_DELAY_MS, 1000 * Math.pow(2, attempts)));
    };

    const open = (credential: string) => {
      if (stopped) return;
      const ws = new WebSocket(`${url}${url.includes('?') ? '&' : '?'}${credential}`);
      socket = ws;

      ws.onopen = () => {
        setConnected(true);
        attempts = 0;
      };

      ws.onmessage = (event: MessageEvent) => {
        try {
          onMessageRef.current(JSON.parse(event.data as string), (reply) =>
            ws.send(JSON.stringify(reply)),
          );
        } catch {
          // Ignore malformed messages
        }
      };

      ws.onclose = (event: CloseEvent) => {
        setConnected(false);
        socket = null;
        if (event.code !== 1000) retry();
      };

      // onclose follows, and reconnects.
      ws.onerror = () => setConnected(false);
    };

    const connect = () => {
      const token = getSessionToken();
      if (token) {
        try {
          open(`token=${encodeURIComponent(token)}`);
        } catch {
          retry();
        }
        return;
      }
      requestRealtimeTicket(channel)
        .then((ticket) => {
          if (ticket) open(`ticket=${encodeURIComponent(ticket)}`);
          else connectIn(SIGNED_OUT_RETRY_MS);
        })
        .catch(retry);
    };

    connect();

    return () => {
      stopped = true;
      clearTimeout(timer);
      socket?.close(1000, 'Component unmounted');
    };
  }, [channel, url, enabled]);

  return connected;
}
