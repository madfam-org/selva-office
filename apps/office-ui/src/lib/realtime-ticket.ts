import type { WireRealtimeTicketRequest, WireRealtimeTicketResponse } from '@selva/shared-types';
import { apiFetch } from './api';

/** What a live connection is for. The server accepts a ticket on its own channel only. */
export type RealtimeChannel = WireRealtimeTicketRequest['channel'];

/**
 * A ticket that opens one live connection, once, within seconds of asking.
 *
 * The session of a Janua sign-in is an httpOnly cookie, so a page cannot present
 * it to a WebSocket. It asks for a ticket through the REST proxy instead, which
 * attaches the session on the server.
 *
 * Null when nobody is signed in. Throws when the server cannot answer.
 */
export async function requestRealtimeTicket(channel: RealtimeChannel): Promise<string | null> {
  const body: WireRealtimeTicketRequest = { channel };
  const response = await apiFetch('/api/v1/realtime/tickets', {
    method: 'POST',
    body: JSON.stringify(body),
  });
  if (response.status === 401) return null;
  if (!response.ok) throw new Error(`No ticket for a live connection (${response.status})`);
  return ((await response.json()) as WireRealtimeTicketResponse).ticket;
}
