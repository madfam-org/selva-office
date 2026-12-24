'use client';

import { useId, useState, type FC, type FormEvent, type ReactNode } from 'react';

import { ActionButton } from './controls';
import { UpcomingRunList, useCron } from './ScheduleTiming';
import type { ScheduleCreate } from './types';
import { describeCron, parseCron } from '@/lib/cron';

type Platform = 'bluesky' | 'mastodon' | 'reddit';

export interface ScheduleDraft {
  description: string;
  platform: Platform;
  account: string;
  instance: string;
  subreddit: string;
  title: string;
  text: string;
  cron: string;
}

export const EMPTY_DRAFT: ScheduleDraft = {
  description: '',
  platform: 'bluesky',
  account: '',
  instance: 'mastodon.social',
  subreddit: '',
  title: '',
  text: '',
  cron: '',
};

// The platform's own limit less the disclosure line Selva adds. The API takes a
// longer text, and the worker then refuses every run.
const TEXT_LIMITS: Record<Platform, number> = { bluesky: 255, mastodon: 418, reddit: 39_900 };
const TITLE_LIMIT = 300;

const EXAMPLES = ['0 15 * * MON', '0 15 * * MON-FRI', '0 15 1 * *'];

type Errors = Partial<Record<keyof ScheduleDraft, string>>;

/** Characters as the platforms count them: an emoji is one, not two. */
function lengthOf(text: string): number {
  return [...text].length;
}

function validate(draft: ScheduleDraft, cronProblem: string | null): Errors {
  const errors: Errors = {};
  const limit = TEXT_LIMITS[draft.platform];
  if (draft.platform === 'mastodon' && !draft.instance.trim()) {
    errors.instance = 'Write the server, such as mastodon.social.';
  }
  if (draft.platform === 'reddit') {
    if (!draft.subreddit.trim()) errors.subreddit = 'Write the subreddit to post in.';
    if (!draft.title.trim()) errors.title = 'Write the title of the post.';
    else if (lengthOf(draft.title) > TITLE_LIMIT) {
      errors.title = `Shorten the title to ${TITLE_LIMIT} characters.`;
    }
  }
  if (!draft.text.trim()) errors.text = 'Write the text of the post.';
  else if (lengthOf(draft.text) > limit) {
    errors.text = `Shorten the text to ${limit.toLocaleString('en-GB')} characters.`;
  }
  if (!draft.cron.trim()) errors.cron = 'Say when it repeats.';
  else if (cronProblem) errors.cron = `Selva cannot read this: ${cronProblem}.`;
  return errors;
}

