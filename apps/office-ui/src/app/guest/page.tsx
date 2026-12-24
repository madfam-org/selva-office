'use client';

import { useRouter } from 'next/navigation';
import { FormEvent, useCallback, useEffect, useState, type ReactNode } from 'react';
import { useEarlyInput } from '@/hooks/useEarlyInput';
import { getSessionToken } from '@/lib/api';

const JANUA_URL =
  process.env.NEXT_PUBLIC_JANUA_ISSUER_URL ?? '';
const DEFAULT_ORG = process.env.NEXT_PUBLIC_GUEST_DEFAULT_ORG ?? '';
const GUEST_ENABLED = process.env.NEXT_PUBLIC_GUEST_ACCESS_ENABLED !== 'false';

/**
 * `checking` until the browser has read the invitation from the address and
 * Janua has answered for it. The server HTML is that state: useSearchParams()
 * would leave the form out of it. The form stays closed meanwhile, because
 * submitting it would reload the page without the invitation.
 */
type GuestState =
  | 'checking'
  | 'ready'
  | 'joining'
  | 'no-invitation'
  | 'ended'
  | 'unanswered'
  | 'signed-in'
  | 'visiting';

const BUTTON =
  'retro-btn flex min-h-11 w-full items-center justify-center rounded bg-indigo-600 px-4 py-2 text-center text-sm font-medium text-accent-fg transition-colors hover:bg-accent-hover disabled:opacity-50';

function Panel({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="flex min-h-screen items-center justify-center bg-surface p-4">
      <div className="retro-panel w-full max-w-sm rounded p-8">
        <h1 className="pixel-text mb-4 text-center text-lg leading-snug text-indigo-400">{title}</h1>
        {children}
      </div>
    </div>
  );
}

function Explanation({ alert = false, children }: { alert?: boolean; children: ReactNode }) {
  return (
    <p role={alert ? 'alert' : undefined} className="mb-6 text-center text-sm text-slate-300">
      {children}
    </p>
  );
}

function SignInLink() {
  return (
    <p className="mt-6 text-center">
      <a
        href="/login"
        className="inline-block py-2 text-xs text-slate-400 transition-colors hover:text-indigo-400"
      >
        Have an account? Sign in
      </a>
    </p>
  );
}

/**
 * Who this browser already is, if its session still works. A real sign-in keeps
 * its cookie httpOnly, so joining as a guest could not replace it: the person
 * would come in as themselves and the invitation would be spent.
 */
async function currentVisitor(): Promise<'person' | 'guest' | null> {
  try {
    const resp = await fetch('/api/session', { credentials: 'same-origin' });
    if (!resp.ok) return null;
    return getSessionToken() ? 'guest' : 'person';
  } catch {
    return null;
  }
}

/** Seconds until the visit ends, which is when its cookie should go too. */
function secondsUntil(expiresAt: unknown): number {
  const seconds = Math.floor((Date.parse(String(expiresAt)) - Date.now()) / 1000);
  return Number.isFinite(seconds) && seconds > 0 ? seconds : 3600;
}

