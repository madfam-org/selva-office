'use client';

import { useState, type FC } from 'react';

import { ActionButton, Notice } from './controls';
import { PostContent, StatusChip, type Tone } from './PostContent';
import type { HitlDecision, ScheduledActionRow } from './types';
import type { AdminAccess } from '@/hooks/useSchedules';
import { useToast } from '@/hooks/useToast';
import { formatUtc, formatYourTime } from '@/lib/format-time';

/** Whether a queued post still needs a person's decision. */
export function isWaiting(action: ScheduledActionRow): boolean {
  return action.hitl_status === 'pending' && action.status === 'pending';
}

function statusOf(action: ScheduledActionRow): [Tone, string] {
  if (isWaiting(action)) return ['waiting', 'Waiting for approval'];
  if (action.status === 'completed') return ['on', 'Sent'];
  if (action.hitl_status === 'denied') return ['off', 'Denied'];
  if (action.status === 'failed') return ['failed', 'Failed'];
  if (action.status === 'in_flight') return ['on', 'Sending'];
  if (action.hitl_status === 'approved') return ['on', 'Approved, queued'];
  return ['off', 'Not approved'];
}

const PostCard: FC<{
  action: ScheduledActionRow;
  canDecide: boolean;
  onDecide: (actionId: string, decision: HitlDecision) => Promise<void>;
}> = ({ action, canDecide, onDecide }) => {
  const { addToast } = useToast();
  const [busy, setBusy] = useState(false);
  const waiting = isWaiting(action);
  const [tone, label] = statusOf(action);
  const due = new Date(action.scheduled_for);
  const yours = formatYourTime(due);

  const decide = async (decision: HitlDecision) => {
    setBusy(true);
    try {
      await onDecide(action.id, decision);
      addToast(decision === 'approved' ? 'Post approved' : 'Post denied', 'success');
    } catch (err) {
      const reason = err instanceof Error ? err.message : 'the request failed';
      addToast(`Not ${decision}: ${reason}`, 'error');
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className="retro-panel space-y-3 p-4">
      <div className="flex flex-wrap items-start justify-between gap-x-3 gap-y-2">
        <p className="text-sm font-semibold leading-6 text-ink">
          <time dateTime={action.scheduled_for}>{formatUtc(due)}</time>
          {yours && (
            <span className="whitespace-nowrap font-normal text-slate-300"> ({yours})</span>
          )}
        </p>
        <StatusChip tone={tone}>{label}</StatusChip>
      </div>

      <PostContent payload={action.payload} personaId={action.persona_id} />

      {(Boolean(action.payload.sku_key) || Boolean(action.payload.materialized_from_schedule)) && (
        <p className="text-[13px] leading-5 text-slate-300 [overflow-wrap:anywhere]">
          {action.payload.materialized_from_schedule
            ? 'From a recurring schedule.'
            : `Campaign for ${String(action.payload.sku_key)}.`}
        </p>
      )}
      {action.last_error && (
        <p className="text-[13px] leading-5 text-ink [overflow-wrap:anywhere]">
          Last problem: {action.last_error}
        </p>
      )}
      {waiting && due.getTime() <= Date.now() && (
        <p className="text-[13px] leading-5 text-ink">
          Its time has passed, so Selva sends it as soon as it is approved.
        </p>
      )}
      {waiting && canDecide && (
        <div className="flex flex-wrap gap-4 p-1">
          <ActionButton kind="approve" disabled={busy} onClick={() => void decide('approved')}>
            Approve
          </ActionButton>
          <ActionButton kind="danger" disabled={busy} onClick={() => void decide('denied')}>
            Deny
          </ActionButton>
        </div>
      )}
    </li>
  );
};

/** One-off and campaign posts: each is approved on its own. */
export const ScheduledPosts: FC<{
  actions: ScheduledActionRow[];
  loading: boolean;
  error: string | null;
  access: AdminAccess;
  onDecide: (actionId: string, decision: HitlDecision) => Promise<void>;
  onRetry: () => void;
}> = ({ actions, loading, error, access, onDecide, onRetry }) => {
  const retry = (
    <ActionButton kind="quiet" onClick={onRetry}>
      Try again
    </ActionButton>
  );
  const waiting = actions.filter(isWaiting);
  const groups = [
    { title: 'Waiting for approval', posts: waiting },
    { title: 'Queued and past', posts: actions.filter((action) => !isWaiting(action)) },
  ];

  return (
    <div className="max-w-3xl space-y-6">
      {error && (
        <Notice action={retry}>
          The scheduled posts could not be loaded: {error}
          {actions.length > 0 && '. This list may be out of date'}.
        </Notice>
      )}
      {waiting.length > 0 && access === 'member' && (
        <Notice>These posts wait for an administrator of your organization to approve them.</Notice>
      )}
      {waiting.length > 0 && access === 'unknown' && (
        <Notice action={retry}>Selva could not check whether you can approve posts.</Notice>
      )}

      {loading && (
        <p role="status" className="text-sm leading-6 text-slate-300">
          Loading scheduled posts…
        </p>
      )}
      {!loading && !error && actions.length === 0 && (
        <p className="text-sm leading-6 text-slate-300">
          No scheduled posts yet. Schedule one from Handoff &amp; Feedback.
        </p>
      )}

      {groups.map(({ title, posts }) =>
        posts.length === 0 ? null : (
          <section key={title} aria-label={title} className="space-y-3">
            <h3 className="text-sm font-semibold text-ink">
              {title} ({posts.length})
            </h3>
            <ul className="space-y-5">
              {posts.map((action) => (
                <PostCard
                  key={action.id}
                  action={action}
                  canDecide={access === 'admin'}
                  onDecide={onDecide}
                />
              ))}
            </ul>
          </section>
        ),
      )}
    </div>
  );
};
