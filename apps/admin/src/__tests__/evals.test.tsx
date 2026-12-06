import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import EvalReviewPage from '../app/evals/[runId]/review/page';
import EvalResultPage from '../app/evals/[runId]/result/page';
import EvalRunsPage from '../app/evals/page';
import {
  nextOpenCase,
  pendingCaseIds,
  type EvalCase,
  type EvalQueue,
  type EvalResult,
  type EvalRun,
} from '../lib/evals';

const nav = vi.hoisted(() => ({ search: 'case=c2', push: vi.fn() }));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: nav.push, replace: vi.fn(), back: vi.fn(), prefetch: vi.fn() }),
  useSearchParams: () => new URLSearchParams(nav.search),
  useParams: () => ({ runId: 'run-1' }),
  usePathname: () => '/evals/run-1/review',
}));

// Invented cases. Nothing here comes from a real evaluation.
const run: EvalRun = {
  id: 'run-1',
  label: 'judge-sample',
  status: 'needs_review',
  cases_total: 12,
  cases_judged: 12,
  cases_not_judged: 0,
  needs_ruling: 2,
  ruled: 1,
  created_at: '2026-01-10T10:00:00Z',
};

function queue(): EvalQueue {
  return {
    run: { ...run },
    groups: [
      {
        key: 'disagree',
        cases: [
          {
            id: 'c1',
            property_id: 'cart-total',
            property_title: 'Cart total',
            kind_id: 'unit-test',
            kind_label: 'Unit test',
            state: 'ruled',
            ruling: 'tests',
          },
          {
            id: 'c2',
            property_id: 'stock-floor',
            property_title: 'Stock floor',
            kind_id: 'unit-test',
            kind_label: 'Unit test',
            state: 'open',
            ruling: null,
          },
        ],
      },
      {
        key: 'audit',
        cases: [
          {
            id: 'c3',
            property_id: 'coupon-once',
            property_title: 'Coupon once',
            kind_id: 'scenario',
            kind_label: 'Scenario',
            state: 'open',
            ruling: null,
          },
        ],
      },
    ],
  };
}

function blindCase(): EvalCase {
  return {
    id: 'c2',
    run_id: 'run-1',
    group: 'disagree',
    position: { index: 2, of: 3 },
    property: {
      id: 'stock-floor',
      title: 'Stock floor',
      statement: 'Stock never goes below zero.',
    },
    artefact: {
      kind_id: 'unit-test',
      kind_label: 'Unit test',
      text: 'def test_stock():\n    take(3)\n    assert stock() == 0',
      line_count: 3,
    },
    opinions: [
      {
        seat: 'a',
        verdict: 'tests',
        evidence: 'assert stock() == 0',
        evidence_lines: [3],
        missing: '',
        status: 'ok',
      },
      {
        seat: 'b',
        verdict: 'partly',
        evidence: 'take(3)',
        evidence_lines: [2],
        missing: 'Never takes more than there is.',
        status: 'ok',
      },
    ],
    ruling: null,
    reveal: null,
  };
}

function ruledCase(): EvalCase {
  return {
    ...blindCase(),
    ruling: { verdict: 'partly', note: null, opened_full: false, ruled_at: '2026-01-10T11:00:00Z' },
    reveal: {
      answered_by: 'model-small',
      wording: 'plain',
      seats: { a: 'judge-one', b: 'judge-two' },
      was_control: false,
      control_expected: null,
    },
  };
}

type Handler = (url: string, init?: RequestInit) => Response | Promise<Response>;

function ok(body: unknown): Response {
  return { ok: true, status: 200, json: () => Promise.resolve(body) } as Response;
}

function fail(status: number, body: unknown): Response {
  return { ok: false, status, json: () => Promise.resolve(body) } as Response;
}

