import Link from 'next/link';
import type { EvalQueue, GroupKey } from '@/lib/evals';
import { VerdictChip } from './verdict';

export const GROUP_LABEL: Record<GroupKey, string> = {
  disagree: 'Judges disagree',
  audit: 'Audit sample',
};

const GROUP_HELP: Record<GroupKey, string> = {
  disagree: 'The two judges gave different verdicts.',
  audit: 'The judges agree. You check a sample of these.',
};

export function caseHref(runId: string, caseId: string): string {
  return `/evals/${encodeURIComponent(runId)}/review?case=${encodeURIComponent(caseId)}`;
}

export function QueueRail({
  queue,
  runId,
  selectedId,
  unsavedIds,
}: {
  queue: EvalQueue;
  runId: string;
  selectedId: string | null;
  unsavedIds: ReadonlySet<string>;
}) {
  return (
    <nav aria-label="Cases to rule on" className="flex flex-col gap-5 py-4">
      {queue.groups.map((group) => {
        const open = group.cases.filter((c) => c.state === 'open').length;
        return (
          <section key={group.key} aria-labelledby={`queue-${group.key}`}>
            <div className="flex items-baseline justify-between gap-3 px-4">
              <h2
                id={`queue-${group.key}`}
                className="font-mono text-xs font-bold uppercase tracking-wider text-slate-200"
              >
                {GROUP_LABEL[group.key]}
              </h2>
              <p className="font-mono text-xs tabular-nums text-slate-400">
                {open} open of {group.cases.length}
              </p>
            </div>
            <p className="mt-1 px-4 text-xs text-slate-400">{GROUP_HELP[group.key]}</p>
            {group.cases.length === 0 ? (
              <p className="mt-3 px-4 text-sm text-slate-400">No case in this group.</p>
            ) : (
              <ul className="mt-2">
                {group.cases.map((item) => {
                  const selected = item.id === selectedId;
                  return (
                    <li key={item.id}>
                      <Link
                        href={caseHref(runId, item.id)}
                        aria-current={selected ? 'true' : undefined}
                        className={`flex min-h-[3.25rem] items-center justify-between gap-3 px-4 py-2 ${
                          selected
                            ? 'bg-indigo-900/70 text-white'
                            : 'text-slate-200 hover:bg-slate-800'
                        }`}
                      >
                        <span className="min-w-0">
                          <span className="block truncate text-sm font-semibold">
                            {item.property_title}
                          </span>
                          <span
                            className={`block truncate text-xs ${
                              selected ? 'text-indigo-200' : 'text-slate-400'
                            }`}
                          >
                            {item.kind_label}
                          </span>
                        </span>
                        {unsavedIds.has(item.id) ? (
                          <span className="shrink-0 border border-amber-500/50 bg-amber-950/50 px-1.5 py-0.5 font-mono text-[11px] font-bold text-amber-300">
                            not saved
                          </span>
                        ) : item.ruling ? (
                          <VerdictChip verdict={item.ruling} size="sm" />
                        ) : (
                          <span
                            className={`shrink-0 font-mono text-xs ${
                              selected ? 'text-indigo-200' : 'text-slate-400'
                            }`}
                          >
                            open
                          </span>
                        )}
                      </Link>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>
        );
      })}
    </nav>
  );
}
