import { useMemo, type FC } from 'react';

import { CronError, describeCron, parseCron, upcomingRuns } from '@/lib/cron';
import { formatUtc, formatYourTime } from '@/lib/format-time';

export const RUN_WINDOW_DAYS = 30;
/** The posting tools send at most one post per account, server or subreddit in this time. */
const SEND_EVERY_MINUTES = 30;

function read(expression: string, from: Date) {
  try {
    const cron = parseCron(expression);
    return {
      words: describeCron(cron),
      runs: upcomingRuns(cron, from, { days: RUN_WINDOW_DAYS }),
      problem: null,
    };
  } catch (err) {
    if (!(err instanceof CronError)) throw err;
    return { words: null, runs: null, problem: err.message };
  }
}

/** A cron expression in words, with the runs it leads to. */
export function useCron(expression: string, from: Date) {
  return useMemo(() => read(expression, from), [expression, from]);
}

export function countPosts(count: number): string {
  return `${count.toLocaleString('en-GB')} ${count === 1 ? 'post' : 'posts'}`;
}

/** The next runs of a schedule that is, or would be, approved. */
export const UpcomingRunList: FC<{ expression: string; from: Date; timeZone?: string }> = ({
  expression,
  from,
  timeZone,
}) => {
  const { runs } = useCron(expression, from);
  if (!runs) return null;
  if (runs.next.length === 0) {
    return <p className="text-[13px] leading-5 text-ink">No date ever matches, so it never runs.</p>;
  }
  const tooClose = runs.closestMinutes !== null && runs.closestMinutes < SEND_EVERY_MINUTES;
  return (
    <div className="space-y-1 text-[13px] leading-5">
      <p className="text-slate-300">
        Up to {countPosts(runs.count)} in the next {RUN_WINDOW_DAYS} days. Next runs:
      </p>
      <ol className="space-y-0.5">
        {runs.next.map((run) => {
          const yours = formatYourTime(run, timeZone);
          return (
            <li key={run.getTime()} className="tabular-nums text-ink">
              <time dateTime={run.toISOString()}>{formatUtc(run)}</time>
              {yours && <span className="whitespace-nowrap text-slate-300"> ({yours})</span>}
            </li>
          );
        })}
      </ol>
      {tooClose && (
        <p className="text-ink">
          Some runs are less than {SEND_EVERY_MINUTES} minutes apart. Selva sends at most one post
          every {SEND_EVERY_MINUTES} minutes to the same place, so posts would pile up.
        </p>
      )}
    </div>
  );
};
