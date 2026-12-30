/**
 * The two tabs where a person approves what Selva posts: recurring schedules
 * and queued posts. A small in-memory API stands in for Nexus.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { CampaignDashboard } from '../campaigns/CampaignDashboard';
import type { Schedule, ScheduledActionRow } from '../campaigns/types';
import { ToastProvider } from '../Toast';

const apiFetchMock = vi.fn();
vi.mock('@/lib/api', () => ({
  apiFetch: (...args: unknown[]) => apiFetchMock(...args),
  isDemo: () => false,
  isAdmin: () => false,
  isGuest: () => false,
  getSessionToken: () => null,
  getSessionUser: () => null,
}));
vi.mock('@/game/PhaserGame', () => ({ gameEventBus: { emit: vi.fn(), on: () => () => {} } }));

const ME = 'user-me';

const schedule = (over: Partial<Schedule> = {}): Schedule => ({
  id: 's1',
  user_id: ME,
  org_id: 'org-1',
  cron_expr: '0 9 * * MON',
  action: 'social_post',
  payload: { platform: 'bluesky', text: 'Weekly notes', persona_id: 'news' },
  enabled: true,
  description: 'Monday notes',
  hitl_status: 'pending',
  hitl_decided_by: null,
  hitl_decided_at: null,
  created_at: '2026-12-20T10:00:00Z',
  last_run_at: null,
  ...over,
});

const post = (over: Partial<ScheduledActionRow> = {}): ScheduledActionRow =>
  ({
    id: 'p1',
    action_type: 'social_post',
    payload: { platform: 'mastodon', instance: 'm.example', status: 'One-off post' },
    persona_id: 'heraldo',
    scheduled_for: '2099-01-05T15:00:00Z',
    status: 'pending',
    hitl_status: 'pending',
    attempts: 0,
    last_error: null,
    ...over,
  }) as ScheduledActionRow;

let schedules: Schedule[];
let posts: ScheduledActionRow[];
/** Answers that replace the API's own, by "METHOD path". */
let refusals: Record<string, { status: number; body: unknown }>;

const json = (body: unknown, status = 200) =>
  new Response(status === 204 ? null : JSON.stringify(body), { status });

async function api(path: string, init: RequestInit = {}): Promise<Response> {
  const method = init.method ?? 'GET';
  const route = path.split('?')[0];
  const refusal = refusals[`${method} ${route}`];
  if (refusal) return json(refusal.body, refusal.status);
  const body = init.body ? JSON.parse(String(init.body)) : null;
  const id = route.split('/')[4];

  if (route === '/api/v1/campaigns/schedule-social' && method === 'POST') {
    const created = body.posts.map((item: { scheduled_for: string; payload: Record<string, unknown> }) =>
      post({
        scheduled_for: item.scheduled_for.replace('.000Z', '+00:00'),
        payload: { ...item.payload, platform: body.platform, sku_key: body.sku_key },
      }),
    );
    return json({ created, count: created.length }, 201);
  }
  if (route === '/api/v1/schedules' && method === 'POST') {
    schedules = [schedule({ ...body, id: 'new' }), ...schedules];
    return json(schedules[0], 201);
  }
  if (route === '/api/v1/schedules') return json(schedules);
  if (route.startsWith('/api/v1/schedules/')) {
    if (method === 'DELETE') {
      schedules = schedules.filter((s) => s.id !== id);
      return json(null, 204);
    }
    schedules = schedules.map((s) =>
      s.id === id
        ? { ...s, hitl_status: body.decision, hitl_decided_by: ME, hitl_decided_at: '2026-12-23T12:00:00Z' }
        : s,
    );
    return json(schedules.find((s) => s.id === id));
  }
  if (route === '/api/v1/scheduled-actions') {
    const query = new URLSearchParams(path.split('?')[1]);
    const status = query.get('status');
    return json(
      posts
        .filter((p) => !status || p.status === status)
        .sort((a, b) => Date.parse(b.scheduled_for) - Date.parse(a.scheduled_for))
        .slice(0, Number(query.get('limit') ?? 50)),
    );
  }
  if (route.startsWith('/api/v1/scheduled-actions/')) {
    posts = posts.map((p) => (p.id === id ? { ...p, hitl_status: body.decision } : p));
    return json(posts.find((p) => p.id === id));
  }
  if (route === '/api/v1/swarms/tasks/board') return json({ columns: {} });
  return json([]);
}

