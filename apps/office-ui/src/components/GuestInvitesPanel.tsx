'use client';

import { useEffect, useId, useLayoutEffect, useRef, useState, type FC, type FormEvent } from 'react';
import { CloseButton } from '@selva/ui';
import { gameEventBus } from '@/game/PhaserGame';
import { useFocusTrap } from '@/hooks/useFocusTrap';
import type { GuestInvites } from '@/hooks/useGuestInvites';
import { EVENT_CHAT_FOCUS } from '@/lib/constants';
import { formatDateHM } from '@/lib/format-time';
import {
  MAX_LABEL_LENGTH,
  guestInviteLink,
  guestInviteState,
  type CreatedGuestInvite,
  type GuestInvite,
} from '@/lib/guest-invites';

const GUESTS = [
  { value: 1, label: '1 guest' },
  { value: 5, label: 'Up to 5 guests' },
  { value: 20, label: 'Up to 20 guests' },
  { value: 0, label: 'No limit' },
];
const LINK_HOURS = [
  { value: 24, label: '1 day' },
  { value: 168, label: '7 days' },
  { value: 720, label: '30 days' },
];
const VISIT_HOURS = [
  { value: 1, label: '1 hour' },
  { value: 4, label: '4 hours' },
  { value: 8, label: '8 hours' },
  { value: 24, label: '24 hours' },
];

const ENDED: Record<string, string> = {
  revoked: 'Revoked',
  expired: 'Expired',
  'used-up': 'Used up',
};

const FIELD =
  'min-h-11 w-full rounded border border-slate-600 bg-slate-900 px-3 py-2 text-base text-slate-100 focus:border-indigo-500 focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 disabled:opacity-50 sm:min-h-10 sm:text-sm';
const PRIMARY =
  'min-h-11 w-full rounded bg-indigo-600 px-4 py-2 text-sm font-semibold text-accent-fg transition-colors hover:bg-accent-hover disabled:opacity-50';
const QUIET =
  'min-h-11 rounded border border-slate-600 px-3 text-sm text-slate-200 transition-colors hover:bg-slate-800 disabled:opacity-50 sm:min-h-9';

const message = (error: unknown) =>
  error instanceof Error ? error.message : 'Something went wrong. Try again.';

function inviteName(invite: GuestInvite): string {
  return invite.label || `Invitation ${invite.codePrefix}…`;
}

function Choice({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: number;
  options: { value: number; label: string }[];
  onChange: (value: number) => void;
}) {
  const id = useId();
  return (
    <div className="space-y-1.5">
      <label htmlFor={id} className="block text-sm font-medium text-slate-200">
        {label}
      </label>
      <select
        id={id}
        value={value}
        onChange={(event) => onChange(Number(event.target.value))}
        className={FIELD}
      >
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
    </div>
  );
}

function NewInvitation({
  onCreate,
}: {
  onCreate: (wanted: Parameters<GuestInvites['create']>[0]) => Promise<void>;
}) {
  const labelId = useId();
  const [label, setLabel] = useState('');
  const [maxUses, setMaxUses] = useState(1);
  const [linkHours, setLinkHours] = useState(168);
  const [visitHours, setVisitHours] = useState(4);
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState('');

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setSaving(true);
    setProblem('');
    try {
      await onCreate({ label: label.trim(), maxUses, linkHours, visitHours });
    } catch (error) {
      setProblem(message(error));
      setSaving(false);
    }
  };

  return (
    <form onSubmit={submit} className="space-y-4" aria-label="New invitation">
      <div className="space-y-1.5">
        <label htmlFor={labelId} className="block text-sm font-medium text-slate-200">
          Who is it for?
        </label>
        <input
          id={labelId}
          type="text"
          value={label}
          onChange={(event) => setLabel(event.target.value)}
          maxLength={MAX_LABEL_LENGTH}
          autoComplete="off"
          aria-describedby={`${labelId}-help`}
          className={FIELD}
        />
        <p id={`${labelId}-help`} className="text-xs text-slate-400">
          Optional. Helps you tell invitations apart; guests don&apos;t see it.
        </p>
      </div>
      <Choice label="Guests" value={maxUses} options={GUESTS} onChange={setMaxUses} />
      <div className="grid grid-cols-2 gap-3">
        <Choice label="Link works for" value={linkHours} options={LINK_HOURS} onChange={setLinkHours} />
        <Choice label="Each visit lasts" value={visitHours} options={VISIT_HOURS} onChange={setVisitHours} />
      </div>
      {problem && (
        <p role="alert" className="text-sm text-red-300">
          {problem}
        </p>
      )}
      <button type="submit" disabled={saving} className={PRIMARY}>
        {saving ? 'Creating…' : 'Create invitation'}
      </button>
    </form>
  );
}

