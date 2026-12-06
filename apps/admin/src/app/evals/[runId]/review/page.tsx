'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { useParams, useRouter, useSearchParams } from 'next/navigation';
import {
  EvalApiError,
  dropPending,
  fetchCase,
  fetchQueue,
  flattenQueue,
  keepPending,
  nextOpenCase,
  pendingCaseIds,
  pendingFor,
  postRuling,
  type EvalCase,
  type EvalQueue,
  type RulingInput,
  type Verdict,
  VERDICTS,
} from '@/lib/evals';
import { Artefact } from '@/components/evals/Artefact';
import { Bench } from '@/components/evals/Bench';
import { EvalsBar, RuledMeter } from '@/components/evals/EvalsBar';
import { QueueRail, caseHref } from '@/components/evals/QueueRail';
import { RulingBar, type RulingPhase } from '@/components/evals/RulingBar';

const POLL_MS = 30_000;

const KEYS: Array<[string, string]> = [
  ['1  2  3', 'Rule: tests it, partly, does not'],
  ['Enter', 'Open the next open case'],
  ['J  K', 'Move down and up the queue'],
  ['N', 'Write a note'],
  ['U', 'Change a ruling you made'],
  ['?', 'Show or hide this list'],
];

function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return target.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName);
}

function isActionTarget(target: EventTarget | null): boolean {
  return target instanceof HTMLElement && ['A', 'BUTTON'].includes(target.tagName);
}

function markRuled(queue: EvalQueue, caseId: string, verdict: Verdict): EvalQueue {
  let newlyRuled = 0;
  const groups = queue.groups.map((group) => ({
    ...group,
    cases: group.cases.map((item) => {
      if (item.id !== caseId) return item;
      if (item.state === 'open') newlyRuled = 1;
      return { ...item, state: 'ruled' as const, ruling: verdict };
    }),
  }));
  return {
    groups,
    run: {
      ...queue.run,
      ruled: queue.run.ruled + newlyRuled,
      needs_ruling: Math.max(queue.run.needs_ruling - newlyRuled, 0),
    },
  };
}

function QueueSkeleton() {
  return (
    <div aria-hidden="true" className="space-y-3 p-4">
      {[0, 1, 2, 3, 4, 5].map((row) => (
        <div key={row} className="h-11 bg-slate-800" />
      ))}
    </div>
  );
}

function CaseSkeleton() {
  return (
    <div aria-hidden="true" className="space-y-4 p-4 sm:p-6">
      <div className="h-8 w-3/4 bg-slate-800" />
      <div className="grid gap-3 lg:grid-cols-3">
        <div className="h-28 bg-slate-800" />
        <div className="h-28 bg-slate-800" />
        <div className="h-28 bg-slate-800" />
      </div>
      <div className="h-64 bg-slate-800" />
    </div>
  );
}