export default function GuestPage() {
  const router = useRouter();
  const [inviteToken, setInviteToken] = useState('');
  const [displayName, setDisplayName] = useState('');
  const displayNameRef = useEarlyInput(setDisplayName);
  const [state, setState] = useState<GuestState>('checking');
  const [error, setError] = useState('');
  const [orgName, setOrgName] = useState('');

  const checkInvite = useCallback(async (token: string) => {
    setState('checking');
    const visitor = await currentVisitor();
    if (visitor === 'person') {
      setState('signed-in');
      return;
    }
    try {
      const resp = await fetch(
        `${JANUA_URL}/api/v1/auth/guest/validate/${encodeURIComponent(token)}`,
      );
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      // Janua answers 200 for a bad invitation too, and says so in `valid`.
      const data = await resp.json();
      if (data.valid !== true) {
        // Most links let one guest in, and that guest may open theirs again.
        setState(visitor === 'guest' ? 'visiting' : 'ended');
        return;
      }
      setOrgName(data.org_name ?? '');
      setState('ready');
    } catch {
      setState('unanswered');
    }
  }, []);

  useEffect(() => {
    const token = new URLSearchParams(window.location.search).get('invite') ?? '';
    setInviteToken(token);
    if (token) void checkInvite(token);
    else setState(DEFAULT_ORG ? 'ready' : 'no-invitation');
  }, [checkInvite]);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!displayName.trim()) return;
    setState('joining');
    setError('');

    try {
      const body: Record<string, unknown> = {
        display_name: displayName.trim(),
      };
      if (inviteToken) {
        body.invite_token = inviteToken;
      } else if (DEFAULT_ORG) {
        body.org_id = DEFAULT_ORG;
      }

      const resp = await fetch(`${JANUA_URL}/api/v1/auth/guest`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });

      // The invitation ended between the check and now.
      if (resp.status === 404 || resp.status === 410) {
        setState('ended');
        return;
      }
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);

      const data = await resp.json();
      document.cookie = `janua-session=${data.access_token}; path=/; max-age=${secondsUntil(data.expires_at)}; SameSite=Lax`;
      router.push('/office');
    } catch {
      setState('ready');
      setError('You could not join just now. Wait a moment and try again.');
    }
  };

  if (!GUEST_ENABLED) {
    return (
      <Panel title="Guest access is off">
        <Explanation>This office does not take guests.</Explanation>
        <a href="/login" className={BUTTON}>
          Sign in
        </a>
      </Panel>
    );
  }

  if (state === 'no-invitation') {
    return (
      <Panel title="You need an invitation">
        <Explanation alert>
          Guests come in with an invitation link. Ask someone in the office to send you one.
        </Explanation>
        <SignInLink />
      </Panel>
    );
  }

  if (state === 'ended') {
    return (
      <Panel title="Invitation ended">
        <Explanation alert>
          This link expired, was used up or was revoked. Ask the person who sent it for a new one.
        </Explanation>
        <SignInLink />
      </Panel>
    );
  }

  if (state === 'visiting') {
    return (
      <Panel title="Your visit is still open">
        <Explanation>This link cannot be used again, but you are still a guest here.</Explanation>
        <a href="/office" className={BUTTON}>
          Back to the office
        </a>
      </Panel>
    );
  }

  if (state === 'unanswered') {
    return (
      <Panel title="Join as Guest">
        <Explanation alert>Your invitation could not be checked just now.</Explanation>
        <button type="button" onClick={() => void checkInvite(inviteToken)} className={BUTTON}>
          Try again
        </button>
      </Panel>
    );
  }

  if (state === 'signed-in') {
    return (
      <Panel title="You&apos;re signed in">
        <Explanation>
          You don&apos;t need this invitation, and it has not been used. To come in as a guest, open
          the link in a private window.
        </Explanation>
        <a href="/office" className={BUTTON}>
          Open your office
        </a>
      </Panel>
    );
  }

  return (
    <Panel title="Join as Guest">
      {orgName && (
        <p className="mb-6 text-center text-sm text-slate-300">Invited to {orgName}</p>
      )}

      <form onSubmit={handleSubmit} className="space-y-4">
        <div>
          <label htmlFor="displayName" className="mb-1 block text-xs text-slate-300">
            Display Name
          </label>
          <input
            id="displayName"
            ref={displayNameRef}
            name="displayName"
            type="text"
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
            placeholder="Enter your name"
            maxLength={50}
            required
            autoFocus
            className="w-full rounded border border-slate-600 bg-slate-800 px-3 py-2 text-base text-white focus:border-indigo-500 focus:outline-none sm:text-sm"
          />
        </div>

        {error && (
          <p role="alert" className="text-sm text-red-300">
            {error}
          </p>
        )}

        <button type="submit" disabled={state !== 'ready'} className={BUTTON}>
          {state === 'joining'
            ? 'Joining...'
            : state === 'checking'
              ? 'Checking invitation...'
              : 'Join Office'}
        </button>
      </form>

      <SignInLink />
    </Panel>
  );
}
