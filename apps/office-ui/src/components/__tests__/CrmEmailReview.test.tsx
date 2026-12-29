import { act, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ApprovalModal, crmEmailReview } from '@selva/ui';
import { useApprovals } from '@/hooks/useApprovals';
import { ApprovalPanel } from '../ApprovalPanel';
import { SimplifiedView } from '../SimplifiedView';

let receive: (data: unknown) => void;
const post = vi.hoisted(() => vi.fn());
vi.mock('@/hooks/useLiveSocket', () => ({
  useLiveSocket: (_channel: string, _url: string, handlers: { onMessage: typeof receive }) => {
    receive = handlers.onMessage;
    return true;
  },
}));
vi.mock('@/lib/api', () => ({ apiFetch: post, isDemo: () => false }));
vi.mock('@/lib/analytics/posthog', () => ({ trackEvent: vi.fn() }));
vi.mock('@/game/PhaserGame', () => ({ gameEventBus: { emit: vi.fn() } }));

const draft = {
  action: 'email',
  action_category: 'email_send',
  category: 'email_send',
  review_kind: 'crm_email',
  recipient: 'preview@example.invalid',
  subject: 'Review the <draft> & details',
  draft_content: '<b>Source</b>\n' + 'unbroken'.repeat(50) + '\nEnd of draft',
  task_id: 'task',
  reasoning: 'Review before sending',
};

function setup(payload: Record<string, unknown>) {
  post.mockReset().mockResolvedValue({ ok: true });
  const { result } = renderHook(() => useApprovals());
  const push = (fields: Record<string, unknown>) =>
    act(() =>
      receive({
        type: 'approval_request',
        payload: {
          id: 'pending',
          agent_id: 'assistant',
          action_category: 'email_send',
          action_type: 'email_send',
          reasoning: 'Review before sending',
          urgency: 'medium',
          created_at: new Date().toISOString(),
          payload: fields,
        },
      }),
    );
  push(payload);
  const { pendingApprovals, approve, deny } = result.current;
  const request = pendingApprovals[0]!;
  const props = { pendingApprovals, onApprove: approve, onDeny: deny };
  return { request, props, push, result };
}

const surfaces = ['queue', 'simplified', 'modal'] as const;
function display(surface: (typeof surfaces)[number], payload: Record<string, unknown>) {
  const { request, props } = setup(payload);
  if (surface === 'queue') {
    render(<ApprovalPanel {...props} open connected onClose={vi.fn()} />);
    expect(screen.getByRole('button', { name: 'Approve email' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: /email draft/i }));
  } else if (surface === 'simplified') {
    render(
      <SimplifiedView
        {...props}
        departments={[]}
        chatMessages={[]}
        onSendChat={vi.fn()}
        onDispatchTask={vi.fn()}
        onToggleViewMode={vi.fn()}
        colyseusConnected
        approvalsConnected
      />,
    );
  } else {
    render(<ApprovalModal {...props} open request={request} onOpenChange={vi.fn()} />);
  }
}

it('starts the email dialog at its heading and returns keyboard focus when closed', async () => {
  const { request, props } = setup(draft);
  const opener = document.createElement('button');
  document.body.append(opener);
  try {
    opener.focus();
    const dialog = render(
      <ApprovalModal {...props} open request={request} onOpenChange={vi.fn()} />,
    );
    expect(screen.getByRole('heading', { name: 'Approval Required' })).toHaveFocus();
    dialog.unmount();
    await waitFor(() => expect(opener).toHaveFocus());
    expect(post).not.toHaveBeenCalled();
  } finally {
    opener.remove();
  }
});

