'use client';

import { useRouter } from 'next/navigation';
import { useCallback, useEffect, useState } from 'react';
import { signInErrorMessage } from '@/lib/sign-in-errors';

const DUMMY_JWT_PAYLOAD =
  'eyJzdWIiOiJkZXYtdXNlciIsInJvbGVzIjpbImFkbWluIiwidGFjdGljaWFuIl0sIm9yZ19pZCI6ImRldi1vcmciLCJlbWFpbCI6ImRldkBhdXRvc3dhcm0ubG9jYWwiLCJuYW1lIjoiRGV2IFVzZXIifQ==';

/** Dev-only header + payload (no signature). Good enough for local work. */
const DUMMY_JWT = `eyJhbGciOiJub25lIiwidHlwIjoiSldUIn0.${DUMMY_JWT_PAYLOAD}.`;

const JANUA_ISSUER_URL = process.env.NEXT_PUBLIC_JANUA_ISSUER_URL ?? '';

/**
 * Where to go after signing in. Read when a button is pressed, not while
 * rendering: useSearchParams() would leave the page out of the server HTML.
 */
function redirectTarget(): string {
  return new URLSearchParams(window.location.search).get('redirect') ?? '/office';
}

export default function LoginPage() {
  const router = useRouter();
  const [failure, setFailure] = useState<string | null>(null);

  // After the first render, for the same reason as redirectTarget().
  useEffect(() => {
    setFailure(signInErrorMessage(new URLSearchParams(window.location.search).get('sso_error')));
  }, []);

  const handleDevLogin = useCallback(() => {
    document.cookie = `janua-session=${DUMMY_JWT}; path=/; max-age=86400; SameSite=Lax`;
    router.push(redirectTarget());
  }, [router]);

  const handleJanuaLogin = useCallback(() => {
    // The server route generates state + PKCE, keeps them in an httpOnly
    // cookie, and redirects to Janua; the callback verifies them.
    window.location.assign(`/api/auth/login?redirect=${encodeURIComponent(redirectTarget())}`);
  }, []);

  const hasJanua = Boolean(JANUA_ISSUER_URL);

  return (
    <main
      data-theme="night"
      className="flex min-h-screen items-center justify-center bg-gray-950 px-4"
    >
      <div className="w-full max-w-sm rounded-2xl border border-gray-800 bg-gray-900 p-8 shadow-xl">
        <div className="mb-8 text-center">
          <h1 className="text-2xl font-bold tracking-tight text-white">Selva Office</h1>
          <p className="mt-1 text-sm text-gray-400">
            {hasJanua ? 'Sign in to continue' : 'Development Login'}
          </p>
        </div>

        {failure && (
          <p role="alert" className="mb-4 rounded-lg bg-red-900 px-3 py-2 text-sm leading-6 text-red-100">
            {failure}
          </p>
        )}

        {hasJanua ? (
          <>
            <button
              type="button"
              onClick={handleJanuaLogin}
              className="w-full rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-medium text-accent-fg transition-colors hover:bg-accent-hover focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:ring-offset-2 focus:ring-offset-gray-900"
            >
              Sign in with Janua
            </button>
            {process.env.NODE_ENV === 'development' && process.env.NEXT_PUBLIC_DEV_AUTH_BYPASS === 'true' && (
              <button
                type="button"
                onClick={handleDevLogin}
                className="mt-3 w-full rounded-lg border border-gray-700 px-4 py-2.5 text-sm font-medium text-gray-400 transition-colors hover:bg-gray-800 hover:text-white focus:outline-none focus:ring-2 focus:ring-gray-500 focus:ring-offset-2 focus:ring-offset-gray-900"
              >
                Dev Login (bypass)
              </button>
            )}
          </>
        ) : (
          <button
            type="button"
            onClick={handleDevLogin}
            className="w-full rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-medium text-accent-fg transition-colors hover:bg-accent-hover focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:ring-offset-2 focus:ring-offset-gray-900"
          >
            Login as Dev User
          </button>
        )}

        <p className="mt-6 text-center text-xs text-gray-400">
          {hasJanua
            ? 'Powered by Janua SSO'
            : 'Set NEXT_PUBLIC_JANUA_ISSUER_URL to enable SSO'}
        </p>
      </div>
    </main>
  );
}
