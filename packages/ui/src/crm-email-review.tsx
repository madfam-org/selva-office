import { useCallback, useState } from 'react';
import type { ApprovalRequest } from '@selva/shared-types';

type Review =
  { complete: false } | { complete: true; recipient: string; subject: string; body: string };

const hasText = (value: unknown): value is string =>
  typeof value === 'string' && value.trim().length > 0;

/** Legacy drafts need review too, but only a complete current draft can be approved. */
export function crmEmailReview(request: ApprovalRequest): Review | undefined {
  const p = request.payload;
  if (!p || typeof p !== 'object') return undefined;
  if (
    p.review_kind !== 'crm_email' &&
    !(p.action === 'email' && (p.category === 'email_send' || 'draft_content' in p))
  ) {
    return undefined;
  }
  if (
    p.preview_required === true ||
    request.actionCategory !== 'email_send' ||
    p.review_kind !== 'crm_email' ||
    p.action !== 'email' ||
    p.category !== 'email_send' ||
    p.action_category !== 'email_send' ||
    !hasText(p.recipient) ||
    !hasText(p.subject) ||
    !hasText(p.draft_content) ||
    !hasText(p.task_id) ||
    !hasText(p.reasoning)
  ) {
    return { complete: false };
  }
  return { complete: true, recipient: p.recipient, subject: p.subject, body: p.draft_content };
}

export const CRM_EMAIL_FEEDBACK_HELP =
  'To request edits, enter feedback and choose Deny. Clear feedback to approve.';

/** A lost response can follow a recorded decision. Only a positive acknowledgement confirms it. */
export function useCrmEmailDecision() {
  const [unconfirmed, setUnconfirmed] = useState<ReadonlySet<string>>(() => new Set());
  const submitEmail = useCallback(async (id: string, submit: () => unknown) => {
    let confirmed = false;
    try {
      confirmed = (await submit()) === true;
    } catch {
      // The decision may already have been recorded.
    }
    setUnconfirmed((previous) => {
      if (confirmed && !previous.has(id)) return previous;
      const next = new Set(previous);
      if (confirmed) next.delete(id);
      else next.add(id);
      return next;
    });
    return confirmed;
  }, []);

  const emailNotice = (id: string) =>
    unconfirmed.has(id) ? (
      <p role="alert" className="my-2 font-sans text-sm leading-relaxed text-amber-300">
        Decision unconfirmed. Check the recorded decision before trying again.
      </p>
    ) : null;

  return { submitEmail, emailNotice };
}

export function CrmEmailPreview({ review }: { review: Review }) {
  if (!review.complete) {
    return (
      <p className="my-3 font-sans text-sm leading-relaxed text-amber-300">
        This email draft is incomplete. Approval requires the full preview.
      </p>
    );
  }

  return (
    <section
      aria-label="CRM email draft"
      tabIndex={0}
      className="my-3 min-w-0 font-sans text-sm leading-relaxed text-slate-100 [overflow-wrap:anywhere] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-300"
    >
      <h3 className="font-semibold">Email draft</h3>
      <p className="text-slate-300">
        Source text before the platform adds branding and a signature.
      </p>
      <dl className="mt-3 space-y-2">
        <div>
          <dt className="font-mono text-xs text-slate-300">To</dt>
          <dd dir="ltr" className="whitespace-pre-wrap">
            {review.recipient}
          </dd>
        </div>
        <div>
          <dt className="font-mono text-xs text-slate-300">Subject</dt>
          <dd dir="auto" className="whitespace-pre-wrap font-semibold">
            {review.subject}
          </dd>
        </div>
        <div>
          <dt className="font-mono text-xs text-slate-300">Message</dt>
          <dd dir="auto" className="whitespace-pre-wrap">
            {review.body}
          </dd>
        </div>
      </dl>
    </section>
  );
}
