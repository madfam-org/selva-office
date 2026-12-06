'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import {
  EvalApiError,
  fetchResult,
  type EvalResult,
  type Verdict,
  type VerdictCounts,
  VERDICTS,
} from '@/lib/evals';
import { EvalsBar } from '@/components/evals/EvalsBar';
import { VERDICT_LABEL, VERDICT_TEXT, VerdictMark } from '@/components/evals/verdict';

const BAR: Record<Verdict, string> = {
  tests: 'bg-emerald-400',
  partly: 'bg-amber-400',
  does_not: 'bg-red-400',
};

function share(part: number, whole: number): string {
  return whole > 0 ? `${Math.round((part / whole) * 100)}%` : 'none judged';
}

function VerdictBar({ counts }: { counts: VerdictCounts }) {
  if (counts.judged === 0) {
    return <p className="font-mono text-xs text-amber-200">Nothing judged: no result to show.</p>;
  }
  return (
    <div
      role="img"
      aria-label={VERDICTS.map((v) => `${VERDICT_LABEL[v]}: ${counts[v]} of ${counts.judged}`).join(
        ', ',
      )}
      className="flex h-3 w-full bg-slate-700"
    >
      {VERDICTS.map((verdict) =>
        counts[verdict] > 0 ? (
          <div
            key={verdict}
            className={`${BAR[verdict]} border-r-2 border-slate-900 last:border-r-0`}
            style={{ width: `${(counts[verdict] / counts.judged) * 100}%` }}
          />
        ) : null,
      )}
    </div>
  );
}

function CountCells({ counts }: { counts: VerdictCounts }) {
  return (
    <>
      {VERDICTS.map((verdict) => (
        <td
          key={verdict}
          className="whitespace-nowrap px-3 py-2.5 text-right font-mono tabular-nums"
        >
          <span className={VERDICT_TEXT[verdict]}>{counts[verdict]}</span>
          <span className="text-slate-400"> of {counts.judged}</span>
        </td>
      ))}
    </>
  );
}

/** One row of the result on a phone: the label, the share, the bar and the three counts. */
function PhoneRow({
  label,
  counts,
  strong,
}: {
  label: string;
  counts: VerdictCounts;
  strong?: boolean;
}) {
  return (
    <div className="border-t border-slate-800 py-3">
      <div className="flex items-baseline justify-between gap-3">
        <p className={`font-mono text-sm ${strong ? 'font-bold text-white' : 'text-slate-200'}`}>
          {label}
        </p>
        <p className="font-mono text-sm tabular-nums text-slate-100">
          {share(counts.tests, counts.judged)} tests it
        </p>
      </div>
      <div className="mt-2">
        <VerdictBar counts={counts} />
      </div>
      <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 font-mono text-xs tabular-nums">
        {VERDICTS.map((verdict) => (
          <li key={verdict} className={`inline-flex items-center gap-1.5 ${VERDICT_TEXT[verdict]}`}>
            <VerdictMark verdict={verdict} size={10} />
            {counts[verdict]} {VERDICT_LABEL[verdict].toLowerCase()}
          </li>
        ))}
        <li className="text-slate-300">of {counts.judged}</li>
      </ul>
    </div>
  );
}