function mockApi(overrides: { ruling?: Handler; result?: Handler } = {}) {
  const posts: Array<Record<string, unknown>> = [];
  vi.spyOn(global, 'fetch').mockImplementation((input, init) => {
    const url = typeof input === 'string' ? input : input.toString();
    if (url.endsWith('/ruling')) {
      posts.push(JSON.parse(String(init?.body)) as Record<string, unknown>);
      return Promise.resolve(overrides.ruling ? overrides.ruling(url, init) : ok(ruledCase()));
    }
    if (url.endsWith('/queue')) return Promise.resolve(ok(queue()));
    if (url.includes('/cases/')) return Promise.resolve(ok(blindCase()));
    if (url.endsWith('/result')) {
      return Promise.resolve(
        overrides.result
          ? overrides.result(url)
          : fail(409, { detail: '2 cases still need a ruling', needs_ruling: 2 }),
      );
    }
    if (url.endsWith('/runs')) return Promise.resolve(ok({ runs: [run] }));
    return Promise.resolve(fail(404, {}));
  });
  return posts;
}

beforeEach(() => {
  vi.restoreAllMocks();
  window.localStorage.clear();
  nav.search = 'case=c2';
  nav.push.mockReset();
});

describe('review: the queue', () => {
  it('lists both groups with what is open, and shows a ruled case by its verdict', async () => {
    mockApi();
    render(<EvalReviewPage />);
    const rail = await screen.findByRole('navigation', { name: 'Cases to rule on' });
    expect(within(rail).getByText('Judges disagree')).toBeInTheDocument();
    expect(within(rail).getByText('1 open of 2')).toBeInTheDocument();
    expect(within(rail).getByText('Audit sample')).toBeInTheDocument();
    expect(within(rail).getByText('1 open of 1')).toBeInTheDocument();
    expect(within(rail).getByText('Tests it')).toBeInTheDocument();
    expect(within(rail).getByRole('link', { current: true })).toHaveTextContent('Stock floor');
    expect(screen.getByText('1 of 3 ruled')).toBeInTheDocument();
  });

  it('offers the first open case when none is selected', async () => {
    nav.search = '';
    mockApi();
    render(<EvalReviewPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Open the first open case' }));
    expect(nav.push).toHaveBeenCalledWith('/evals/run-1/review?case=c2');
  });
});

describe('review: one case', () => {
  it('is blind until ruled: no judge or model name is on the page', async () => {
    mockApi();
    render(<EvalReviewPage />);
    expect(await screen.findByText('Stock never goes below zero.')).toBeInTheDocument();
    expect(screen.getAllByText('name hidden')).toHaveLength(2);
    expect(screen.getByText('Names stay hidden until you rule.')).toBeInTheDocument();
    for (const name of ['judge-one', 'judge-two', 'model-small']) {
      expect(screen.queryByText(name)).not.toBeInTheDocument();
    }
  });

  it('marks the lines each judge quotes with the judge letter', async () => {
    mockApi();
    render(<EvalReviewPage />);
    await screen.findByText('Stock never goes below zero.');
    expect(document.getElementById('artefact-line-3')).toHaveTextContent('Quoted by judge A');
    expect(document.getElementById('artefact-line-2')).toHaveTextContent('Quoted by judge B');
    expect(document.getElementById('artefact-line-1')).not.toHaveTextContent('Quoted by');
  });

  it('lists the quoted lines on the top edge of the artefact', async () => {
    mockApi();
    render(<EvalReviewPage />);
    await screen.findByText('Stock never goes below zero.');
    const artefact = screen.getByRole('region', { name: 'Unit test, 3 lines' });
    expect(within(artefact).getByRole('button', { name: /line 2/ })).toHaveTextContent('B');
    expect(within(artefact).getByRole('button', { name: /line 3/ })).toHaveTextContent('A');
  });

  it('takes the seats from each case: a letter is not a judge', async () => {
    const swapped = ruledCase();
    swapped.reveal = { ...swapped.reveal!, seats: { a: 'judge-two', b: 'judge-one' } };
    mockApi({ ruling: () => ok(swapped) });
    render(<EvalReviewPage />);
    await screen.findByText('Stock never goes below zero.');
    fireEvent.keyDown(window, { key: '2' });
    const seatA = await screen.findByRole('region', { name: 'Judge A' });
    await waitFor(() => expect(within(seatA).getByText('judge-two')).toBeInTheDocument());
    expect(
      within(screen.getByRole('region', { name: 'Judge B' })).getByText('judge-one'),
    ).toBeInTheDocument();
    expect(within(seatA).getByText('Differed from you')).toBeInTheDocument();
    expect(
      within(screen.getByRole('region', { name: 'Judge B' })).getByText('Agreed with you'),
    ).toBeInTheDocument();
  });

  it('rules with the 2 key, then reveals names and counts the case as ruled', async () => {
    const posts = mockApi();
    render(<EvalReviewPage />);
    await screen.findByText('Stock never goes below zero.');
    fireEvent.keyDown(window, { key: '2' });
    expect(await screen.findByText('judge-one')).toBeInTheDocument();
    expect(screen.getByText('judge-two')).toBeInTheDocument();
    expect(screen.getByText('model-small')).toBeInTheDocument();
    expect(posts).toEqual([{ verdict: 'partly', note: null, opened_full: false }]);
    expect(screen.getByText('2 of 3 ruled')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Next case/ })).toBeInTheDocument();
  });

  it('does not rule again on a ruled case until asked to change it', async () => {
    const posts = mockApi();
    render(<EvalReviewPage />);
    await screen.findByText('Stock never goes below zero.');
    fireEvent.keyDown(window, { key: '2' });
    await screen.findByText('judge-one');
    fireEvent.keyDown(window, { key: '3' });
    expect(posts).toHaveLength(1);
    fireEvent.keyDown(window, { key: 'u' });
    fireEvent.keyDown(window, { key: '3' });
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[1]).toMatchObject({ verdict: 'does_not' });
  });

  it('sends the note with the ruling and ignores ruling keys while typing it', async () => {
    const posts = mockApi();
    render(<EvalReviewPage />);
    await screen.findByText('Stock never goes below zero.');
    fireEvent.click(screen.getByRole('button', { name: /Add a note/ }));
    const note = screen.getByLabelText('Note saved with the ruling');
    fireEvent.change(note, { target: { value: 'Only the exact case.' } });
    fireEvent.keyDown(note, { key: '1' });
    expect(posts).toHaveLength(0);
    fireEvent.click(screen.getByRole('button', { name: /Does not/ }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toEqual({
      verdict: 'does_not',
      note: 'Only the exact case.',
      opened_full: false,
    });
  });

  it('opens the next open case with Enter once ruled', async () => {
    mockApi();
    render(<EvalReviewPage />);
    await screen.findByText('Stock never goes below zero.');
    fireEvent.keyDown(window, { key: '1' });
    await screen.findByText('judge-one');
    fireEvent.keyDown(window, { key: 'Enter' });
    expect(nav.push).toHaveBeenCalledWith('/evals/run-1/review?case=c3');
  });

  it('keeps a ruling that could not be sent, and says so', async () => {
    mockApi({ ruling: () => Promise.reject(new TypeError('network down')) });
    render(<EvalReviewPage />);
    await screen.findByText('Stock never goes below zero.');
    fireEvent.keyDown(window, { key: '2' });
    expect(await screen.findByRole('alert')).toHaveTextContent('kept on this device');
    expect(pendingCaseIds('run-1')).toEqual(['c2']);
    expect(screen.getByText('not saved')).toBeInTheDocument();
    expect(screen.queryByText('judge-one')).not.toBeInTheDocument();
  });

  it('does not keep a ruling the server refused', async () => {
    mockApi({ ruling: () => fail(409, { detail: 'this case does not need a person' }) });
    render(<EvalReviewPage />);
    await screen.findByText('Stock never goes below zero.');
    fireEvent.keyDown(window, { key: '2' });
    expect(await screen.findByRole('alert')).toHaveTextContent('not accepted');
    expect(pendingCaseIds('run-1')).toEqual([]);
  });
});

