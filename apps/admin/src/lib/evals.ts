/**
 * Client for the evaluation review routes (`/api/v1/evals`).
 *
 * The case route is blind by contract: until a ruling exists, `reveal` is null
 * and nothing else names the answering model or a judge. This module never
 * derives or caches those names itself.
 */

import { apiFetch } from './api';

export type Verdict = 'tests' | 'partly' | 'does_not';
export const VERDICTS: readonly Verdict[] = ['tests', 'partly', 'does_not'];

export type RunStatus = 'judging' | 'needs_review' | 'complete';
export type GroupKey = 'disagree' | 'audit';

export interface EvalRun {
  id: string;
  label: string;
  status: RunStatus;
  cases_total: number;
  cases_judged: number;
  cases_not_judged: number;
  needs_ruling: number;
  ruled: number;
  created_at: string;
}

export interface QueueCase {
  id: string;
  property_id: string;
  property_title: string;
  kind_id: string;
  kind_label: string;
  state: 'open' | 'ruled';
  ruling: Verdict | null;
}

export interface QueueGroup {
  key: GroupKey;
  cases: QueueCase[];
}

export interface EvalQueue {
  run: EvalRun;
  groups: QueueGroup[];
}

export interface Opinion {
  /**
   * The seat this judge sits in FOR THIS CASE. The API assigns seats case by
   * case; a letter is not a stable name for a judge, so a reveal on one case
   * says nothing about who sits where on the next.
   */
  seat: 'a' | 'b';
  verdict: Verdict | null;
  evidence: string;
  evidence_lines: number[];
  missing: string;
  status: 'ok' | 'failed';
}

export interface Ruling {
  verdict: Verdict;
  note: string | null;
  opened_full: boolean;
  ruled_at: string;
}

export interface Reveal {
  answered_by: string;
  wording: string;
  seats: { a: string; b: string };
  was_control: boolean;
  control_expected: Verdict | null;
}

export interface EvalCase {
  id: string;
  run_id: string;
  group: GroupKey;
  position: { index: number; of: number };
  property: { id: string; title: string; statement: string };
  artefact: { kind_id: string; kind_label: string; text: string; line_count: number };
  opinions: Opinion[];
  ruling: Ruling | null;
  reveal: Reveal | null;
}

export interface RulingInput {
  verdict: Verdict;
  note: string | null;
  opened_full: boolean;
}

export interface JudgeResult {
  id: string;
  model: string;
  controls_caught: number;
  controls_shown: number;
  counted: boolean;
  agrees_with_person: { n: number; of: number };
}

export interface VerdictCounts {
  judged: number;
  tests: number;
  partly: number;
  does_not: number;
}

export interface ModelResult extends VerdictCounts {
  model: string;
  not_judged: number;
  decided_by_person: number;
  by_wording: Array<VerdictCounts & { wording: string }>;
}

export interface EvalResult {
  run: EvalRun;
  judges: JudgeResult[];
  agreement: { cases: number; agree: number; disagree: number; kappa: number | null };
  models: ModelResult[];
}

/** A failed call. `needsRuling` is set when the result is withheld (HTTP 409). */
export class EvalApiError extends Error {
  constructor(
    message: string,
    public readonly status: number,
    public readonly needsRuling: number | null = null,
  ) {
    super(message);
    this.name = 'EvalApiError';
  }
}

async function read<T>(res: Response, what: string): Promise<T> {
  if (res.ok) return (await res.json()) as T;
  let detail = '';
  let needsRuling: number | null = null;
  try {
    const body = (await res.json()) as { detail?: unknown; needs_ruling?: unknown };
    if (typeof body.detail === 'string') detail = body.detail;
    if (typeof body.needs_ruling === 'number') needsRuling = body.needs_ruling;
  } catch {
    // A body that is not JSON carries nothing to show.
  }
  throw new EvalApiError(detail || `${what} failed (${res.status})`, res.status, needsRuling);
}

const base = '/api/v1/evals';
const enc = encodeURIComponent;

export async function fetchRuns(): Promise<EvalRun[]> {
  const body = await read<{ runs: EvalRun[] }>(await apiFetch(`${base}/runs`), 'Loading the runs');
  return body.runs ?? [];
}

export async function fetchQueue(runId: string): Promise<EvalQueue> {
  return read<EvalQueue>(await apiFetch(`${base}/runs/${enc(runId)}/queue`), 'Loading the queue');
}

export async function fetchCase(runId: string, caseId: string): Promise<EvalCase> {
  return read<EvalCase>(
    await apiFetch(`${base}/runs/${enc(runId)}/cases/${enc(caseId)}`),
    'Loading the case',
  );
}

export async function postRuling(
  runId: string,
  caseId: string,
  input: RulingInput,
): Promise<EvalCase> {
  return read<EvalCase>(
    await apiFetch(`${base}/runs/${enc(runId)}/cases/${enc(caseId)}/ruling`, {
      method: 'POST',
      body: JSON.stringify(input),
    }),
    'Saving the ruling',
  );
}

export async function fetchResult(runId: string): Promise<EvalResult> {
  return read<EvalResult>(
    await apiFetch(`${base}/runs/${enc(runId)}/result`),
    'Loading the result',
  );
}

/** Every case of the queue, in queue order. */
export function flattenQueue(queue: EvalQueue): QueueCase[] {
  return queue.groups.flatMap((group) => group.cases);
}

/** The next open case after `fromId`, wrapping once; null when none is open. */
export function nextOpenCase(queue: EvalQueue, fromId: string | null): QueueCase | null {
  const all = flattenQueue(queue);
  if (all.length === 0) return null;
  const start = fromId ? all.findIndex((c) => c.id === fromId) : -1;
  for (let step = 1; step <= all.length; step += 1) {
    const candidate = all[(start + step + all.length) % all.length];
    if (candidate.state === 'open' && candidate.id !== fromId) return candidate;
  }
  return null;
}

// -- rulings that could not be saved yet -------------------------------------

const PENDING_KEY = 'selva.evals.pending-rulings.v1';

export type PendingRulings = Record<string, RulingInput>;

function pendingKey(runId: string, caseId: string): string {
  return `${runId}/${caseId}`;
}

export function readPending(): PendingRulings {
  if (typeof window === 'undefined') return {};
  try {
    const raw = window.localStorage.getItem(PENDING_KEY);
    const parsed: unknown = raw ? JSON.parse(raw) : {};
    return parsed && typeof parsed === 'object' ? (parsed as PendingRulings) : {};
  } catch {
    return {};
  }
}

function writePending(next: PendingRulings): void {
  try {
    window.localStorage.setItem(PENDING_KEY, JSON.stringify(next));
  } catch {
    // Storage full or blocked: the ruling stays on screen and can be retried.
  }
}

export function keepPending(runId: string, caseId: string, input: RulingInput): void {
  writePending({ ...readPending(), [pendingKey(runId, caseId)]: input });
}

export function dropPending(runId: string, caseId: string): void {
  const next = { ...readPending() };
  delete next[pendingKey(runId, caseId)];
  writePending(next);
}

export function pendingFor(runId: string, caseId: string): RulingInput | null {
  return readPending()[pendingKey(runId, caseId)] ?? null;
}

export function pendingCaseIds(runId: string): string[] {
  const prefix = `${runId}/`;
  return Object.keys(readPending())
    .filter((key) => key.startsWith(prefix))
    .map((key) => key.slice(prefix.length));
}