export default function EvalResultPage() {
  const { runId } = useParams<{ runId: string }>();
  const [result, setResult] = useState<EvalResult | null>(null);
  const [owed, setOwed] = useState<number | null>(null);
  const [stillJudging, setStillJudging] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const reviewHref = `/evals/${encodeURIComponent(runId)}/review`;

  useEffect(() => {
    let cancelled = false;
    fetchResult(runId)
      .then((loaded) => {
        if (!cancelled) setResult(loaded);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        if (err instanceof EvalApiError && err.status === 409) {
          setOwed(err.needsRuling ?? 0);
          setStillJudging(/judging/i.test(err.message));
        } else {
          setError(err instanceof Error ? err.message : 'The result could not be loaded.');
        }
      });
    return () => {
      cancelled = true;
    };
  }, [runId]);

  const th =
    'px-3 py-2 text-left font-mono text-xs font-bold uppercase tracking-wider text-slate-300';
  const notJudged = result ? result.models.reduce((sum, m) => sum + m.not_judged, 0) : 0;

  return (
    <>
      <EvalsBar />
      <main className="mx-auto w-full max-w-5xl flex-1 px-4 py-6 sm:px-6">
        <h1 className="font-mono text-xl font-bold uppercase tracking-widest text-indigo-400">
          Result
        </h1>
        <p className="mt-1 font-mono text-xs text-slate-300">{result?.run.label ?? ' '}</p>

        {error && (
          <p role="alert" className="mt-6 text-sm text-red-200">
            The result could not be loaded: {error}
          </p>
        )}

        {owed !== null && (
          <div className="mt-6 max-w-xl bg-slate-800 px-5 py-4 pixel-border">
            <p className="text-lg font-semibold text-white">
              {stillJudging
                ? 'The run is still being judged.'
                : owed > 0
                  ? `${owed} ${owed === 1 ? 'case still needs' : 'cases still need'} a ruling.`
                  : 'Some cases still need a ruling.'}
            </p>
            <p className="mt-1.5 text-sm leading-relaxed text-slate-200">
              {stillJudging
                ? 'The result appears once judging has ended and every case that needs a person has a ruling.'
                : 'The result is held back until every case that needs a person has one, so that no figure is read with a ruling missing.'}
            </p>
            <Link
              href={reviewHref}
              className="pressable mt-4 inline-flex min-h-[3rem] items-center bg-indigo-700 px-6 font-bold text-white pixel-border-accent hover:bg-indigo-600"
            >
              Go to the review
            </Link>
          </div>
        )}

        {!result && !error && owed === null && (
          <div aria-hidden="true" className="mt-6 space-y-3">
            <div className="h-24 bg-slate-800" />
            <div className="h-48 bg-slate-800" />
          </div>
        )}

        {result && (
          <div className="mt-6 space-y-10">
            {notJudged > 0 && (
              <p
                role="alert"
                className="border border-amber-500/50 bg-amber-950/50 px-4 py-3 text-sm text-amber-100"
              >
                <strong className="font-mono">CHECK.</strong> {notJudged}{' '}
                {notJudged === 1 ? 'case was' : 'cases were'} not judged. The figures below cover
                only what was judged.
              </p>
            )}

            <section aria-labelledby="result-models">
              <h2 id="result-models" className="text-lg font-semibold text-white">
                Does the artefact test the claim, by model
              </h2>
              <p className="mt-1 max-w-[70ch] text-sm leading-relaxed text-slate-300">
                Each case counts once: your ruling where you made one, otherwise the verdict both
                judges gave. Controls are left out.
              </p>
              <div className="mt-4 space-y-6 sm:hidden">
                {result.models.map((model) => (
                  <div key={model.model}>
                    <h3 className="break-words font-mono text-base font-bold text-white">
                      {model.model}
                    </h3>
                    <p className="mb-2 font-mono text-xs text-slate-300">
                      {model.decided_by_person} decided by you
                      {model.not_judged > 0 && `, ${model.not_judged} not judged`}
                    </p>
                    <PhoneRow label="All wordings" counts={model} strong />
                    {model.by_wording.map((row) => (
                      <PhoneRow key={row.wording} label={row.wording} counts={row} />
                    ))}
                  </div>
                ))}
              </div>
              <div className="scroll-area mt-4 hidden overflow-x-auto sm:block">
                <table className="w-full min-w-[40rem] border-collapse text-sm text-slate-100">
                  <thead>
                    <tr className="border-b-2 border-black bg-slate-800">
                      <th scope="col" className={th}>
                        Model and wording
                      </th>
                      {VERDICTS.map((verdict) => (
                        <th key={verdict} scope="col" className={`${th} text-right`}>
                          <span
                            className={`inline-flex items-center gap-1.5 ${VERDICT_TEXT[verdict]}`}
                          >
                            <VerdictMark verdict={verdict} />
                            {VERDICT_LABEL[verdict]}
                          </span>
                        </th>
                      ))}
                      <th scope="col" className={`${th} w-48`}>
                        Share that tests it
                      </th>
                    </tr>
                  </thead>
                  {result.models.map((model) => (
                    <tbody key={model.model} className="border-b-2 border-black">
                      <tr className="bg-slate-800/60">
                        <th scope="row" className="px-3 py-2.5 text-left font-mono font-bold">
                          {model.model}
                          <span className="block text-xs font-normal text-slate-300">
                            {model.decided_by_person} decided by you
                            {model.not_judged > 0 && `, ${model.not_judged} not judged`}
                          </span>
                        </th>
                        <CountCells counts={model} />
                        <td className="px-3 py-2.5">
                          <VerdictBar counts={model} />
                          <span className="mt-1 block font-mono text-xs tabular-nums text-slate-200">
                            {share(model.tests, model.judged)}
                          </span>
                        </td>
                      </tr>
                      {model.by_wording.map((row) => (
                        <tr key={row.wording} className="border-t border-slate-800">
                          <th
                            scope="row"
                            className="px-3 py-2 pl-7 text-left font-mono font-normal text-slate-200"
                          >
                            {row.wording}
                          </th>
                          <CountCells counts={row} />
                          <td className="px-3 py-2">
                            <VerdictBar counts={row} />
                            <span className="mt-1 block font-mono text-xs tabular-nums text-slate-200">
                              {share(row.tests, row.judged)}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  ))}
                </table>
              </div>
            </section>

            <section aria-labelledby="result-judges">
              <h2 id="result-judges" className="text-lg font-semibold text-white">
                How far the judges can be trusted
              </h2>
              <p className="mt-1 max-w-[70ch] text-sm leading-relaxed text-slate-300">
                A control is a real answer shown under the wrong property. A judge that lets too
                many through is not counted.
              </p>
              <ul className="mt-4 sm:hidden">
                {result.judges.map((judge) => (
                  <li key={judge.id} className="border-t border-slate-800 py-3">
                    <p className="break-words font-mono text-sm font-bold text-white">
                      {judge.model}
                    </p>
                    <dl className="mt-1.5 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 font-mono text-xs tabular-nums">
                      <dt className="text-slate-300">Controls caught</dt>
                      <dd className="text-slate-100">
                        {judge.controls_caught} of {judge.controls_shown}
                      </dd>
                      <dt className="text-slate-300">Agrees with you</dt>
                      <dd className="text-slate-100">
                        {judge.agrees_with_person.of > 0
                          ? `${judge.agrees_with_person.n} of ${judge.agrees_with_person.of}`
                          : 'no ruling to compare'}
                      </dd>
                      <dt className="text-slate-300">Counted</dt>
                      <dd className={judge.counted ? 'text-emerald-300' : 'text-red-300'}>
                        {judge.counted ? 'yes' : 'no: too many controls missed'}
                      </dd>
                    </dl>
                  </li>
                ))}
              </ul>
              <div className="scroll-area mt-4 hidden overflow-x-auto sm:block">
                <table className="w-full min-w-[36rem] border-collapse text-sm text-slate-100">
                  <thead>
                    <tr className="border-b-2 border-black bg-slate-800">
                      <th scope="col" className={th}>
                        Judge
                      </th>
                      <th scope="col" className={`${th} text-right`}>
                        Controls caught
                      </th>
                      <th scope="col" className={`${th} text-right`}>
                        Agrees with you
                      </th>
                      <th scope="col" className={th}>
                        Counted
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {result.judges.map((judge) => (
                      <tr key={judge.id} className="border-b border-slate-800">
                        <th scope="row" className="px-3 py-2.5 text-left font-mono font-bold">
                          {judge.model}
                        </th>
                        <td className="px-3 py-2.5 text-right font-mono tabular-nums">
                          {judge.controls_caught} of {judge.controls_shown}
                        </td>
                        <td className="px-3 py-2.5 text-right font-mono tabular-nums">
                          {judge.agrees_with_person.of > 0
                            ? `${judge.agrees_with_person.n} of ${judge.agrees_with_person.of}`
                            : 'no ruling to compare'}
                        </td>
                        <td
                          className={`px-3 py-2.5 font-mono ${judge.counted ? 'text-emerald-300' : 'text-red-300'}`}
                        >
                          {judge.counted ? 'yes' : 'no: too many controls missed'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="mt-4 max-w-[70ch] text-sm leading-relaxed text-slate-200">
                The judges agreed on{' '}
                <span className="font-mono tabular-nums text-white">
                  {result.agreement.agree} of {result.agreement.cases}
                </span>{' '}
                cases and disagreed on{' '}
                <span className="font-mono tabular-nums text-white">
                  {result.agreement.disagree}
                </span>
                . Kappa:{' '}
                <span className="font-mono tabular-nums text-white">
                  {result.agreement.kappa === null
                    ? 'not defined'
                    : result.agreement.kappa.toFixed(2)}
                </span>
                .
              </p>
            </section>

            <Link
              href={reviewHref}
              className="text-link inline-block text-sm text-slate-200 underline underline-offset-2 hover:text-white"
            >
              Open the review to read or change a ruling
            </Link>
          </div>
        )}
      </main>
    </>
  );
}