describe('result', () => {
  it('is held back while a ruling is owed, and says how many', async () => {
    mockApi();
    render(<EvalResultPage />);
    expect(await screen.findByText('2 cases still need a ruling.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Go to the review' })).toHaveAttribute(
      'href',
      '/evals/run-1/review',
    );
  });

  it('says so when the run is still being judged', async () => {
    mockApi({ result: () => fail(409, { detail: 'the run is still judging', needs_ruling: 0 }) });
    render(<EvalResultPage />);
    expect(await screen.findByText('The run is still being judged.')).toBeInTheDocument();
  });

  it('shows every figure with what it is out of, and flags what was not judged', async () => {
    const result: EvalResult = {
      run: { ...run, status: 'complete', needs_ruling: 0, ruled: 3 },
      judges: [
        {
          id: 'j1',
          model: 'judge-one',
          controls_caught: 9,
          controls_shown: 10,
          counted: true,
          agrees_with_person: { n: 2, of: 3 },
        },
        {
          id: 'j2',
          model: 'judge-two',
          controls_caught: 5,
          controls_shown: 10,
          counted: false,
          agrees_with_person: { n: 1, of: 3 },
        },
      ],
      agreement: { cases: 10, agree: 8, disagree: 2, kappa: 0.61 },
      models: [
        {
          model: 'model-small',
          judged: 10,
          not_judged: 2,
          tests: 6,
          partly: 3,
          does_not: 1,
          decided_by_person: 3,
          by_wording: [{ wording: 'plain', judged: 10, tests: 6, partly: 3, does_not: 1 }],
        },
      ],
    };
    mockApi({ result: () => ok(result) });
    render(<EvalResultPage />);
    expect(await screen.findByRole('alert')).toHaveTextContent('2 cases were not judged');
    const row = screen.getByRole('row', { name: /model-small/ });
    expect(row).toHaveTextContent('6 of 10');
    expect(row).toHaveTextContent('60%');
    expect(screen.getByRole('row', { name: /judge-two/ })).toHaveTextContent('5 of 10');
    expect(screen.getByRole('row', { name: /judge-two/ })).toHaveTextContent(
      'no: too many controls missed',
    );
    const agreement = screen.getByText(/The judges agreed on/);
    expect(agreement).toHaveTextContent('agreed on 8 of 10 cases and disagreed on 2. Kappa: 0.61.');
  });
});

