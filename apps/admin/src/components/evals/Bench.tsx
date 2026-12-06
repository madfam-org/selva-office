'use client';

import { useState } from 'react';
import type { Opinion, Reveal, Ruling, RulingInput } from '@/lib/evals';
import { VerdictChip } from './verdict';

const seatBase = 'min-w-0 px-4 py-3 pixel-border';

function JudgeSeat({
  opinion,
  name,
  ruling,
  unfold,
  onJump,
}: {
  opinion: Opinion;
  name: string | null;
  ruling: Ruling | null;
  unfold: boolean;
  onJump: (line: number) => void;
}) {
  const [open, setOpen] = useState(false);
  const letter = opinion.seat.toUpperCase();
  const failed = opinion.status === 'failed' || opinion.verdict === null;
  const hasMore = !failed && Boolean(opinion.missing || opinion.evidence);

  return (
    <section
      aria-label={`Judge ${letter}`}
      className={`${seatBase} bg-slate-800 ${name !== null && unfold ? 'seat-revealed' : ''}`}
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <h3 className="font-mono text-xs font-bold uppercase tracking-wider text-slate-200">
          Judge {letter}
        </h3>
        {!failed && opinion.verdict && <VerdictChip verdict={opinion.verdict} />}
        <p
          className={`ml-auto truncate font-mono text-xs ${
            name !== null ? 'text-indigo-200' : 'text-slate-400'
          }`}
        >
          {name ?? 'name hidden'}
        </p>
      </div>

      {ruling && !failed && (
        <p className="mt-1.5 font-mono text-xs text-slate-300">
          {opinion.verdict === ruling.verdict ? 'Agreed with you' : 'Differed from you'}
        </p>
      )}

      {failed ? (
        <p className="mt-2 text-sm text-slate-300">
          No verdict. This judge&apos;s reply could not be read, so the case comes to you.
        </p>
      ) : (
        <>
          <p className="mt-2 text-xs text-slate-400">
            Quotes{' '}
            {opinion.evidence_lines.length === 0
              ? 'a line not found in the artefact'
              : opinion.evidence_lines.map((line, index) => (
                  <span key={line}>
                    {index > 0 && ', '}
                    <button
                      type="button"
                      onClick={() => onJump(line)}
                      className="text-link font-mono text-indigo-200 underline underline-offset-2 hover:text-white"
                    >
                      line {line}
                    </button>
                  </span>
                ))}
            {hasMore && (
              <>
                <span aria-hidden="true" className="lg:hidden">
                  {' '}
                  ·{' '}
                </span>
                <button
                  type="button"
                  aria-expanded={open}
                  onClick={() => setOpen((shown) => !shown)}
                  className="text-link text-indigo-200 underline underline-offset-2 hover:text-white lg:hidden"
                >
                  {opinion.missing
                    ? open
                      ? 'Hide the reason'
                      : 'Read the reason'
                    : open
                      ? 'Hide the quote'
                      : 'Show the quote'}
                </button>
              </>
            )}
          </p>
          <div className={`${open ? 'block' : 'hidden'} lg:block`}>
            {opinion.missing && (
              <p className="mt-2 max-w-[65ch] text-sm leading-relaxed text-slate-200">
                {opinion.missing}
              </p>
            )}
            {opinion.evidence && (
              <p className="mt-2 break-words bg-slate-950/60 px-2 py-1.5 font-mono text-xs leading-relaxed text-slate-200 lg:truncate">
                {opinion.evidence}
              </p>
            )}
          </div>
        </>
      )}
    </section>
  );
}

export function Bench({
  opinions,
  ruling,
  reveal,
  unsaved,
  justRuled,
  onJump,
}: {
  opinions: Opinion[];
  ruling: Ruling | null;
  reveal: Reveal | null;
  unsaved: RulingInput | null;
  /** True only for a ruling made in this visit: the seats unfold then, never on load. */
  justRuled: boolean;
  onJump: (line: number) => void;
}) {
  const bySeat = [...opinions].sort((a, b) => a.seat.localeCompare(b.seat));
  const quiet = ruling === null && unsaved === null;

  return (
    <div>
      {reveal && (
        <p className="mb-3 text-sm leading-relaxed text-slate-200" role="status">
          Answer written by <span className="font-mono text-white">{reveal.answered_by}</span>,
          asked in the <span className="font-mono text-white">{reveal.wording}</span> wording.
          {reveal.was_control && (
            <>
              {' '}
              <span className="text-amber-200">
                This was a control: an answer written for a different property, where the right
                verdict is «Does not».
              </span>
            </>
          )}
        </p>
      )}
      <div className="grid items-start gap-4 px-1 lg:grid-cols-3">
        {bySeat.map((opinion) => (
          <JudgeSeat
            key={opinion.seat}
            opinion={opinion}
            name={reveal ? reveal.seats[opinion.seat] : null}
            ruling={ruling}
            unfold={justRuled}
            onJump={onJump}
          />
        ))}
        <section
          aria-label="You"
          className={`${seatBase} ${quiet ? 'hidden bg-slate-800 lg:block' : 'bg-indigo-950'} ${
            ruling !== null && justRuled ? 'seat-revealed' : ''
          }`}
        >
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
            <h3 className="font-mono text-xs font-bold uppercase tracking-wider text-slate-200">
              You
            </h3>
            {ruling ? (
              <VerdictChip verdict={ruling.verdict} />
            ) : (
              unsaved && <VerdictChip verdict={unsaved.verdict} />
            )}
            <p
              className={`ml-auto font-mono text-xs ${
                ruling ? 'text-indigo-200' : 'text-slate-400'
              }`}
            >
              {ruling ? 'ruled' : unsaved ? 'not saved yet' : 'not ruled yet'}
            </p>
          </div>
          {ruling?.note && (
            <p className="mt-2 max-w-[65ch] text-sm leading-relaxed text-slate-200">
              {ruling.note}
            </p>
          )}
          {!ruling && unsaved && (
            <p className="mt-2 text-sm text-amber-200">
              Kept on this device. It is sent when the connection is back.
            </p>
          )}
          {quiet && (
            <p className="mt-2 text-xs text-slate-400">Names stay hidden until you rule.</p>
          )}
        </section>
      </div>
    </div>
  );
}