function NewLink({ invite, onDone }: { invite: CreatedGuestInvite; onDone: () => void }) {
  const linkId = useId();
  const field = useRef<HTMLInputElement>(null);
  const copyButton = useRef<HTMLButtonElement>(null);
  const [note, setNote] = useState('');

  // The submit button unmounts. Move focus before the browser paints the link.
  useLayoutEffect(() => copyButton.current?.focus(), []);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(field.current!.value);
      setNote('Copied. Send it to your guest.');
    } catch {
      field.current!.focus();
      field.current!.select();
      setNote('The browser did not allow copying. The link is selected: copy it from here.');
    }
  };

  return (
    <div className="space-y-3">
      <div className="space-y-1.5">
        <label htmlFor={linkId} className="block text-sm font-medium text-slate-200">
          Link for {invite.label || 'your guest'}
        </label>
        <input
          id={linkId}
          ref={field}
          type="text"
          readOnly
          value={guestInviteLink(window.location.origin, invite.code)}
          onFocus={(event) => event.target.select()}
          className={FIELD}
        />
      </div>
      <button ref={copyButton} type="button" onClick={copy} className={PRIMARY}>
        Copy link
      </button>
      <p role="status" className="text-sm text-slate-300">
        {note || 'Copy it now: it can’t be shown again later.'}
      </p>
      <button type="button" onClick={onDone} className={`${QUIET} w-full`}>
        New invitation
      </button>
    </div>
  );
}

function OpenInvitation({
  invite,
  onRevoke,
}: {
  invite: GuestInvite;
  onRevoke: (id: string) => Promise<void>;
}) {
  const [asking, setAsking] = useState(false);
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState('');
  const keepButton = useRef<HTMLButtonElement>(null);
  const revokeButton = useRef<HTMLButtonElement>(null);
  const name = inviteName(invite);

  useEffect(() => {
    if (asking) keepButton.current?.focus();
  }, [asking]);

  const revoke = async () => {
    setSaving(true);
    setProblem('');
    try {
      await onRevoke(invite.id);
    } catch (error) {
      setProblem(message(error));
      setSaving(false);
    }
  };

  return (
    <li className="space-y-2 py-3">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="break-words text-sm font-medium text-slate-100">{name}</p>
          <p className="mt-0.5 text-xs text-slate-400">
            {invite.maxUses > 0
              ? `${invite.useCount} of ${invite.maxUses} used`
              : `${invite.useCount} used, no limit`}
            {invite.expiresAt ? ` · until ${formatDateHM(invite.expiresAt)}` : ' · no end date'}
            {/* No-break spaces: the length of a visit stays on one line. */}
            {` · ${invite.visitHours}\u00a0h\u00a0visits`}
          </p>
        </div>
        {!asking && (
          <button
            ref={revokeButton}
            type="button"
            onClick={() => setAsking(true)}
            aria-label={`Revoke ${name}`}
            className={`${QUIET} flex-shrink-0`}
          >
            Revoke
          </button>
        )}
      </div>
      {asking && (
        <div role="group" aria-label={`Revoke ${name}?`} className="space-y-2">
          <p className="text-sm text-slate-300">
            The link stops working for good. Guests already inside stay until their visit ends.
          </p>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={revoke}
              disabled={saving}
              className="min-h-11 rounded bg-red-700 px-3 text-sm font-semibold text-solid-fg transition-colors hover:bg-red-800 disabled:opacity-50 sm:min-h-9"
            >
              {saving ? 'Revoking…' : 'Revoke link'}
            </button>
            <button
              ref={keepButton}
              type="button"
              disabled={saving}
              onClick={() => {
                setAsking(false);
                requestAnimationFrame(() => revokeButton.current?.focus());
              }}
              className={QUIET}
            >
              Keep it
            </button>
          </div>
        </div>
      )}
      {problem && (
        <p role="alert" className="text-sm text-red-300">
          {problem}
        </p>
      )}
    </li>
  );
}

interface GuestInvitesPanelProps {
  open: boolean;
  onClose: () => void;
  guests: GuestInvites;
}