export default function EvalReviewPage() {
  const { runId } = useParams<{ runId: string }>();
  const searchParams = useSearchParams();
  const router = useRouter();
  const caseId = searchParams.get('case');

  const [queue, setQueue] = useState<EvalQueue | null>(null);
  const [queueError, setQueueError] = useState<string | null>(null);
  const [current, setCurrent] = useState<EvalCase | null>(null);
  const [caseError, setCaseError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saveRefused, setSaveRefused] = useState(false);
  const [changing, setChanging] = useState(false);
  const [justRuled, setJustRuled] = useState(false);
  const [note, setNote] = useState('');
  const [noteOpen, setNoteOpen] = useState(false);
  const [readToEnd, setReadToEnd] = useState(false);
  const [jump, setJump] = useState<{ line: number; tick: number } | null>(null);
  const [showKeys, setShowKeys] = useState(false);
  const [unsavedIds, setUnsavedIds] = useState<ReadonlySet<string>>(new Set());
  const noteRef = useRef<HTMLTextAreaElement | null>(null);
  const benchRef = useRef<HTMLDivElement | null>(null);

  const resultHref = `/evals/${encodeURIComponent(runId)}/result`;
  const reviewHref = `/evals/${encodeURIComponent(runId)}/review`;

  const loadQueue = useCallback(async () => {
    try {
      setQueue(await fetchQueue(runId));
      setQueueError(null);
    } catch (err) {
      setQueueError(err instanceof Error ? err.message : 'The queue could not be loaded.');
    }
  }, [runId]);

  useEffect(() => {
    void loadQueue();
    setUnsavedIds(new Set(pendingCaseIds(runId)));
  }, [loadQueue, runId]);

  const judging = queue?.run.status === 'judging';
  useEffect(() => {
    if (!judging) return undefined;
    const timer = window.setInterval(() => void loadQueue(), POLL_MS);
    return () => window.clearInterval(timer);
  }, [judging, loadQueue]);

  useEffect(() => {
    setCurrent(null);
    setCaseError(null);
    setSaveError(null);
    setChanging(false);
    setJustRuled(false);
    setNote('');
    setNoteOpen(false);
    setReadToEnd(false);
    setJump(null);
    if (!caseId) return undefined;
    let cancelled = false;
    fetchCase(runId, caseId)
      .then((loaded) => {
        if (cancelled) return;
        setCurrent(loaded);
        setNote(loaded.ruling?.note ?? pendingFor(runId, caseId)?.note ?? '');
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setCaseError(err instanceof Error ? err.message : 'The case could not be loaded.');
      });
    return () => {
      cancelled = true;
    };
  }, [runId, caseId]);

  const unsaved = caseId && unsavedIds.has(caseId) ? pendingFor(runId, caseId) : null;

  const save = useCallback(
    async (input: RulingInput) => {
      if (!caseId) return;
      setSaving(true);
      setSaveError(null);
      setSaveRefused(false);
      try {
        const updated = await postRuling(runId, caseId, input);
        dropPending(runId, caseId);
        setUnsavedIds(new Set(pendingCaseIds(runId)));
        setCurrent(updated);
        setChanging(false);
        setJustRuled(true);
        setQueue((previous) => (previous ? markRuled(previous, caseId, input.verdict) : previous));
      } catch (err) {
        const refused = err instanceof EvalApiError && err.status >= 400 && err.status < 500;
        if (refused) {
          setSaveRefused(true);
          setSaveError(`The ruling was not accepted: ${err.message}.`);
        } else {
          keepPending(runId, caseId, input);
          setUnsavedIds(new Set(pendingCaseIds(runId)));
          setSaveError(
            'The ruling could not be sent. It is kept on this device and nothing is lost.',
          );
        }
      } finally {
        setSaving(false);
      }
    },
    [runId, caseId],
  );

  // Where the page itself scrolls (phones), a ruling made deep in the artefact
  // would unfold the seats off screen: bring the bench back into view.
  useEffect(() => {
    if (justRuled) benchRef.current?.scrollIntoView?.({ block: 'start' });
  }, [justRuled]);

  const canRule = current !== null && !saving && (current.ruling === null || changing);

  const rule = useCallback(
    (verdict: Verdict) => {
      if (!canRule) return;
      void save({ verdict, note: note.trim() || null, opened_full: readToEnd });
    },
    [canRule, note, readToEnd, save],
  );

  const retry = useCallback(() => {
    if (unsaved) void save(unsaved);
    else setSaveError(null);
  }, [unsaved, save]);

  useEffect(() => {
    window.addEventListener('online', retry);
    return () => window.removeEventListener('online', retry);
  }, [retry]);

  const next = useMemo(() => (queue ? nextOpenCase(queue, caseId) : null), [queue, caseId]);

  const goNext = useCallback(() => {
    if (next) router.push(caseHref(runId, next.id));
    else if (queue && flattenQueue(queue).length > 0) router.push(resultHref);
  }, [next, queue, router, runId, resultHref]);

  const move = useCallback(
    (step: 1 | -1) => {
      if (!queue) return;
      const all = flattenQueue(queue);
      if (all.length === 0) return;
      const index = caseId ? all.findIndex((item) => item.id === caseId) : -1;
      const target = all[Math.min(Math.max(index + step, 0), all.length - 1)];
      if (target && target.id !== caseId) router.push(caseHref(runId, target.id));
    },
    [queue, caseId, router, runId],
  );

  // The listener is subscribed once and always calls the handler of the latest
  // render, so a key pressed right after a case loads is never judged against
  // the state of the render before it.
  const onKeyRef = useRef<(event: KeyboardEvent) => void>(() => undefined);
  onKeyRef.current = function onKey(event: KeyboardEvent) {
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    if (event.key === 'Escape') {
      setShowKeys(false);
      if (isTypingTarget(event.target)) (event.target as HTMLElement).blur();
      return;
    }
    if (isTypingTarget(event.target)) return;
    const key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
    if (key === '1' || key === '2' || key === '3') {
      const verdict = VERDICTS[Number(key) - 1];
      if (verdict && canRule) {
        event.preventDefault();
        rule(verdict);
      }
    } else if (key === 'Enter') {
      if (isActionTarget(event.target)) return;
      if (!current || current.ruling || unsaved) {
        event.preventDefault();
        goNext();
      }
    } else if (key === 'j') {
      move(1);
    } else if (key === 'k') {
      move(-1);
    } else if (key === 'n') {
      if (canRule) {
        event.preventDefault();
        setNoteOpen(true);
        window.setTimeout(() => noteRef.current?.focus(), 0);
      }
    } else if (key === 'u') {
      if (current?.ruling) setChanging(true);
    } else if (key === '?') {
      setShowKeys((shown) => !shown);
    }
  };

  useEffect(() => {
    const listener = (event: KeyboardEvent) => onKeyRef.current(event);
    window.addEventListener('keydown', listener);
    return () => window.removeEventListener('keydown', listener);
  }, []);

  const total = queue ? flattenQueue(queue).length : 0;
  const ruled = queue ? flattenQueue(queue).filter((item) => item.state === 'ruled').length : 0;
  const phase: RulingPhase = saving
    ? 'saving'
    : current?.ruling && !changing
      ? 'ruled'
      : unsaved && !changing
        ? 'unsaved'
        : 'open';

  return (
    <>
      <EvalsBar
        title="Review"
        label={queue?.run.label}
        back={caseId ? { href: reviewHref, label: 'Queue' } : { href: '/evals', label: 'Evals' }}
      >
        {queue && (
          <>
            <p className="whitespace-nowrap font-mono text-xs tabular-nums text-indigo-100">
              {ruled} of {total} ruled
            </p>
            <RuledMeter ruled={ruled} total={total} />
          </>
        )}
        <button
          type="button"
          onClick={() => setShowKeys((shown) => !shown)}
          aria-expanded={showKeys}
          className="hidden min-h-[2rem] border border-indigo-300/60 px-2 font-mono text-xs text-indigo-100 hover:bg-indigo-900 lg:block"
        >
          Keys
        </button>
      </EvalsBar>

      <main className="flex min-h-0 flex-1 flex-col lg:h-[calc(100dvh-3.5rem)] lg:flex-none">
        {showKeys && (
          <dl className="grid shrink-0 gap-x-8 gap-y-1.5 border-b-2 border-black bg-slate-800 px-6 py-3 text-sm sm:grid-cols-2 lg:grid-cols-3">
            {KEYS.map(([keys, what]) => (
              <div key={keys} className="flex gap-3">
                <dt className="w-16 shrink-0 font-mono text-indigo-200">{keys}</dt>
                <dd className="text-slate-200">{what}</dd>
              </div>
            ))}
          </dl>
        )}

        {judging && queue && (
          <p
            role="status"
            className="shrink-0 bg-slate-800 px-4 py-2 text-sm text-slate-100 sm:px-6"
          >
            Still being judged: {queue.run.cases_judged} of {queue.run.cases_total} cases. The queue
            grows as verdicts arrive.
          </p>
        )}

        <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
          <aside
            className={`scroll-area min-h-0 flex-1 border-black bg-slate-950/50 lg:block lg:w-72 lg:flex-none lg:overflow-y-auto lg:border-r-2 ${
              caseId ? 'hidden' : 'block'
            }`}
          >
            {queueError ? (
              <div role="alert" className="p-4 text-sm text-red-200">
                <p>The queue could not be loaded: {queueError}</p>
                <button
                  type="button"
                  onClick={() => void loadQueue()}
                  className="text-link mt-2 font-semibold text-white underline underline-offset-2"
                >
                  Try again
                </button>
              </div>
            ) : !queue ? (
              <QueueSkeleton />
            ) : total === 0 ? (
              <div className="p-4 text-sm leading-relaxed text-slate-200">
                <p className="font-semibold text-white">Nothing here needs you.</p>
                <p className="mt-1">
                  {judging
                    ? 'No case has come out of judging yet.'
                    : 'The judges agreed on every case and no audit sample was drawn.'}
                </p>
                {!judging && (
                  <Link
                    href={resultHref}
                    className="text-link mt-3 inline-block font-semibold text-white underline underline-offset-2"
                  >
                    See the result
                  </Link>
                )}
              </div>
            ) : (
              <QueueRail queue={queue} runId={runId} selectedId={caseId} unsavedIds={unsavedIds} />
            )}
          </aside>

          <section
            aria-label="Open case"
            className={`min-h-0 min-w-0 flex-1 flex-col lg:flex ${caseId ? 'flex' : 'hidden'}`}
          >
            {!caseId ? (
              <div className="m-auto max-w-md p-8 text-center">
                <p className="text-lg font-semibold text-white">
                  {total === 0
                    ? 'No case is open.'
                    : ruled === total
                      ? 'Every case is ruled.'
                      : `${total - ruled} ${total - ruled === 1 ? 'case is' : 'cases are'} waiting for you.`}
                </p>
                <p className="mt-2 text-sm leading-relaxed text-slate-300">
                  Each case shows a claim, the artefact written for it and two verdicts. You say
                  whether the artefact tests the claim. Names stay hidden until you do.
                </p>
                {next ? (
                  <button
                    type="button"
                    onClick={goNext}
                    className="pressable mt-5 min-h-[3rem] bg-indigo-700 px-6 font-bold text-white pixel-border-accent hover:bg-indigo-600"
                  >
                    Open the first open case
                  </button>
                ) : (
                  total > 0 && (
                    <Link
                      href={resultHref}
                      className="pressable mt-5 inline-flex min-h-[3rem] items-center bg-indigo-700 px-6 font-bold text-white pixel-border-accent hover:bg-indigo-600"
                    >
                      See the result
                    </Link>
                  )
                )}
              </div>
            ) : caseError ? (
              <div role="alert" className="p-6 text-sm text-red-200">
                <p>This case could not be loaded: {caseError}</p>
                <Link
                  href={reviewHref}
                  className="text-link mt-2 inline-block font-semibold text-white underline underline-offset-2"
                >
                  Back to the queue
                </Link>
              </div>
            ) : !current ? (
              <CaseSkeleton />
            ) : (
              <>
                <div
                  ref={benchRef}
                  className="scroll-area shrink-0 space-y-3 px-4 pb-4 pt-4 sm:px-6 lg:max-h-[46%] lg:overflow-y-auto"
                >
                  <div>
                    <h2 className="max-w-[52ch] text-xl font-semibold leading-snug text-slate-50 [text-wrap:balance] sm:text-2xl">
                      {current.property.statement}
                    </h2>
                    <p className="mt-1.5 font-mono text-xs text-slate-300">
                      Case {current.position.index} of {current.position.of}
                      <span aria-hidden="true"> · </span>
                      {current.group === 'disagree' ? 'the judges disagree' : 'audit sample'}
                    </p>
                  </div>
                  <Bench
                    opinions={current.opinions}
                    ruling={current.ruling}
                    reveal={current.reveal}
                    unsaved={unsaved}
                    justRuled={justRuled}
                    onJump={(line) => setJump({ line, tick: Date.now() })}
                  />
                </div>
                <Artefact
                  text={current.artefact.text}
                  kindLabel={current.artefact.kind_label}
                  opinions={current.opinions}
                  jump={jump}
                  onReadToEnd={() => setReadToEnd(true)}
                />
                <div className="sticky bottom-0 shrink-0 lg:static">
                  <RulingBar
                    phase={phase}
                    note={note}
                    noteOpen={noteOpen}
                    noteRef={noteRef}
                    error={saveError}
                    errorAction={saveRefused ? 'dismiss' : 'retry'}
                    hasNext={next !== null}
                    resultHref={resultHref}
                    onRule={rule}
                    onNote={setNote}
                    onToggleNote={() => setNoteOpen((open) => !open)}
                    onNext={goNext}
                    onChange={() => setChanging(true)}
                    onRetry={retry}
                  />
                </div>
              </>
            )}
          </section>
        </div>
      </main>
    </>
  );
}
