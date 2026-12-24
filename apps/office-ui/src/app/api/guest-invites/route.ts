import { createGuestInvite, listGuestInvites } from '@/lib/guest-invites-server';

/** The guest invitations of the signed-in person's organization. */

export const dynamic = 'force-dynamic';

export const GET = listGuestInvites;
export const POST = createGuestInvite;
