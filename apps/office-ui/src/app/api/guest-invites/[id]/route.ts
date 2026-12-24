import type { NextRequest } from 'next/server';
import { revokeGuestInvite } from '@/lib/guest-invites-server';

export const dynamic = 'force-dynamic';

type RouteContext = { params: Promise<{ id: string }> };

export async function DELETE(request: NextRequest, context: RouteContext): Promise<Response> {
  const { id } = await context.params;
  return revokeGuestInvite(request, id);
}
