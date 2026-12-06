import type { Verdict } from '@/lib/evals';

export const VERDICT_LABEL: Record<Verdict, string> = {
  tests: 'Tests it',
  partly: 'Partly',
  does_not: 'Does not',
};

/** Text, border and ground for each verdict. Never the only signal: see VerdictMark. */
export const VERDICT_TONE: Record<Verdict, string> = {
  tests: 'text-emerald-300 border-emerald-500/50 bg-emerald-950/50',
  partly: 'text-amber-300 border-amber-500/50 bg-amber-950/50',
  does_not: 'text-red-300 border-red-500/50 bg-red-950/50',
};

export const VERDICT_TEXT: Record<Verdict, string> = {
  tests: 'text-emerald-300',
  partly: 'text-amber-300',
  does_not: 'text-red-300',
};

/** A full disc, a half disc or a ring: the verdict's shape, readable without colour. */
export function VerdictMark({ verdict, size = 12 }: { verdict: Verdict; size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 12 12"
      aria-hidden="true"
      focusable="false"
      className="shrink-0"
    >
      <circle cx="6" cy="6" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
      {verdict === 'tests' && <circle cx="6" cy="6" r="4.5" fill="currentColor" />}
      {verdict === 'partly' && <path d="M6 1.5a4.5 4.5 0 0 0 0 9z" fill="currentColor" />}
    </svg>
  );
}

export function VerdictChip({ verdict, size = 'md' }: { verdict: Verdict; size?: 'sm' | 'md' }) {
  const pad = size === 'sm' ? 'px-1.5 py-0.5 text-[11px]' : 'px-2 py-1 text-xs';
  return (
    <span
      className={`inline-flex items-center gap-1.5 border font-mono font-bold ${pad} ${VERDICT_TONE[verdict]}`}
    >
      <VerdictMark verdict={verdict} size={size === 'sm' ? 10 : 12} />
      {VERDICT_LABEL[verdict]}
    </span>
  );
}
