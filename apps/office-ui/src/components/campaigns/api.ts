import { apiFetch } from '@/lib/api';

import type {
  CampaignSocialScheduleRequest,
  CrmCampaignHandoffRequest,
  CrmCampaignHandoffResponse,
  HitlDecision,
  Schedule,
  ScheduleCreate,
  ScheduledActionBatchResponse,
  ScheduledActionRow,
  TulanaFeedbackRequest,
  TulanaFeedbackResponse,
  TulanaImportRequest,
  TulanaImportResponse,
} from './types';

/** A refused request. `status` tells "not allowed" (403) from "went wrong". */
export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

/** The reason in an error body: text, `{ message }`, or a list of field errors (422). */
function errorDetail(body: unknown): string | null {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item: { msg?: unknown }) => item?.msg)
      .filter((msg): msg is string => typeof msg === 'string')
      .map((msg) => msg.replace(/^Value error, /, ''));
    return messages.join('; ') || null;
  }
  const message = (detail as { message?: unknown } | null | undefined)?.message;
  return typeof message === 'string' ? message : null;
}

async function throwIfRefused(response: Response): Promise<void> {
  if (response.ok) return;
  const body: unknown = await response.json().catch(() => null);
  throw new ApiError(
    errorDetail(body) ?? `${response.status} ${response.statusText}`.trim(),
    response.status,
  );
}

async function parseOrThrow<T>(response: Response): Promise<T> {
  await throwIfRefused(response);
  return (await response.json()) as T;
}

export async function importTulanaPacks(
  body: TulanaImportRequest,
  idempotencyKey?: string,
): Promise<TulanaImportResponse> {
  const headers: Record<string, string> = {};
  if (idempotencyKey) headers['Idempotency-Key'] = idempotencyKey;
  const r = await apiFetch('/api/v1/campaigns/import-tulana-pack', {
    method: 'POST',
    headers,
    body: JSON.stringify(body),
  });
  return parseOrThrow<TulanaImportResponse>(r);
}

export async function crmCampaignHandoff(
  body: CrmCampaignHandoffRequest,
  idempotencyKey?: string,
): Promise<CrmCampaignHandoffResponse> {
  const headers: Record<string, string> = {};
  if (idempotencyKey) headers['Idempotency-Key'] = idempotencyKey;
  const r = await apiFetch('/api/v1/campaigns/crm-handoff', {
    method: 'POST',
    headers,
    body: JSON.stringify(body),
  });
  return parseOrThrow<CrmCampaignHandoffResponse>(r);
}

export async function scheduleCampaignSocial(
  body: CampaignSocialScheduleRequest,
  idempotencyKey?: string,
): Promise<ScheduledActionBatchResponse> {
  const headers: Record<string, string> = {};
  if (idempotencyKey) headers['Idempotency-Key'] = idempotencyKey;
  const r = await apiFetch('/api/v1/campaigns/schedule-social', {
    method: 'POST',
    headers,
    body: JSON.stringify(body),
  });
  return parseOrThrow<ScheduledActionBatchResponse>(r);
}

export async function pushTulanaFeedback(
  body: TulanaFeedbackRequest,
  idempotencyKey?: string,
): Promise<TulanaFeedbackResponse> {
  const headers: Record<string, string> = {};
  if (idempotencyKey) headers['Idempotency-Key'] = idempotencyKey;
  const r = await apiFetch('/api/v1/campaigns/tulana-feedback', {
    method: 'POST',
    headers,
    body: JSON.stringify(body),
  });
  return parseOrThrow<TulanaFeedbackResponse>(r);
}

export async function listScheduledActions(
  status?: string,
  limit?: number,
): Promise<ScheduledActionRow[]> {
  const params = new URLSearchParams();
  if (status) params.set('status', status);
  if (limit) params.set('limit', String(limit));
  const query = params.toString();
  const r = await apiFetch(`/api/v1/scheduled-actions${query ? `?${query}` : ''}`);
  return parseOrThrow<ScheduledActionRow[]>(r);
}

export async function updateScheduledActionHitl(
  actionId: string,
  decision: HitlDecision,
): Promise<ScheduledActionRow> {
  const r = await apiFetch(`/api/v1/scheduled-actions/${actionId}/hitl`, {
    method: 'PATCH',
    body: JSON.stringify({ decision }),
  });
  return parseOrThrow<ScheduledActionRow>(r);
}

// -- Recurring schedules (administrators of the organization) -----------------

export async function listSchedules(): Promise<Schedule[]> {
  return parseOrThrow<Schedule[]>(await apiFetch('/api/v1/schedules'));
}

export async function createSchedule(body: ScheduleCreate): Promise<Schedule> {
  const r = await apiFetch('/api/v1/schedules', { method: 'POST', body: JSON.stringify(body) });
  return parseOrThrow<Schedule>(r);
}

export async function decideSchedule(id: string, decision: HitlDecision): Promise<Schedule> {
  const r = await apiFetch(`/api/v1/schedules/${encodeURIComponent(id)}/hitl`, {
    method: 'PATCH',
    body: JSON.stringify({ decision }),
  });
  return parseOrThrow<Schedule>(r);
}

export async function cancelSchedule(id: string): Promise<void> {
  await throwIfRefused(
    await apiFetch(`/api/v1/schedules/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  );
}

// -- PhyndCRM campaign authorizations (owner money-gate) ----------------------

export async function listPendingAuthorizations(): Promise<
  import('./types').PendingAuthorizationRow[]
> {
  const r = await apiFetch('/api/v1/campaigns/authorizations/pending');
  const body = await parseOrThrow<{ pending: import('./types').PendingAuthorizationRow[] }>(r);
  return body.pending;
}

export async function getAuthorizationPreview(
  authorizationId: string,
): Promise<import('./types').AuthorizationPreview> {
  const r = await apiFetch(
    `/api/v1/campaigns/authorizations/${encodeURIComponent(authorizationId)}/preview`,
  );
  return parseOrThrow<import('./types').AuthorizationPreview>(r);
}

export async function decideAuthorization(
  authorizationId: string,
  decision: 'authorized' | 'rejected',
  note?: string,
): Promise<import('./types').AuthorizationRecord> {
  const r = await apiFetch(
    `/api/v1/campaigns/authorizations/${encodeURIComponent(authorizationId)}/decide`,
    { method: 'POST', body: JSON.stringify({ decision, note: note || undefined }) },
  );
  return parseOrThrow<import('./types').AuthorizationRecord>(r);
}

export async function requestFreshAuthorization(
  campaignId: string,
): Promise<import('./types').AuthorizationRecord> {
  const r = await apiFetch('/api/v1/campaigns/authorizations/request', {
    method: 'POST',
    body: JSON.stringify({ campaign_id: campaignId }),
  });
  return parseOrThrow<import('./types').AuthorizationRecord>(r);
}
