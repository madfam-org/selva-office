'use client';

import type { RefObject } from 'react';
import Link from 'next/link';
import { VERDICTS, type Verdict } from '@/lib/evals';
import { VERDICT_LABEL, VERDICT_TEXT, VerdictMark } from './verdict';

export type RulingPhase = 'open' | 'saving' | 'ruled' | 'unsaved';

const NOTE_MAX = 2000;

export function RulingBar({
  phase,
  note,
  noteOpen,
  noteRef,
  error,
  errorAction,
  hasNext,
  resultHref,
  onRule,
  onNote,
  onToggleNote,
  onNext,
  onChange,
  onRetry,
}: {
  phase: RulingPhase;
  note: string;
  noteOpen: boolean;
  noteRef: RefObject<HTMLTextAreaElement | null>;
  error: string | null;
  errorAction: 'retry' | 'dismiss';
  hasNext: boolean;
  resultHref: string;
  onRule: (verdict: Verdict) => void;
  onNote: (value: string) => void;
  onToggleNote: () => void;
  onNext: () => void;
  onChange: () => void;
  onRetry: () => void;
}) {
  const button =
    'pressable flex min-h-[3.25rem] flex-1 items-center justify-center gap-1.5 whitespace-nowrap bg-slate-800 px-1 font-mono text-sm font-bold pixel-border hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-50 sm:gap-2.5 sm:px-3 sm:text-base';

  return (
    <div className="border-t-2 border-black bg-slate-900 px-4 pb-[max(0.875rem,env(safe-area-inset-bottom))] pt-3 sm:px-6">
      {error && (
        <p role="alert" className="mb-3 text-sm text-amber-200">
          {error}{' '}
          <button
            type="button"
            onClick={onRetry}
            className="text-link font-semibold text-white underline underline-offset-2"
          >
            {errorAction === 'retry' ? 'Try again' : 'Dismiss'}
          </button>
        </p>
      )}

      {phase === 'ruled' || phase === 'unsaved' ? (
        <div className="flex flex-wrap items-center gap-4">
          {hasNext ? (
            <button
              type="button"
              onClick={onNext}
              className="pressable flex min-h-[3.25rem] flex-1 items-center justify-center gap-2.5 bg-indigo-700 px-4 text-base font-bold text-white pixel-border-accent hover:bg-indigo-600 sm:flex-none sm:px-8"
            >
              Next case
              <kbd className="hidden border border-indigo-300/60 px-1.5 font-mono text-xs font-normal text-indigo-100 sm:inline">
                Enter
              </kbd>
            </button>
          ) : (
            <Link
              href={resultHref}
              className="pressable flex min-h-[3.25rem] flex-1 items-center justify-center bg-indigo-700 px-4 text-base font-bold text-white pixel-border-accent hover:bg-indigo-600 sm:flex-none sm:px-8"
            >
              Every case is ruled. See the result
            </Link>
          )}
          {phase === 'ruled' && (
            <button
              type="button"
              onClick={onChange}
              className="text-link min-h-[2.75rem] px-1 text-sm text-slate-200 underline underline-offset-2 hover:text-white"
            >
              Change this ruling
              <kbd className="ml-2 hidden border border-slate-500 px-1.5 font-mono text-xs text-slate-300 sm:inline">
                U
              </kbd>
            </button>
          )}
        </div>
      ) : (
        <>
          <div className="mb-2.5 flex items-baseline justify-between gap-4">
            <p id="ruling-question" className="text-sm font-semibold text-slate-100">
              Does this artefact test the claim?
            </p>
            <button
              type="button"
              onClick={onToggleNote}
              aria-expanded={noteOpen}
              className="text-link shrink-0 text-sm text-slate-200 underline underline-offset-2 hover:text-white"
            >
              {noteOpen ? 'Hide the note' : note ? 'Edit the note' : 'Add a note'}
              <kbd className="ml-2 hidden border border-slate-500 px-1.5 font-mono text-xs text-slate-300 sm:inline">
                N
              </kbd>
            </button>
          </div>
          {noteOpen && (
            <div className="mb-3">
              <label htmlFor="ruling-note" className="sr-only">
                Note saved with the ruling
              </label>
              <textarea
                id="ruling-note"
                ref={noteRef}
                value={note}
                maxLength={NOTE_MAX}
                rows={2}
                onChange={(event) => onNote(event.target.value)}
                placeholder="Why, in a sentence. Saved with the ruling."
                className="w-full resize-y border border-slate-500 bg-slate-950 px-3 py-2 text-sm text-slate-100 placeholder:text-slate-400"
              />
            </div>
          )}
          <div role="group" aria-labelledby="ruling-question" className="flex gap-4 px-1 pb-1">
            {VERDICTS.map((verdict, index) => (
              <button
                key={verdict}
                type="button"
                disabled={phase === 'saving'}
                onClick={() => onRule(verdict)}
                className={`${button} ${VERDICT_TEXT[verdict]}`}
              >
                <kbd className="hidden border border-slate-500 px-1.5 font-mono text-xs font-normal text-slate-300 sm:inline">
                  {index + 1}
                </kbd>
                <VerdictMark verdict={verdict} size={14} />
                {VERDICT_LABEL[verdict]}
              </button>
            ))}
          </div>
          {phase === 'saving' && (
            <p role="status" className="mt-2 text-sm text-slate-300">
              Saving the ruling…
            </p>
          )}
        </>
      )}
    </div>
  );
}
