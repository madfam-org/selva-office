'use client';

import { useRef, useState, type FC } from 'react';

import { ActionButton, Confirm, Notice } from './controls';
import { PostContent, StatusChip } from './PostContent';
import { readPost } from './post';
import { EMPTY_DRAFT, ScheduleForm, type ScheduleDraft } from './ScheduleForm';
import { countPosts, RUN_WINDOW_DAYS, UpcomingRunList, useCron } from './ScheduleTiming';
import type { Schedule, ScheduleCreate } from './types';
import type { SchedulesState } from '@/hooks/useSchedules';
import { useSessionSubject } from '@/hooks/useSessionSubject';
import { useToast } from '@/hooks/useToast';
import { formatUtc } from '@/lib/format-time';

function who(subject: string | null, me: string | null): string {
  if (!subject) return 'someone unknown';
  if (subject === me) return 'you';
  return `${me ? 'another administrator' : 'administrator'} (${subject})`;
}

const GROUPS: { title: string; holds: (schedule: Schedule) => boolean }[] = [
  { title: 'Waiting for approval', holds: (s) => s.hitl_status === 'pending' },
  { title: 'Approved', holds: (s) => s.hitl_status === 'approved' },
  { title: 'Denied', holds: (s) => !['pending', 'approved'].includes(s.hitl_status) },
];

type Ask = 'approve' | 'cancel';

const ScheduleCard: FC<{
  schedule: Schedule;
  me: string | null;
  now: Date;
  onDecide: SchedulesState['decide'];
  onCancel: SchedulesState['cancel'];
  /** Called after a change that moves or removes this card, which held the focus. */
  onMoved: () => void;
}> = ({ schedule, me, now, onDecide, onCancel, onMoved }) => {
  const { addToast } = useToast();
  const [ask, setAsk] = useState<Ask | null>(null);
  const [busy, setBusy] = useState(false);
  const askedFrom = useRef<Ask | null>(null);
  const { words, runs, problem } = useCron(schedule.cron_expr, now);

  const { platform } = readPost(schedule.payload);
  const name = schedule.description || `${platform} post`;
  const approved = schedule.hitl_status === 'approved';
  const pending = schedule.hitl_status === 'pending';

  const run = async (action: () => Promise<void>, done: string, failed: string) => {
    setBusy(true);
    try {
      await action();
      addToast(done, 'success');
      onMoved();
    } catch (err) {
      addToast(`${failed}: ${err instanceof Error ? err.message : 'the request failed'}`, 'error');
      setBusy(false);
      setAsk(null);
    }
  };

  const back = () => {
    askedFrom.current = ask;
    setAsk(null);
  };
  /** Returns the focus to the button that opened the question. */
  const focusAfter = (which: Ask) => (button: HTMLButtonElement | null) => {
    if (button && askedFrom.current === which) {
      askedFrom.current = null;
      button.focus();
    }
  };

  return (
    <li className="retro-panel space-y-4 p-4">
      <div className="space-y-1">
        <div className="flex items-start justify-between gap-3">
          <h4 className="min-w-0 text-base font-semibold leading-6 text-ink [overflow-wrap:anywhere]">
            {name}
          </h4>
          {pending && <StatusChip tone="waiting">Waiting</StatusChip>}
          {approved && schedule.enabled && <StatusChip tone="on">Running</StatusChip>}
          {approved && !schedule.enabled && <StatusChip tone="off">Switched off</StatusChip>}
          {!pending && !approved && <StatusChip tone="off">Denied</StatusChip>}
        </div>
        <p className="text-sm leading-6 text-ink">
          {words ?? `Selva cannot read when it repeats: ${problem}.`}{' '}
          <code className="whitespace-nowrap font-mono text-[13px] text-slate-300">
            {schedule.cron_expr}
          </code>
        </p>
      </div>

      <PostContent payload={schedule.payload} />

      {(pending || (approved && schedule.enabled)) && (
        <UpcomingRunList expression={schedule.cron_expr} from={now} />
      )}

      <div className="space-y-0.5 text-[13px] leading-5 text-slate-300 [overflow-wrap:anywhere]">
        <p>
          Created {formatUtc(schedule.created_at)} by {who(schedule.user_id, me)}.
        </p>
        {!pending && (
          <p>
            {approved ? 'Approved' : 'Denied'}{' '}
            {schedule.hitl_decided_at && `${formatUtc(schedule.hitl_decided_at)} `}
            by {who(schedule.hitl_decided_by, me)}.
          </p>
        )}
        {schedule.last_run_at && <p>Last run {formatUtc(schedule.last_run_at)}.</p>}
      </div>

      {ask === 'approve' && (
        <Confirm
          question="Approve every run?"
          kind="approve"
          confirmLabel={busy ? 'Approving…' : 'Approve every run'}
          backLabel="Back"
          busy={busy}
          onBack={back}
          onConfirm={() =>
            void run(
              () => onDecide(schedule.id, 'approved'),
              'Schedule approved',
              'Not approved',
            )
          }
        >
          Selva will post this without asking again
          {runs ? `, up to ${countPosts(runs.count)} in the next ${RUN_WINDOW_DAYS} days` : ''}. You
          can deny or cancel it at any time.
        </Confirm>
      )}
      {ask === 'cancel' && (
        <Confirm
          question="Cancel this schedule for good?"
          kind="danger"
          confirmLabel={busy ? 'Cancelling…' : 'Cancel schedule'}
          backLabel="Keep it"
          busy={busy}
          onBack={back}
          onConfirm={() =>
            void run(() => onCancel(schedule.id), 'Schedule cancelled', 'Not cancelled')
          }
        >
          This deletes the schedule and stops any post it has queued and not sent.
        </Confirm>
      )}
      {!ask && (
        <div className="flex flex-wrap gap-4 p-1">
          {!approved && (
            <ActionButton
              ref={focusAfter('approve')}
              kind="approve"
              disabled={busy}
              onClick={() => setAsk('approve')}
            >
              Approve
            </ActionButton>
          )}
          {(pending || approved) && (
            <ActionButton
              kind={pending ? 'danger' : 'quiet'}
              disabled={busy}
              onClick={() =>
                void run(
                  () => onDecide(schedule.id, 'denied'),
                  approved ? 'Schedule denied. Its unsent posts are stopped too.' : 'Schedule denied',
                  'Not denied',
                )
              }
            >
              Deny
            </ActionButton>
          )}
          <ActionButton
            ref={focusAfter('cancel')}
            kind="quiet"
            disabled={busy}
            onClick={() => setAsk('cancel')}
          >
            Cancel schedule
          </ActionButton>
        </div>
      )}
    </li>
  );
};

