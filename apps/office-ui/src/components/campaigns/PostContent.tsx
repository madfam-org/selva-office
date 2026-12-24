import type { FC, ReactNode } from 'react';

import { readPost, type PostSummary } from './post';

export type Tone = 'waiting' | 'on' | 'off' | 'failed';

// Solid grounds with their own text colour: legible in the day and night themes.
const TONES: Record<Tone, string> = {
  waiting: 'bg-amber-900 text-amber-100',
  on: 'bg-emerald-900 text-emerald-100',
  off: 'bg-stone-700 text-stone-100',
  failed: 'bg-red-900 text-red-100',
};

export const StatusChip: FC<{ tone: Tone; children: ReactNode }> = ({ tone, children }) => (
  <span className={`shrink-0 px-2 py-1 font-mono text-[11px] leading-none ${TONES[tone]}`}>
    {children}
  </span>
);

/** Everything a person needs to read before approving: where the post goes and what it says. */
export const PostContent: FC<{
  payload: Record<string, unknown>;
  personaId?: string | null;
}> = ({ payload, personaId }) => {
  const post: PostSummary = readPost(payload, personaId);
  return (
    <div className="space-y-2">
      <dl className="flex flex-wrap gap-x-6 gap-y-1 text-[13px] leading-5">
        {[{ label: 'Platform', value: post.platform }, ...post.details].map(({ label, value }) => (
          <div key={label} className="flex min-w-0 gap-2">
            <dt className="shrink-0 text-slate-300">{label}</dt>
            <dd className="min-w-0 text-ink [overflow-wrap:anywhere]">{value}</dd>
          </div>
        ))}
      </dl>
      {post.text && (
        <div
          role="region"
          aria-label="Post text"
          tabIndex={0}
          className="max-h-96 overflow-y-auto bg-slate-900 px-3 py-2.5"
        >
          <p className="max-w-[70ch] whitespace-pre-wrap text-sm leading-6 text-ink [overflow-wrap:anywhere]">
            {post.text}
          </p>
        </div>
      )}
      {post.missing.length > 0 && (
        <p className="text-[13px] leading-5 text-ink">
          Selva cannot send this post. It lacks {post.missing.join(', ')}.
        </p>
      )}
      {post.addition && post.missing.length === 0 && (
        <p className="text-[13px] leading-5 text-slate-300">Selva adds {post.addition}.</p>
      )}
    </div>
  );
};