/** Create, copy and revoke the links that let a guest into the office. */
export const GuestInvitesPanel: FC<GuestInvitesPanelProps> = ({ open, onClose, guests }) => {
  const { invites, problem, refresh, create, revoke } = guests;
  // Kept while the panel is closed: the link cannot be read a second time.
  const [created, setCreated] = useState<CreatedGuestInvite | null>(null);
  const [visible, setVisible] = useState(false);
  const [said, setSaid] = useState('');
  const listHeading = useRef<HTMLHeadingElement>(null);
  const trapRef = useFocusTrap<HTMLElement>(open);

  useEffect(() => {
    if (!open) {
      setVisible(false);
      return;
    }
    setSaid('');
    void refresh();
    const frame = requestAnimationFrame(() => setVisible(true));
    // The office's keys move the avatar; here they write and pick options.
    gameEventBus.emit(EVENT_CHAT_FOCUS, true);
    return () => {
      cancelAnimationFrame(frame);
      gameEventBus.emit(EVENT_CHAT_FOCUS, false);
    };
  }, [open, refresh]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  const openInvites = invites.filter((invite) => guestInviteState(invite) === 'open');
  const endedInvites = invites.filter((invite) => guestInviteState(invite) !== 'open');

  const handleRevoke = async (id: string) => {
    const revoked = invites.find((invite) => invite.id === id);
    await revoke(id);
    if (created?.id === id) setCreated(null);
    setSaid(revoked ? `${inviteName(revoked)} revoked.` : 'Invitation revoked.');
    // The button that had the focus left with its row.
    listHeading.current?.focus();
  };

  return (
    <aside
      ref={trapRef}
      className={`fixed right-0 top-0 z-modal h-full w-full transform transition-transform duration-200 ease-out motion-reduce:transition-none sm:w-96 ${
        visible ? 'translate-x-0' : 'translate-x-full'
      }`}
      role="dialog"
      aria-modal="true"
      aria-labelledby="guest-invites-title"
    >
      <div className="pixel-border-accent flex h-full flex-col bg-slate-900">
        <div className="flex items-center justify-between border-b border-slate-700 px-4 py-2">
          <h2
            id="guest-invites-title"
            className="pixel-text text-[10px] uppercase tracking-wider text-indigo-400"
          >
            Invite guests
          </h2>
          <CloseButton
            onClick={onClose}
            label="Close guest invitations"
            shortcut="ESC"
            className="touch-target"
          />
        </div>

        <div className="flex-1 overflow-y-auto px-4 pb-8 pt-4">
          <p className="mb-5 text-sm text-slate-300">
            Whoever has the link can come in, see who is here and join the chat. Guests can&apos;t
            give work to agents or approve anything.
          </p>

          {created ? (
            <NewLink key={created.id} invite={created} onDone={() => setCreated(null)} />
          ) : (
            <NewInvitation onCreate={async (wanted) => setCreated(await create(wanted))} />
          )}

          <section aria-labelledby="guest-invites-open" className="mt-8">
            <h3
              id="guest-invites-open"
              ref={listHeading}
              tabIndex={-1}
              className="text-sm font-semibold text-slate-100 focus:outline-none"
            >
              Open invitations
            </h3>
            <p role="status" className="sr-only">
              {said}
            </p>
            {problem && (
              <div role="alert" className="mt-2 space-y-2">
                <p className="text-sm text-red-300">{problem}</p>
                <button type="button" onClick={() => void refresh()} className={QUIET}>
                  Try again
                </button>
              </div>
            )}
            {openInvites.length > 0 ? (
              <ul className="mt-1 divide-y divide-slate-700">
                {openInvites.map((invite) => (
                  <OpenInvitation key={invite.id} invite={invite} onRevoke={handleRevoke} />
                ))}
              </ul>
            ) : (
              !problem && (
                <p className="mt-2 text-sm text-slate-400">
                  No open invitations. Create one to let a guest in.
                </p>
              )
            )}
          </section>

          {endedInvites.length > 0 && (
            <details className="mt-6">
              <summary className="min-h-11 cursor-pointer content-center text-sm text-slate-300 hover:text-slate-100 sm:min-h-0">
                Ended ({endedInvites.length})
              </summary>
              <ul className="mt-1 divide-y divide-slate-700">
                {endedInvites.map((invite) => (
                  <li key={invite.id} className="flex items-baseline justify-between gap-3 py-2">
                    <span className="min-w-0 break-words text-sm text-slate-300">
                      {inviteName(invite)}
                    </span>
                    <span className="flex-shrink-0 text-xs text-slate-400">
                      {ENDED[guestInviteState(invite)]}
                    </span>
                  </li>
                ))}
              </ul>
            </details>
          )}
        </div>
      </div>
    </aside>
  );
};