function toRequest(draft: ScheduleDraft): ScheduleCreate {
  const text = draft.text.trim();
  const account = draft.account.trim() ? { persona_id: draft.account.trim() } : {};
  const posts: Record<Platform, Record<string, unknown>> = {
    bluesky: { text, ...account },
    mastodon: { instance: draft.instance.trim(), status: text, ...account },
    reddit: {
      subreddit: draft.subreddit.trim().replace(/^\/?r\//, ''),
      title: draft.title.trim(),
      body: text,
    },
  };
  return {
    cron_expr: draft.cron.trim(),
    action: 'social_post',
    payload: { platform: draft.platform, ...posts[draft.platform] },
    description: draft.description.trim() || null,
  };
}

const CONTROL =
  'min-h-11 w-full border border-slate-400 bg-slate-900 px-3 py-2 text-base leading-6 text-ink md:min-h-10 md:text-sm';

const Field: FC<{
  id: string;
  label: string;
  hint?: ReactNode;
  error?: string;
  children: (props: {
    id: string;
    className: string;
    'aria-describedby': string | undefined;
    'aria-invalid': boolean;
  }) => ReactNode;
}> = ({ id, label, hint, error, children }) => {
  const describedBy = [hint && `${id}-hint`, error && `${id}-error`].filter(Boolean).join(' ');
  return (
    <div className="space-y-1.5">
      <label htmlFor={id} className="block text-sm font-semibold text-ink">
        {label}
      </label>
      {children({
        id,
        className: CONTROL,
        'aria-describedby': describedBy || undefined,
        'aria-invalid': Boolean(error),
      })}
      {hint && (
        <p id={`${id}-hint`} className="text-[13px] leading-5 text-slate-300">
          {hint}
        </p>
      )}
      {error && (
        <p id={`${id}-error`} className="bg-red-900 px-2 py-1 text-[13px] leading-5 text-red-100">
          {error}
        </p>
      )}
    </div>
  );
};

export const ScheduleForm: FC<{
  draft: ScheduleDraft;
  onChange: (draft: ScheduleDraft) => void;
  onSubmit: (body: ScheduleCreate) => Promise<void>;
  onClose: () => void;
  now: Date;
}> = ({ draft, onChange, onSubmit, onClose, now }) => {
  const formId = useId();
  const [errors, setErrors] = useState<Errors>({});
  const [refusal, setRefusal] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const { words, problem } = useCron(draft.cron, now);
  const limit = TEXT_LIMITS[draft.platform];

  const idOf = (field: keyof ScheduleDraft) => `${formId}-${field}`;
  const set = (field: keyof ScheduleDraft, value: string) => {
    onChange({ ...draft, [field]: value });
    setErrors((current) => ({ ...current, [field]: undefined }));
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const found = validate(draft, problem);
    setErrors(found);
    setRefusal(null);
    // In the order of the form, so focus lands on the first one.
    const order: (keyof ScheduleDraft)[] = ['instance', 'subreddit', 'title', 'text', 'cron'];
    const first = order.find((field) => found[field]);
    if (first) {
      document.getElementById(idOf(first))?.focus();
      return;
    }
    setSaving(true);
    try {
      await onSubmit(toRequest(draft));
    } catch (err) {
      setRefusal(err instanceof Error ? err.message : 'The request failed');
      setSaving(false);
    }
  };

  return (
    <form
      noValidate
      onSubmit={(event) => void submit(event)}
      onKeyDown={(event) => {
        if (event.key !== 'Escape') return;
        event.stopPropagation(); // Escape also closes the whole dashboard
        onClose();
      }}
      aria-labelledby={`${formId}-heading`}
      className="retro-panel max-w-3xl space-y-5 p-4"
    >
      <h3 id={`${formId}-heading`} className="text-base font-semibold text-ink">
        New schedule
      </h3>

      <Field id={idOf('description')} label="Name (optional)" hint="Only your administrators see it.">
        {(control) => (
          <input
            {...control}
            autoFocus
            maxLength={200}
            value={draft.description}
            onChange={(e) => set('description', e.target.value)}
          />
        )}
      </Field>

      <div className="grid gap-5 sm:grid-cols-2">
        <Field id={idOf('platform')} label="Platform">
          {(control) => (
            <select
              {...control}
              value={draft.platform}
              onChange={(e) => {
                setErrors({});
                onChange({ ...draft, platform: e.target.value as Platform });
              }}
            >
              <option value="bluesky">Bluesky</option>
              <option value="mastodon">Mastodon</option>
              <option value="reddit">Reddit</option>
            </select>
          )}
        </Field>
        {draft.platform === 'reddit' ? (
          <Field
            id={idOf('subreddit')}
            label="Subreddit"
            hint="Posts go out from Selva's one Reddit account."
            error={errors.subreddit}
          >
            {(control) => (
              <input
                {...control}
                autoCapitalize="none"
                value={draft.subreddit}
                onChange={(e) => set('subreddit', e.target.value)}
              />
            )}
          </Field>
        ) : (
          <Field
            id={idOf('account')}
            label="Account (optional)"
            hint="Its name in Selva. Empty means “default”."
          >
            {(control) => (
              <input
                {...control}
                maxLength={64}
                autoCapitalize="none"
                value={draft.account}
                onChange={(e) => set('account', e.target.value)}
              />
            )}
          </Field>
        )}
      </div>

      {draft.platform === 'mastodon' && (
        <Field id={idOf('instance')} label="Server" error={errors.instance}>
          {(control) => (
            <input
              {...control}
              autoCapitalize="none"
              value={draft.instance}
              onChange={(e) => set('instance', e.target.value)}
            />
          )}
        </Field>
      )}
      {draft.platform === 'reddit' && (
        <Field id={idOf('title')} label="Title" error={errors.title}>
          {(control) => (
            <input
              {...control}
              value={draft.title}
              onChange={(e) => set('title', e.target.value)}
            />
          )}
        </Field>
      )}

      <Field
        id={idOf('text')}
        label="Text"
        hint={`${lengthOf(draft.text).toLocaleString('en-GB')} of ${limit.toLocaleString('en-GB')} characters. Every run posts this same text.`}
        error={errors.text}
      >
        {(control) => (
          <textarea
            {...control}
            rows={5}
            value={draft.text}
            onChange={(e) => set('text', e.target.value)}
          />
        )}
      </Field>

      <div className="space-y-2">
        <Field
          id={idOf('cron')}
          label="Repeats (cron, in UTC)"
          hint="Five fields: minute, hour, day of the month, month, day of the week."
          error={errors.cron}
        >
          {(control) => (
            <input
              {...control}
              className={`${control.className} font-mono`}
              maxLength={100}
              autoCapitalize="none"
              autoComplete="off"
              spellCheck={false}
              value={draft.cron}
              onChange={(e) => set('cron', e.target.value)}
            />
          )}
        </Field>
        <div className="flex flex-wrap gap-2" role="group" aria-label="Examples">
          {EXAMPLES.map((example) => (
            <button
              key={example}
              type="button"
              onClick={() => set('cron', example)}
              className="min-h-11 border border-slate-400 px-3 py-1 text-[13px] leading-5 text-ink hover:bg-slate-700 md:min-h-8"
            >
              {describeCron(parseCron(example))}
            </button>
          ))}
        </div>
        <div aria-live="polite">
          {words && (
            <div className="space-y-1 bg-slate-900 px-3 py-2.5">
              <p className="text-sm font-semibold leading-6 text-ink">{words}</p>
              <UpcomingRunList expression={draft.cron} from={now} />
            </div>
          )}
        </div>
      </div>

      {refusal && (
        <p role="alert" className="bg-red-900 px-3 py-2 text-sm leading-6 text-red-100">
          The schedule was not created: {refusal}
        </p>
      )}

      <div className="flex flex-wrap items-center gap-3">
        <ActionButton kind="primary" type="submit" disabled={saving}>
          {saving ? 'Creating…' : 'Create schedule'}
        </ActionButton>
        <ActionButton kind="quiet" disabled={saving} onClick={onClose}>
          Close
        </ActionButton>
        <p className="text-[13px] leading-5 text-slate-300">It posts nothing until it is approved.</p>
      </div>
    </form>
  );
};
