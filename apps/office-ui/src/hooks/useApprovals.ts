'use client';

import { useState, useCallback } from 'react';
import type {
  ActionCategory,
  ApprovalRequest,
  WireApprovalAction,
  WireApprovalRequest,
} from '@selva/shared-types';
import { crmEmailReview } from '@selva/ui';
import { useLiveSocket } from '@/hooks/useLiveSocket';
import { apiFetch, isDemo } from '@/lib/api';

// ---------------------------------------------------------------------------
// Wire → domain conversion
// ---------------------------------------------------------------------------
//
// The WS messages `approval_request` and `approval_resolved` carry the
// snake_case `nexus_api__routers__approvals__ApprovalRequestResponse`
// schema (see `apps/nexus-api/nexus_api/routers/approvals.py:158` —
// payload is `_approval_to_response(...).model_dump(mode="json")`).
// Components (ApprovalPanel, SimplifiedView) consume the camelCase domain
// `ApprovalRequest`. Convert at the boundary so the cast actually
// matches the shape on the wire — the previous `as ApprovalRequest` cast
// silently produced an object whose camelCase getters were all undefined,
// which the components rendered as blank cells.
//
const URGENCY_VALUES = ['low', 'medium', 'high', 'critical'] as const;
type Urgency = (typeof URGENCY_VALUES)[number];

function normalizeUrgency(raw: string): Urgency {
  return (URGENCY_VALUES as readonly string[]).includes(raw)
    ? (raw as Urgency)
    : 'medium';
}

function approvalRequestFromWire(wire: WireApprovalRequest): ApprovalRequest {
  const agentName = wire.agent_name?.trim() || wire.agent_id.slice(0, 8);
  return {
    id: wire.id,
    agentId: wire.agent_id,
    agentName,
    actionCategory: wire.action_category as ActionCategory,
    actionType: wire.action_type,
    payload: wire.payload,
    diff: wire.diff ?? undefined,
    reasoning: wire.reasoning,
    urgency: normalizeUrgency(wire.urgency),
    createdAt: wire.created_at,
  };
}

function resolveWsBaseUrl(): string {
  if (process.env.NEXT_PUBLIC_APPROVALS_WS_URL) return process.env.NEXT_PUBLIC_APPROVALS_WS_URL;
  const apiUrl = process.env.NEXT_PUBLIC_API_URL;
  if (apiUrl) return apiUrl.replace(/^http/, 'ws') + '/api/v1/approvals/ws';
  return 'ws://localhost:4300/api/v1/approvals/ws';
}
const WS_BASE_URL = resolveWsBaseUrl();

interface ApprovalsState {
  pendingApprovals: ApprovalRequest[];
  approve: (
    requestId: string,
    feedback?: string,
    reviewedEmail?: ApprovalRequest,
  ) => Promise<boolean>;
  deny: (requestId: string, feedback?: string) => Promise<boolean>;
  connected: boolean;
}

interface WSMessage {
  type: string;
  payload: unknown;
}

/**
 * React hook for the approval queue.
 * Connects to the nexus-api WebSocket, listens for approval_request events,
 * and provides approve/deny actions.
 */
