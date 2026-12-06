'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { fetchRuns, type EvalRun, type RunStatus } from '@/lib/evals';
import { EvalsBar } from '@/components/evals/EvalsBar';

type RunState = RunStatus | 'incomplete';

const STATUS: Record<RunState, { label: string; tone: string }> = {
  judging: { label: 'Being judged', tone: 'text-indigo-200 border-indigo-400/50 bg-indigo-950' },
  needs_review: { label: 'Needs you', tone: 'text-amber-300 border-amber-500/50 bg-amber-950/50' },
  complete: { label: 'Complete', tone: 'text-emerald-300 border-emerald-500/50 bg-emerald-950/50' },
  incomplete: {
    label: 'Stopped early',
    tone: 'text-amber-300 border-amber-500/50 bg-amber-950/50',
  },
};

/**
 * A finished run that left cases unjudged is not complete: nothing judged is
 * never shown as a pass.
 */
function runState(run: EvalRun): RunState {
  return run.status === 'complete' && run.cases_not_judged > 0 ? 'incomplete' : run.status;
}

function formatDate(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
}

export default function EvalRunsPage() {
  const [runs, setRuns] = useState<EvalRun[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchRuns()
      .then((loaded) => {
        if (!cancelled) setRuns(loaded);
      })
      .catch((err: unknown) => {
        if (!cancelled)
          setError(err instanceof Error ? err.message : 'The runs could not be loaded.');
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <>
      <EvalsBar />
      <main className="mx-auto w-full max-w-5xl flex-1 px-4 py-6 sm:px-6">
        <h1 className="font-mono text-xl font-bold uppercase tracking-widest text-indigo-400">
          Evals
        </h1>
        <p className="mt-1 max-w-[70ch] text-sm leading-relaxed text-slate-300">
          Each run sends stored answers to two judges. Where they disagree, and on a sample of where
          they agree, the case comes to you.
        </p>

        {error && (
          <p role="alert" className="mt-6 text-sm text-red-200">
            The runs could not be loaded: {error}
          </p>
        )}

        {!runs && !error && (
          <div aria-hidden="true" className="mt-6 space-y-3">
            {[0, 1, 2].map((row) => (
              <div key={row} className="h-20 bg-slate-800" />
            ))}
          </div>
        )}

        {runs && runs.length === 0 && (
          <div className="mt-6 max-w-xl bg-slate-800 px-5 py-4 pixel-border">
            <p className="text-lg font-semibold text-white">No run has been judged yet.</p>
            <p className="mt-1.5 text-sm leading-relaxed text-slate-200">
              A run appears here when a judge item of the autopilot starts. Its cases arrive as the
              judges answer.
            </p>
          </div>
        )}

        {runs && runs.length > 0 && (
          <ul className="mt-6 space-y-5 px-1">
            {runs.map((run) => {
              const state = runState(run);
              const status = STATUS[state];
              const id = encodeURIComponent(run.id);
              const owed = run.needs_ruling;
              return (
                <li key={run.id} className="bg-slate-800 px-5 py-4 pixel-border">
                  <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
                    <h2 className="min-w-0 break-words font-mono text-base font-bold text-white">
                      {run.label}
                    </h2>
                    <span
                      className={`border px-2 py-0.5 font-mono text-xs font-bold ${status.tone}`}
                    >
                      {status.label}
                    </span>
                  </div>
                  <p className="mt-2 font-mono text-xs tabular-nums text-slate-200">
                    {run.cases_judged} of {run.cases_total} judged
                    {run.cases_not_judged > 0 && `, ${run.cases_not_judged} not judged`}
                    <span aria-hidden="true"> · </span>
                    {run.ruled} of {run.ruled + owed} ruled
                    <span aria-hidden="true"> · </span>
                    started {formatDate(run.created_at)}
                  </p>
                  <div className="mt-3 flex flex-wrap gap-x-6 gap-y-1">
                    <Link
                      href={`/evals/${id}/review`}
                      className="text-link inline-flex min-h-[2.75rem] items-center font-semibold text-white underline underline-offset-2"
                    >
                      {owed > 0
                        ? `Review ${owed} ${owed === 1 ? 'case' : 'cases'}`
                        : 'Open the review'}
                    </Link>
                    {run.status === 'complete' && (
                      <Link
                        href={`/evals/${id}/result`}
                        className="text-link inline-flex min-h-[2.75rem] items-center font-semibold text-white underline underline-offset-2"
                      >
                        See the result
                      </Link>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </main>
    </>
  );
}