const calls = (method: string, route: string) =>
  apiFetchMock.mock.calls.filter(
    ([path, init]) => path === route && ((init as RequestInit)?.method ?? 'GET') === method,
  );

async function openTab(name: RegExp, onClose = vi.fn()) {
  render(
    <ToastProvider>
      <CampaignDashboard open onClose={onClose} />
    </ToastProvider>,
  );
  await act(async () => {});
  fireEvent.click(screen.getByRole('button', { name }));
  await act(async () => {});
  return onClose;
}

const press = async (name: string | RegExp, within_: HTMLElement = document.body) => {
  await act(async () => {
    fireEvent.click(within(within_).getByRole('button', { name }));
  });
};

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'], now: new Date('2026-12-23T19:07:30Z') });
  schedules = [schedule()];
  posts = [post()];
  refusals = {};
  apiFetchMock.mockReset();
  apiFetchMock.mockImplementation(api);
  vi.stubGlobal('fetch', vi.fn(async () => json({ sub: ME })));
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('Recurring posts', () => {
  it('shows what repeats, when in UTC, and the text, before anyone approves', async () => {
    await openTab(/^Recurring Posts \(1\)$/);
    const card = screen.getByRole('region', { name: 'Waiting for approval' });
    expect(within(card).getByText('Monday notes')).toBeInTheDocument();
    expect(card).toHaveTextContent('Every Monday at 09:00 UTC');
    expect(card).toHaveTextContent('0 9 * * MON');
    expect(card).toHaveTextContent('Mon 28 Dec 2026, 09:00 UTC');
    expect(card).toHaveTextContent('Bluesky');
    expect(card).toHaveTextContent('news');
    expect(card).toHaveTextContent('Weekly notes');
    expect(card).toHaveTextContent('Created Sun 20 Dec 2026, 10:00 UTC by you.');
  });

  it('approves only after saying that every run goes out unattended', async () => {
    await openTab(/Recurring Posts/);
    await press('Approve');
    expect(calls('PATCH', '/api/v1/schedules/s1/hitl')).toHaveLength(0);
    const question = screen.getByRole('group', { name: 'Approve every run?' });
    expect(question).toHaveFocus();
    expect(question).toHaveTextContent('without asking again, up to 4 posts in the next 30 days');

    await press('Approve every run');
    const [[, init]] = calls('PATCH', '/api/v1/schedules/s1/hitl');
    expect(JSON.parse(init.body)).toEqual({ decision: 'approved' });
    expect(screen.getByRole('region', { name: 'Approved' })).toHaveTextContent(
      'Approved Wed 23 Dec 2026, 12:00 UTC by you.',
    );
  });

  it('names another administrator by id', async () => {
    schedules = [schedule({ hitl_status: 'approved', hitl_decided_by: 'user-9', hitl_decided_at: '2026-12-21T08:00:00Z' })];
    await openTab(/Recurring Posts/);
    expect(
      screen.getByText('Approved Mon 21 Dec 2026, 08:00 UTC by another administrator (user-9).'),
    ).toBeInTheDocument();
  });

  it('denies an approved schedule, which can then be approved again', async () => {
    schedules = [schedule({ hitl_status: 'approved', hitl_decided_by: ME })];
    await openTab(/Recurring Posts/);
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull();
    await press('Deny');
    const denied = screen.getByRole('region', { name: 'Denied' });
    expect(within(denied).getByRole('button', { name: 'Approve' })).toBeEnabled();
    expect(within(denied).queryByRole('button', { name: 'Deny' })).toBeNull();
  });

  it('cancels only after a second answer, and Escape goes back without closing', async () => {
    const onClose = await openTab(/Recurring Posts/);
    await press('Cancel schedule');
    const question = screen.getByRole('group', { name: 'Cancel this schedule for good?' });
    fireEvent.keyDown(question, { key: 'Escape' });
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Cancel schedule' })).toHaveFocus();
    expect(calls('DELETE', '/api/v1/schedules/s1')).toHaveLength(0);

    await press('Cancel schedule');
    await press('Cancel schedule');
    expect(calls('DELETE', '/api/v1/schedules/s1')).toHaveLength(1);
    expect(screen.getByText(/No recurring posts yet/)).toBeInTheDocument();
  });

  it('says why a change was refused and keeps the schedule', async () => {
    refusals['PATCH /api/v1/schedules/s1/hitl'] = { status: 409, body: { detail: 'Already decided' } };
    await openTab(/Recurring Posts/);
    await press('Deny');
    expect(screen.getByText('Not denied: Already decided')).toBeInTheDocument();
    expect(screen.getByText('Monday notes')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Deny' })).toBeEnabled();
  });

  it('creates a schedule, showing the words of its cron expression first', async () => {
    schedules = [];
    await openTab(/^Recurring Posts$/);
    await press('New schedule');
    fireEvent.change(screen.getByLabelText('Text'), { target: { value: '  Hello  ' } });
    await press('Monday to Friday at 15:00 UTC');
    expect(screen.getByLabelText('Repeats (cron, in UTC)')).toHaveValue('0 15 * * MON-FRI');
    expect(screen.getByText('Thu 24 Dec 2026, 15:00 UTC')).toBeInTheDocument();

    await press('Create schedule');
    const [[, init]] = calls('POST', '/api/v1/schedules');
    expect(JSON.parse(init.body)).toEqual({
      cron_expr: '0 15 * * MON-FRI',
      action: 'social_post',
      payload: { platform: 'bluesky', text: 'Hello' },
      description: null,
    });
    expect(screen.queryByRole('form')).toBeNull();
    expect(screen.getByRole('region', { name: 'Waiting for approval' })).toHaveTextContent('Hello');
  });

  it('sends each platform the fields it needs', async () => {
    await openTab(/Recurring Posts/);
    await press('New schedule');
    fireEvent.change(screen.getByLabelText('Platform'), { target: { value: 'reddit' } });
    fireEvent.change(screen.getByLabelText('Subreddit'), { target: { value: 'r/mexico' } });
    fireEvent.change(screen.getByLabelText('Title'), { target: { value: 'Title' } });
    fireEvent.change(screen.getByLabelText('Text'), { target: { value: 'Body' } });
    fireEvent.change(screen.getByLabelText('Repeats (cron, in UTC)'), { target: { value: '0 9 1 * *' } });
    await press('Create schedule');
    const [[, init]] = calls('POST', '/api/v1/schedules');
    expect(JSON.parse(init.body).payload).toEqual({
      platform: 'reddit',
      subreddit: 'mexico',
      title: 'Title',
      body: 'Body',
    });
  });

  it('stops a form the worker could not run, and goes to the first problem', async () => {
    await openTab(/Recurring Posts/);
    await press('New schedule');
    fireEvent.change(screen.getByLabelText('Text'), { target: { value: '🌮'.repeat(256) } });
    fireEvent.change(screen.getByLabelText('Repeats (cron, in UTC)'), { target: { value: '0 25 * * *' } });
    await press('Create schedule');
    expect(calls('POST', '/api/v1/schedules')).toHaveLength(0);
    expect(screen.getByLabelText('Text')).toHaveFocus();
    expect(screen.getByLabelText('Text')).toBeInvalid();
    expect(screen.getByText('Shorten the text to 255 characters.')).toBeInTheDocument();
    expect(screen.getByText('Selva cannot read this: hour: 25 is outside 0-23.')).toBeInTheDocument();
  });

  it('keeps what was typed when the API refuses it, and when the form is closed', async () => {
    refusals['POST /api/v1/schedules'] = {
      status: 422,
      body: { detail: [{ loc: ['body', 'cron_expr'], msg: 'Value error, not today' }] },
    };
    const onClose = await openTab(/Recurring Posts/);
    await press('New schedule');
    fireEvent.change(screen.getByLabelText('Text'), { target: { value: 'Keep me' } });
    await press('Every Monday at 15:00 UTC');
    await press('Create schedule');
    expect(screen.getByRole('alert')).toHaveTextContent('The schedule was not created: not today');

    fireEvent.keyDown(screen.getByLabelText('Text'), { key: 'Escape' });
    expect(onClose).not.toHaveBeenCalled();
    await press('New schedule');
    expect(screen.getByLabelText('Text')).toHaveValue('Keep me');
  });

  it('warns when runs come faster than Selva posts', async () => {
    schedules = [schedule({ cron_expr: '*/10 * * * *' })];
    await openTab(/Recurring Posts/);
    expect(screen.getByText(/Some runs are less than 30 minutes apart/)).toBeInTheDocument();
  });

  it('tells people who are not administrators, without an empty list', async () => {
    refusals['GET /api/v1/schedules'] = { status: 403, body: { detail: 'Forbidden' } };
    await openTab(/^Recurring Posts$/);
    expect(screen.getByText(/Only administrators of your organization/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'New schedule' })).toBeNull();
    expect(screen.queryByText(/No recurring posts yet/)).toBeNull();
  });

  it('offers another try when the list cannot be loaded', async () => {
    refusals['GET /api/v1/schedules'] = { status: 500, body: { detail: 'Database is away' } };
    await openTab(/^Recurring Posts$/);
    expect(screen.getByText(/could not be loaded: Database is away/)).toBeInTheDocument();
    expect(screen.queryByText(/No recurring posts yet/)).toBeNull();
    refusals = {};
    await press('Try again');
    expect(screen.getByText('Monday notes')).toBeInTheDocument();
  });
});