export function useApprovals(): ApprovalsState {
  const demo = isDemo();
  const [pendingApprovals, setPendingApprovals] = useState<ApprovalRequest[]>([]);

  async function loadCrmPreview(stub: ApprovalRequest) {
    try {
      const response = await apiFetch('/api/v1/approvals/' + encodeURIComponent(stub.id), {
        method: 'GET',
        cache: 'no-store',
      });
      if (!response.ok) return;
      const detail = (await response.json()) as WireApprovalRequest;
      if (
        isDemo() ||
        detail.status !== 'pending' ||
        detail.id !== stub.id ||
        detail.agent_id !== stub.agentId ||
        detail.action_category !== stub.actionCategory ||
        detail.action_type !== stub.actionType
      )
        return;

      const request = { ...stub, payload: detail.payload };
      if (!crmEmailReview(request)?.complete) return;
      // Match the object, not just its ID. A replacement or resolution wins.
      setPendingApprovals((prev) =>
        prev.includes(stub) ? prev.map((item) => (item === stub ? request : item)) : prev,
      );
    } catch {
      // A failed private read leaves the redacted request deny-only.
    }
  }

  // Only incoming events start reads. Never refetch on render or state changes.
  function receiveApproval(wire: WireApprovalRequest) {
    const request = approvalRequestFromWire(wire);
    if (
      !demo &&
      wire.status === 'pending' &&
      request.payload?.review_kind === 'crm_email' &&
      request.payload.preview_required === true
    ) {
      void loadCrmPreview(request);
    }
    return request;
  }

  const live = useLiveSocket('approvals', WS_BASE_URL, {
    enabled: !demo,
    onMessage: (data, send) => {
      const message = data as WSMessage;

      switch (message.type) {
        case 'approval_request': {
          const request = receiveApproval(message.payload as WireApprovalRequest);
          setPendingApprovals((prev) => {
            const prior = prev.find((a) => a.id === request.id);
            if (prior) {
              // A replacement must invalidate any open review of the earlier draft.
              if (!crmEmailReview(prior) && !crmEmailReview(request)) return prev;
              return prev.map((item) => (item === prior ? request : item));
            }
            return [...prev, request];
          });
          break;
        }

        case 'approval_resolved': {
          // Server broadcasts the same `ApprovalRequestResponse` shape
          // (the now-resolved record). Filter by `id`, not the legacy
          // camelCase `requestId` field that never existed on the wire.
          const resolved = message.payload as WireApprovalRequest;
          setPendingApprovals((prev) => prev.filter((a) => a.id !== resolved.id));
          break;
        }

        case 'approval_batch': {
          const wireBatch = message.payload as WireApprovalRequest[];
          setPendingApprovals(wireBatch.map(receiveApproval));
          break;
        }

        case 'ping': {
          // Respond to keep-alive
          send({ type: 'pong' });
          break;
        }
      }
    },
  });
  const connected = demo || live;

  const sendDecision = useCallback(
    async (
      requestId: string,
      decision: 'approve' | 'deny',
      feedback?: string,
      reviewedEmail?: ApprovalRequest,
    ): Promise<boolean> => {
      const body: WireApprovalAction = {};
      if (decision === 'approve') {
        const pending = pendingApprovals.find((item) => item.id === requestId);
        const email = pending && crmEmailReview(pending);
        if (email || reviewedEmail) {
          if (!email?.complete || pending !== reviewedEmail || feedback?.trim()) return false;
          body.reviewed_crm_email = true;
        }
      }
      if (feedback !== undefined) {
        body.feedback = feedback;
      }

      try {
        const res = await apiFetch(`/api/v1/approvals/${requestId}/${decision}`, {
          method: 'POST',
          body: JSON.stringify(body),
        });

        if (res.ok) {
          // Optimistically remove from pending -- the WS will also broadcast the
          // resolution, but removing immediately gives a snappy UI.
          setPendingApprovals((prev) => prev.filter((a) => a.id !== requestId));

          // PostHog analytics
          try {
            const { trackEvent } = await import('@/lib/analytics/posthog');
            trackEvent('selva_approval_responded', { action: decision, request_id: requestId });
          } catch {
            // analytics failure should not affect approval flow
          }

          return true;
        }
        return false;
      } catch {
        return false;
      }
    },
    [pendingApprovals],
  );

  const approve = useCallback(
    async (
      requestId: string,
      feedback?: string,
      reviewedEmail?: ApprovalRequest,
    ): Promise<boolean> => {
      return sendDecision(requestId, 'approve', feedback, reviewedEmail);
    },
    [sendDecision],
  );

  const deny = useCallback(
    async (requestId: string, feedback?: string): Promise<boolean> => {
      return sendDecision(requestId, 'deny', feedback);
    },
    [sendDecision],
  );

  return {
    pendingApprovals,
    approve,
    deny,
    connected,
  };
}