/** Recurring posts: approved once, then sent by the worker every time they are due. */
export const RecurringSchedules: FC<SchedulesState> = ({
  schedules,
  access,
  error,
  now,
  refresh,
  create,
  decide,
  cancel,
}) => {
  const { addToast } = useToast();
  const me = useSessionSubject();
  const [formOpen, setFormOpen] = useState(false);
  const [draft, setDraft] = useState<ScheduleDraft>(EMPTY_DRAFT);
  const introRef = useRef<HTMLDivElement>(null);
  const focusIntro = () => introRef.current?.focus();

  if (access === 'checking') {
    return (
      <div role="status" aria-label="Loading schedules" className="max-w-3xl space-y-4">
        {[0, 1].map((i) => (
          <div key={i} className="h-40 bg-slate-800 motion-safe:animate-pulse" />
        ))}
      </div>
    );
  }
  if (access === 'member') {
    return (
      <Notice>
        Only administrators of your organization can see and manage recurring posts. Ask one of them
        if a post should repeat.
      </Notice>
    );
  }

  const failure = error && (
    <Notice
      action={
        <ActionButton kind="quiet" onClick={() => void refresh()}>
          Try again
        </ActionButton>
      }
    >
      The schedules could not be loaded: {error}
      {schedules.length > 0 && '. This list may be out of date'}.
    </Notice>
  );
  if (access === 'unknown') return failure;

  const submit = async (body: ScheduleCreate) => {
    await create(body);
    addToast('Schedule created. It waits for approval.', 'success');
    setDraft(EMPTY_DRAFT);
    setFormOpen(false);
    focusIntro();
  };

  return (
    <div className="max-w-3xl space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div
          ref={introRef}
          tabIndex={-1}
          className="min-w-0 max-w-[60ch] flex-1 basis-72 text-sm leading-6 text-ink outline-none"
        >
          One approval covers every run. Posts go out from accounts that Selva shares between
          organizations, not from an account of your own. To change a schedule, cancel it and create
          another.
        </div>
        {!formOpen && (
          <ActionButton kind="primary" onClick={() => setFormOpen(true)}>
            New schedule
          </ActionButton>
        )}
      </div>

      {failure}

      {formOpen && (
        <ScheduleForm
          draft={draft}
          onChange={setDraft}
          onSubmit={submit}
          onClose={() => {
            setFormOpen(false);
            focusIntro();
          }}
          now={now}
        />
      )}

      {schedules.length === 0 && !formOpen && !error && (
        <p className="max-w-[60ch] text-sm leading-6 text-slate-300">
          No recurring posts yet. Create a schedule and approve it once; Selva then posts every time
          it is due.
        </p>
      )}

      {GROUPS.map(({ title, holds }) => {
        const group = schedules.filter(holds);
        if (group.length === 0) return null;
        return (
          <section key={title} aria-label={title} className="space-y-3">
            <h3 className="text-sm font-semibold text-ink">
              {title} ({group.length})
            </h3>
            <ul className="space-y-5">
              {group.map((schedule) => (
                <ScheduleCard
                  key={schedule.id}
                  schedule={schedule}
                  me={me}
                  now={now}
                  onDecide={decide}
                  onCancel={cancel}
                  onMoved={focusIntro}
                />
              ))}
            </ul>
          </section>
        );
      })}
    </div>
  );
};