describe('Scheduled posts', () => {
  it('shows the text, platform and account before approval, then approves', async () => {
    await openTab(/^Scheduled Posts \(1\)$/);
    const card = screen.getByRole('region', { name: 'Waiting for approval' });
    expect(card).toHaveTextContent('One-off post');
    expect(card).toHaveTextContent('Mastodon');
    expect(card).toHaveTextContent('heraldo');
    expect(card).toHaveTextContent('m.example');
    expect(card).toHaveTextContent('Mon 5 Jan 2099, 15:00 UTC');

    await press('Approve', card);
    const [[, init]] = calls('PATCH', '/api/v1/scheduled-actions/p1/hitl');
    expect(JSON.parse(init.body)).toEqual({ decision: 'approved' });
    expect(screen.getByText('Approved, queued')).toBeInTheDocument();
  });

  it('gives no buttons to people the API would refuse', async () => {
    refusals['GET /api/v1/schedules'] = { status: 403, body: { detail: 'Forbidden' } };
    await openTab(/Scheduled Posts/);
    expect(screen.getByText('One-off post')).toBeInTheDocument();
    expect(screen.getByText(/wait for an administrator of your organization/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Deny' })).toBeNull();
  });

  it('warns that an overdue post goes out at once', async () => {
    posts = [post({ scheduled_for: '2026-12-20T15:00:00Z' })];
    await openTab(/Scheduled Posts/);
    expect(screen.getByText(/sends it as soon as it is approved/)).toBeInTheDocument();
  });

  it('says why a decision was refused', async () => {
    refusals['PATCH /api/v1/scheduled-actions/p1/hitl'] = { status: 409, body: { detail: 'Already sent' } };
    await openTab(/Scheduled Posts/);
    await press('Approve');
    expect(screen.getByText('Not approved: Already sent')).toBeInTheDocument();
  });

  it('shows a waiting post older than the latest fifty', async () => {
    const sent = Array.from({ length: 50 }, (_, i) =>
      post({ id: `sent-${i}`, status: 'completed', hitl_status: 'approved' }),
    );
    posts = [...sent, post({ id: 'old', scheduled_for: '2026-01-05T15:00:00Z' })];
    await openTab(/^Scheduled Posts \(1\)$/);
    expect(screen.getByRole('region', { name: 'Waiting for approval' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Queued and past' })).toHaveTextContent('(50)');
  });

  async function openReview(platform: string) {
    await openTab(/^Import$/);
    return fillReview(platform);
  }

  async function fillReview(platform: string) {
    const pack = {
      sku_key: 'sku-1',
      audience: 'schools',
      ga_readiness: 'ga_ready',
      value_prop: 'Imported copy',
    };
    refusals['POST /api/v1/campaigns/import-tulana-pack'] = {
      status: 200,
      body: { accepted: [pack], rejected: [], dispatched_task_ids: [] },
    };
    fireEvent.change(screen.getByPlaceholderText(/sku_key/), {
      target: { value: JSON.stringify([pack]) },
    });
    await press('Import Tulana Pack');
    await press('Handoff & Feedback');
    fireEvent.change(screen.getByRole('combobox', { name: 'Platform' }), { target: { value: platform } });
    return screen.getByLabelText(/Draft variants/);
  }

  it.each([
    ['reddit', 'body'],
    ['mastodon', 'status'],
    ['bluesky', 'text'],
  ])('reviews only the first nonblank draft entered for the selected item on %s', async (platform, field) => {
    const route = '/api/v1/campaigns/schedule-social';
    const draft = await openReview(platform);
    await press('Submit for scheduling review');
    expect(calls('POST', route)).toHaveLength(0);
    const first = '¡Listo! 👋\nA---B';
    fireEvent.change(draft, {
      target: { value: ' --- \r\n\u200b\n---\n  ' + first + '  \n---\nSecond draft' },
    });
    await press('Submit for scheduling review');
    const requests = calls('POST', route);
    expect(requests).toHaveLength(1);
    const init = requests[0][1] as RequestInit;
    expect(init.headers).toMatchObject({ 'Idempotency-Key': 'schedule-social-ui:sku-1' });
    const body = JSON.parse(String(init.body));
    expect(body).toMatchObject({ sku_key: 'sku-1', platform, require_hitl: true });
    expect(body.posts).toHaveLength(1);
    expect(body.posts[0].payload[field]).toBe(first);
    expect(screen.getByText('Submitted for human review.')).toBeInTheDocument();
  });

  const submitted = {
    scheduled_for: '2026-12-23T20:07:30Z',
    payload: { sku_key: 'sku-1', platform: 'bluesky', text: 'New draft' },
  };

  it.each([201, 409])('ignores a late %s while another visit awaits review', async (status) => {
    const route = '/api/v1/campaigns/schedule-social';
    const replies: Array<(response: Response) => void> = [];
    apiFetchMock.mockImplementation((path: string, init?: RequestInit) => {
      if (path !== route) return api(path, init);
      return new Promise<Response>((resolve) => replies.push(resolve));
    });
    const visit = (open: boolean) => (
      <ToastProvider>
        <CampaignDashboard open={open} onClose={vi.fn()} />
      </ToastProvider>
    );
    const dashboard = render(visit(true));
    const submit = async (value: string) => {
      const field = await fillReview('bluesky');
      fireEvent.change(field, { target: { value } });
      await press('Submit for scheduling review');
    };

    await submit('New draft');
    dashboard.rerender(visit(false));
    dashboard.rerender(visit(true));
    await submit('Second draft');
    expect(replies).toHaveLength(2);
    const prior = status === 201
      ? json({ count: 1, created: [post(submitted)] }, 201)
      : json({ detail: 'Earlier review refused' }, 409);
    await act(async () => replies[0](prior));

    expect(screen.queryByText('Submitted for human review.')).not.toBeInTheDocument();
    expect(screen.queryByText('Earlier review refused')).not.toBeInTheDocument();
    expect(screen.getByLabelText(/Draft variants/)).toHaveValue('Second draft');
    expect(screen.getByRole('button', { name: 'Submit for scheduling review' })).toBeDisabled();
    await press('Submit for scheduling review');
    expect(calls('POST', route)).toHaveLength(2);

    await act(async () => replies[1](json({ detail: 'Current review refused' }, 409)));
    expect(screen.getByText('Current review refused')).toHaveAttribute('role', 'alert');
    expect(screen.getByLabelText(/Draft variants/)).toHaveValue('Second draft');
    expect(screen.getByRole('button', { name: 'Submit for scheduling review' })).toBeEnabled();
    expect(calls('POST', route)).toHaveLength(2);
  });

  it('keeps the chosen tab when the scheduled list finishes refreshing later', async () => {
    const field = await openReview('bluesky');
    fireEvent.change(field, { target: { value: 'New draft' } });
    const reads: Array<(response: Response) => void> = [];
    apiFetchMock.mockImplementation((path: string, init?: RequestInit) => {
      if (!path.startsWith('/api/v1/scheduled-actions')) return api(path, init);
      return new Promise<Response>((resolve) => reads.push(resolve));
    });
    await press('Submit for scheduling review');
    expect(reads).toHaveLength(2);
    await press('Import');
    await act(async () => reads.forEach((resolve) => resolve(json([]))));
    expect(screen.getByRole('button', { name: 'Import' })).toHaveAttribute('aria-current', 'page');
    expect(calls('POST', '/api/v1/campaigns/schedule-social')).toHaveLength(1);
  });

  it.each(['\u200b---\u200b', '\u200d\t---\u2060', '\u034f---\ufe0f', '\u200b---\n---\u200b'])(
    'ignores invisible padding on separator lines (%#)',
    async (separator) => {
      const route = '/api/v1/campaigns/schedule-social';
      const draft = await openReview('bluesky');
      fireEvent.change(draft, { target: { value: separator } });
      expect(screen.getByRole('button', { name: 'Submit for scheduling review' })).toBeDisabled();
      await press('Submit for scheduling review');
      expect(calls('POST', route)).toHaveLength(0);
      const first = 'Join 👩‍🔧\nA---B\n-\t--\n- --\u2028C\u2029D';
      fireEvent.change(draft, { target: { value: [separator, first, separator, 'Other'].join('\n') } });
      await press('Submit for scheduling review');
      const requests = calls('POST', route);
      expect(requests).toHaveLength(1);
      expect(JSON.parse(requests[0][1].body).posts[0].payload.text).toBe(first);
    },
  );

  it.each([
    ['missing rows', { count: 1 }],
    ['empty batch', { count: 0, created: [] }],
    ['missing item', { count: 1, created: [null] }],
    ['unidentified item', { count: 1, created: [post({ ...submitted, id: '' })] }],
    ['missing pending approval', { count: 1, created: [post({ ...submitted, hitl_status: null })] }],
    ['wrong date', { count: 1, created: [post({ payload: submitted.payload })] }],
    ['different text', { count: 1, created: [post({
      ...submitted, payload: { ...submitted.payload, text: 'Old draft' },
    })] }],
    ['different SKU', { count: 1, created: [post({
      ...submitted, payload: { ...submitted.payload, sku_key: 'sku-2' },
    })] }],
    ['different platform', { count: 1, created: [post({
      ...submitted, payload: { ...submitted.payload, platform: 'mastodon' },
    })] }],
    ['extra item', { count: 1, created: [post(submitted), post(submitted)] }],
  ])('keeps the draft without reporting a matching review for %s', async (_reason, body) => {
    const route = '/api/v1/campaigns/schedule-social';
    const draft = await openReview('bluesky');
    refusals['POST ' + route] = { status: 201, body };
    fireEvent.change(draft, { target: { value: 'New draft' } });
    await press('Submit for scheduling review');
    expect(calls('POST', route)).toHaveLength(1);
    expect(screen.queryByText('Submitted for human review.')).toBeNull();
    expect(screen.getByText(/Could not confirm this draft/)).toBeInTheDocument();
    expect(screen.getByLabelText(/Draft variants/)).toHaveValue('New draft');
  });

  it.each([
    ['bluesky', 255],
    ['mastodon', 418],
  ])('does not queue a %s post that is too long to send', async (platform, limit) => {
    const queued = () => calls('POST', '/api/v1/campaigns/schedule-social');
    const draft = await openReview(platform);

    fireEvent.change(draft, { target: { value: 'x'.repeat(limit + 1) } });
    await press('Submit for scheduling review');
    const reason = `Shorten the first draft to ${limit} characters. It has ${limit + 1}.`;
    expect(screen.getByText(reason)).toBeInTheDocument();
    expect(queued()).toHaveLength(0);

    fireEvent.change(draft, { target: { value: 'x'.repeat(limit) } });
    await press('Submit for scheduling review');
    expect(queued()).toHaveLength(1);
  });

  it('does not call a failed load an empty list', async () => {
    refusals['GET /api/v1/scheduled-actions'] = { status: 500, body: { detail: 'Database is away' } };
    await openTab(/Scheduled Posts/);
    expect(screen.getByText(/could not be loaded: Database is away/)).toBeInTheDocument();
    expect(screen.queryByText(/No scheduled posts yet/)).toBeNull();
  });
});

describe('Campaign email authorization', () => {
  it('explains a refusal instead of showing an empty queue', async () => {
    apiFetchMock.mockImplementation(async (path: string, init?: RequestInit) =>
      path.includes('campaign') ? json({ detail: 'Forbidden' }, 403) : api(path, init),
    );
    await openTab(/^Authorize$/);
    await waitFor(() =>
      expect(screen.getByText(/Only Selva platform administrators/)).toBeInTheDocument(),
    );
    expect(screen.queryByText(/No campaigns are waiting/)).toBeNull();
  });
});