describe.each(surfaces)('CRM email review in the %s', (surface) => {
  it('shows the complete escaped source and acknowledges only a deliberate approval', async () => {
    display(surface, draft);
    const preview = screen.getByRole('region', { name: 'CRM email draft' });
    expect(preview.tabIndex).toBe(0);
    preview.focus();
    expect(preview).toHaveFocus();
    expect(preview).toHaveTextContent(/before the platform adds branding and a signature/i);
    expect([...preview.querySelectorAll('dd')].map((el) => el.textContent)).toEqual([
      draft.recipient,
      draft.subject,
      draft.draft_content,
    ]);
    expect(preview.querySelector('b, draft')).toBeNull();
    const approve = screen.getByRole('button', { name: 'Approve email' });
    approve.focus();
    expect(approve).toHaveFocus();
    expect(post).not.toHaveBeenCalled();
    await act(async () => {
      fireEvent.click(approve);
    });
    expect(post).toHaveBeenCalledTimes(1);
    const [url, init] = post.mock.calls[0]!;
    expect(url).toMatch(/\/approve$/);
    expect(JSON.parse(init.body)).toEqual({
      reviewed_crm_email: true,
      ...(surface === 'modal' ? { feedback: '' } : {}),
    });
  });

  it.each(['approve', 'deny'])('reports an unconfirmed %s without retrying', async (choice) => {
    display(surface, draft);
    if (choice === 'approve') post.mockRejectedValueOnce(new Error('offline'));
    else post.mockResolvedValueOnce({ ok: false });
    const button = screen.getByRole('button', {
      name: choice === 'approve' ? /^approve email/i : /^deny/i,
    });
    await act(async () => {
      fireEvent.click(button);
    });
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Check the recorded decision before trying again',
    );
    expect(post).toHaveBeenCalledTimes(1);
  });

  it('keeps denial available when a draft is incomplete', async () => {
    display(surface, { ...draft, subject: '   ' });
    expect(screen.getByText(/email draft is incomplete/i)).toBeVisible();
    const approve = screen.getByRole('button', { name: 'Approve email' });
    expect(approve).toBeDisabled();
    fireEvent.click(approve);
    expect(post).not.toHaveBeenCalled();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /^deny/i }));
    });
    expect(post).toHaveBeenCalledTimes(1);
    const [url, init] = post.mock.calls[0]!;
    expect(url).toMatch(/\/deny$/);
    expect(JSON.parse(init.body)).not.toHaveProperty('reviewed_crm_email');
  });
});

it('blocks legacy drafts and refuses missing or malformed review fields', () => {
  const { request } = setup(draft);
  for (const key of Object.keys(draft)) {
    for (const value of [undefined, ' ', false, []]) {
      expect(crmEmailReview({ ...request, payload: { ...draft, [key]: value } })).toEqual({
        complete: false,
      });
    }
  }
  expect(crmEmailReview({ ...request, actionCategory: 'api_call' })).toEqual({ complete: false });
  for (const old of [
    { action: 'email', category: 'email_send' },
    { action: 'email', draft_content: 'text' },
  ]) {
    expect(crmEmailReview({ ...request, payload: old })).toEqual({ complete: false });
  }
});

it('refuses implicit approval, an earlier draft and an incomplete replacement', async () => {
  const { request, result, push } = setup(draft);
  expect(await result.current.approve(request.id)).toBe(false);
  push({ ...draft, subject: 'Revised subject' });
  expect(await result.current.approve(request.id, undefined, request)).toBe(false);
  push({ ...draft, recipient: '' });
  expect(
    await result.current.approve(request.id, undefined, result.current.pendingApprovals[0]),
  ).toBe(false);
  expect(post).not.toHaveBeenCalled();
});

it('keeps ordinary email approvals on their existing contract', async () => {
  const { request, result } = setup({ action: 'email' });
  expect(crmEmailReview(request)).toBeUndefined();
  await act(async () => {
    await result.current.approve(request.id, 'Reviewed');
  });
  expect(JSON.parse(post.mock.calls[0]![1].body)).toEqual({ feedback: 'Reviewed' });
});

describe.each(['queue', 'modal'] as const)('CRM edits in the %s', (surface) => {
  it('allows only denial with feedback, keeping the text on an inconclusive response', async () => {
    display(surface, draft);
    const field = screen.getByRole('textbox', { name: /feedback/i });
    const approve = screen.getByRole('button', { name: 'Approve email' });
    const deny = screen.getByRole('button', { name: /^deny/i });
    expect(screen.getByText(/to request edits/i)).toBeVisible();
    fireEvent.change(field, { target: { value: '   ' } });
    expect(approve).toBeEnabled();
    const edits = 'Please correct the draft.';
    fireEvent.change(field, { target: { value: edits } });
    expect(approve).toBeDisabled();
    fireEvent.click(approve);
    expect(post).not.toHaveBeenCalled();
    expect(deny).toBeEnabled();
    post.mockResolvedValueOnce({ ok: false });
    await act(async () => {
      fireEvent.click(deny);
    });
    expect(post).toHaveBeenCalledTimes(1);
    const [url, init] = post.mock.calls[0]!;
    expect(url).toMatch(/\/deny$/);
    expect(JSON.parse(init.body)).toEqual({ feedback: edits });
    expect(field).toHaveValue(edits);
    expect(approve).toBeDisabled();
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Check the recorded decision before trying again',
    );
    fireEvent.change(field, { target: { value: '' } });
    expect(approve).toBeEnabled();
  });
});

it('refuses nonblank approval feedback even when the reviewed object matches', async () => {
  const { request, result } = setup(draft);
  expect(await result.current.approve(request.id, '  Please edit  ', request)).toBe(false);
  expect(post).not.toHaveBeenCalled();
});
