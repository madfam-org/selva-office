'use client';

import { useCallback, useEffect, useMemo, useRef } from 'react';
import type { Opinion } from '@/lib/evals';

export function lineId(line: number): string {
  return `artefact-line-${line}`;
}

const TAB = 4;
const CONTEXT_LINES = 3;

/** Leading whitespace as a column count, and the line without it. */
function splitIndent(line: string): { indent: number; code: string } {
  let indent = 0;
  let index = 0;
  while (index < line.length && (line[index] === ' ' || line[index] === '\t')) {
    indent += line[index] === '\t' ? TAB : 1;
    index += 1;
  }
  return { indent, code: line.slice(index) };
}

/**
 * The stored answer, one row a line. The lines each judge quotes carry the
 * judge's seat letter and are listed on the top edge, and the artefact opens
 * with the first of them in view. A long line wraps under its own indent, so
 * the page never scrolls sideways. `onReadToEnd` fires once the last line has
 * been on screen.
 */
export function Artefact({
  text,
  kindLabel,
  opinions,
  jump,
  onReadToEnd,
}: {
  text: string;
  kindLabel: string;
  opinions: Opinion[];
  jump: { line: number; tick: number } | null;
  onReadToEnd: () => void;
}) {
  const lines = useMemo(() => text.split('\n').map(splitIndent), [text]);
  const cited = useMemo(() => {
    const map = new Map<number, string[]>();
    for (const opinion of opinions) {
      for (const line of opinion.evidence_lines) {
        map.set(line, [...(map.get(line) ?? []), opinion.seat.toUpperCase()].sort());
      }
    }
    return [...map.entries()].sort((a, b) => a[0] - b[0]);
  }, [opinions]);
  const citedByLine = useMemo(() => new Map(cited), [cited]);

  const scrollRef = useRef<HTMLDivElement | null>(null);
  const endRef = useRef<HTMLDivElement | null>(null);
  const readRef = useRef(onReadToEnd);
  readRef.current = onReadToEnd;

  const showLine = useCallback((line: number, focus: boolean) => {
    const row = document.getElementById(lineId(line));
    const scroller = scrollRef.current;
    if (!row) return;
    if (scroller && scroller.scrollHeight > scroller.clientHeight) {
      const lead = document.getElementById(lineId(Math.max(line - CONTEXT_LINES, 1))) ?? row;
      scroller.scrollTop = lead.offsetTop;
    } else {
      row.scrollIntoView?.({ block: 'center' });
    }
    if (focus) row.focus({ preventScroll: true });
  }, []);

  // Open on the first quoted line where the artefact has its own scroll area.
  const firstCited = cited[0]?.[0];
  useEffect(() => {
    const scroller = scrollRef.current;
    if (!scroller) return;
    scroller.scrollTop = 0;
    if (firstCited && scroller.scrollHeight > scroller.clientHeight) showLine(firstCited, false);
  }, [text, firstCited, showLine]);

  useEffect(() => {
    const end = endRef.current;
    if (!end || typeof IntersectionObserver === 'undefined') return undefined;
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) readRef.current();
    });
    observer.observe(end);
    return () => observer.disconnect();
  }, [text]);

  useEffect(() => {
    if (jump) showLine(jump.line, true);
  }, [jump, showLine]);

  return (
    <section
      aria-label={`${kindLabel}, ${lines.length} lines`}
      className="flex min-h-0 min-w-0 flex-col lg:flex-1"
    >
      <div className="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-1 border-y border-slate-700 bg-slate-950 px-4 py-2 font-mono text-xs text-slate-300 sm:px-6">
        <p>
          {kindLabel}
          <span aria-hidden="true"> · </span>
          {lines.length} lines
        </p>
        {cited.length > 0 && (
          <p className="flex flex-wrap items-center gap-x-3 gap-y-1">
            Quoted:
            {cited.map(([line, seats]) => (
              <button
                key={line}
                type="button"
                onClick={() => showLine(line, true)}
                className="inline-flex min-h-[1.75rem] items-center gap-1.5 text-indigo-200 hover:text-white"
              >
                <span className="bg-indigo-300 px-1 text-[10px] font-bold leading-4 text-indigo-950">
                  {seats.join('')}
                </span>
                <span className="underline underline-offset-2">line {line}</span>
              </button>
            ))}
          </p>
        )}
      </div>
      <div
        ref={scrollRef}
        className="scroll-area relative bg-slate-950 py-2 font-mono text-[13px] leading-6 text-slate-200 lg:min-h-0 lg:flex-1 lg:overflow-y-auto"
      >
        {lines.map(({ indent, code }, index) => {
          const number = index + 1;
          const seats = citedByLine.get(number);
          return (
            <div
              key={number}
              id={lineId(number)}
              tabIndex={-1}
              className={`grid grid-cols-[3.5rem_minmax(0,1fr)] sm:grid-cols-[4.75rem_minmax(0,1fr)] ${
                seats ? 'bg-slate-800 text-white' : ''
              }`}
            >
              <span className="flex select-none items-start justify-end gap-1 pr-2.5 tabular-nums text-slate-400 sm:gap-1.5 sm:pr-3">
                {seats && (
                  <span className="mt-1 bg-indigo-300 px-1 text-[10px] font-bold leading-4 text-indigo-950">
                    <span className="sr-only">Quoted by judge </span>
                    {seats.join('')}
                  </span>
                )}
                {number}
              </span>
              <span
                className="whitespace-pre-wrap break-words pr-4"
                style={{ paddingLeft: `${indent + 2}ch`, textIndent: '-2ch' }}
              >
                {code || ' '}
              </span>
            </div>
          );
        })}
        <div ref={endRef} aria-hidden="true" className="h-px" />
      </div>
    </section>
  );
}