describe('runs', () => {
  it('lists a run with what is owed and where to go', async () => {
    mockApi();
    render(<EvalRunsPage />);
    expect(await screen.findByText('judge-sample')).toBeInTheDocument();
    expect(screen.getByText('Needs you')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Review 2 cases' })).toHaveAttribute(
      'href',
      '/evals/run-1/review',
    );
    expect(screen.queryByRole('link', { name: 'See the result' })).not.toBeInTheDocument();
  });
});

describe('runs: a run that stopped early', () => {
  it('is not called complete when cases were left unjudged', async () => {
    vi.spyOn(global, 'fetch').mockImplementation(() =>
      Promise.resolve(
        ok({
          runs: [
            {
              ...run,
              status: 'complete',
              cases_total: 12,
              cases_judged: 4,
              cases_not_judged: 8,
              needs_ruling: 0,
              ruled: 0,
            },
          ],
        }),
      ),
    );
    render(<EvalRunsPage />);
    expect(await screen.findByText('Stopped early')).toBeInTheDocument();
    expect(screen.queryByText('Complete')).not.toBeInTheDocument();
    expect(screen.getByText(/8 not judged/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'See the result' })).toBeInTheDocument();
  });
});

describe('nextOpenCase', () => {
  it('walks forward, wraps once and stops when nothing is open', () => {
    const q = queue();
    expect(nextOpenCase(q, null)?.id).toBe('c2');
    expect(nextOpenCase(q, 'c2')?.id).toBe('c3');
    expect(nextOpenCase(q, 'c3')?.id).toBe('c2');
    const allRuled: EvalQueue = {
      ...q,
      groups: q.groups.map((g) => ({
        ...g,
        cases: g.cases.map((c) => ({ ...c, state: 'ruled' as const })),
      })),
    };
    expect(nextOpenCase(allRuled, 'c1')).toBeNull();
  });
});
