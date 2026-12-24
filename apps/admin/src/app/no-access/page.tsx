import type { Metadata } from 'next';
import { cookies } from 'next/headers';
import { redirect as redirectTo } from 'next/navigation';
import { ADMIN_SESSION_COOKIE, safeRedirectPath } from '@/lib/janua-config';
import { switchAccountUrl } from '@/lib/switch-account';
import { checkAdminSession } from '@/lib/verify-session';

export const metadata: Metadata = { title: 'No access | Selva Admin' };

/**
 * What a signed-in person without the admin role sees. The middleware serves
 * it with status 403 in place of the page they asked for (`?redirect=`).
 */
export default async function NoAccessPage({
  searchParams,
}: {
  searchParams: Promise<{ redirect?: string | string[] }>;
}) {
  const { redirect } = await searchParams;
  const target = safeRedirectPath(Array.isArray(redirect) ? redirect[0] : redirect);

  const session = await checkAdminSession((await cookies()).get(ADMIN_SESSION_COOKIE)?.value);
  if (session.status === 'ok') {
    redirectTo(target);
  }
  const email =
    session.status === 'forbidden' && typeof session.claims.email === 'string'
      ? session.claims.email
      : '';

  return (
    <main className="flex min-h-screen items-center justify-center bg-gray-950 px-4">
      <div className="w-full max-w-sm rounded-2xl border border-gray-800 bg-gray-900 p-8 text-center shadow-xl">
        <h1 className="text-balance text-2xl font-bold tracking-tight text-white">
          This account can&rsquo;t open Selva Admin
        </h1>
        <p className="mt-3 text-sm text-gray-400">
          {email ? (
            <>
              You&rsquo;re signed in as{' '}
              <strong className="font-medium text-gray-200 [overflow-wrap:anywhere]">{email}</strong>,
              which isn&rsquo;t a Selva administrator.
            </>
          ) : (
            <>The account you&rsquo;re signed in with isn&rsquo;t a Selva administrator.</>
          )}
        </p>

        <a
          href={switchAccountUrl(target)}
          className="mt-6 flex w-full items-center justify-center rounded-lg bg-blue-600 px-4 py-2.5 text-sm font-medium text-white transition-colors hover:bg-blue-500 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 focus-visible:ring-offset-2 focus-visible:ring-offset-gray-900"
        >
          Use another account
        </a>

        <p className="mt-6 text-xs text-gray-400">
          If this account should have access, ask a Selva administrator.
        </p>
      </div>
    </main>
  );
}
