'use client';

import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type FC } from 'react';
import { CloseButton } from '@selva/ui';
import type { TaskBoardItem } from '@selva/shared-types';

import { CampaignAuthorizations } from '@/components/campaigns/CampaignAuthorizations';
import { RecurringSchedules } from '@/components/campaigns/RecurringSchedules';
import { lengthOf, TEXT_LIMITS } from '@/components/campaigns/post';
import { isWaiting, ScheduledPosts } from '@/components/campaigns/ScheduledPosts';
import { TulanaReadinessBadge } from '@/components/campaigns/TulanaReadinessBadge';
import type {
  ScheduledActionBatchResponse,
  SocialPlatform,
  TulanaSkuCampaignPack,
} from '@/components/campaigns/types';
import { gameEventBus } from '@/game/PhaserGame';
import { useCampaigns, parseTulanaImportJson } from '@/hooks/useCampaigns';
import { useScheduledActions } from '@/hooks/useScheduledActions';
import { useSchedules } from '@/hooks/useSchedules';
import { useTaskBoard } from '@/hooks/useTaskBoard';
import { useFocusTrap } from '@/hooks/useFocusTrap';
import { useToast } from '@/hooks/useToast';
import { EVENT_CHAT_FOCUS } from '@/lib/constants';

function firstReviewDraft(text: string): string | undefined {
  let start = 0;
  let hasText = false;
  for (const { 0: line, index } of text.matchAll(/[^\r\n\u2028\u2029]+/gu)) {
    // Ignore padding when recognizing separators, but preserve the original draft and joined emoji.
    const visible = line
      .replace(/(?!\s)[\p{Cc}\p{Cf}\p{Default_Ignorable_Code_Point}]/gu, '')
      .trim();
    if (visible === '---') {
      if (hasText) return text.slice(start, index).trim();
      start = index + line.length;
    } else if (visible) {
      hasText = true;
    }
  }
  return hasText ? text.slice(start).trim() : undefined;
}

function confirmsReview(
  batch: ScheduledActionBatchResponse,
  when: Date,
  expected: Record<string, unknown>,
): boolean {
  if (batch.count !== 1 || !Array.isArray(batch.created) || batch.created.length !== 1) return false;
  const row = batch.created[0];
  if (!row || typeof row.id !== 'string' || !row.id.trim() || row.action_type !== 'social_post') {
    return false;
  }
  if (row.status !== 'pending' || row.hitl_status !== 'pending') return false;
  if (typeof row.scheduled_for !== 'string' || Date.parse(row.scheduled_for) !== when.getTime()) {
    return false;
  }
  const actual = row.payload;
  return (
    !!actual &&
    Object.keys(actual).length === Object.keys(expected).length &&
    Object.entries(expected).every(([key, value]) => actual[key] === value)
  );
}

interface CampaignDashboardProps {
  open: boolean;
  onClose: () => void;
}

type TabId = 'import' | 'tasks' | 'scheduled' | 'recurring' | 'actions' | 'authorize';

const TABS: { id: TabId; label: string }[] = [
  { id: 'import', label: 'Import' },
  { id: 'tasks', label: 'Campaign Tasks' },
  { id: 'scheduled', label: 'Scheduled Posts' },
  { id: 'recurring', label: 'Recurring Posts' },
  { id: 'actions', label: 'Handoff & Feedback' },
  { id: 'authorize', label: 'Authorize' },
];

function campaignTasksFromBoard(board: ReturnType<typeof useTaskBoard>['board']): TaskBoardItem[] {
  if (!board) return [];
  const items: TaskBoardItem[] = [];
  for (const column of Object.values(board.columns)) {
    for (const task of column) {
      if (task.labels?.includes('campaign')) items.push(task);
    }
  }
  return items.sort(
    (a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime(),
  );
}

export const CampaignDashboard: FC<CampaignDashboardProps> = ({ open, onClose }) => {
  const trapRef = useFocusTrap<HTMLDivElement>(open);
  const { addToast } = useToast();
  const [tab, setTab] = useState<TabId>('import');
  const [importJson, setImportJson] = useState('');
  const [allowBlocked, setAllowBlocked] = useState(false);
  const [requestPlanning, setRequestPlanning] = useState(false);
  const planningHint = useId();
  const exportHint = useId();
  const skuRef = useRef<HTMLSelectElement>(null);
  const textHint = useId();
  const reviewHint = useId();
  const [selectedSku, setSelectedSku] = useState<string>();
  const [textOwner, setTextOwner] = useState<TulanaSkuCampaignPack | null>(null);
  const [draftVariants, setDraftVariants] = useState('');
  const [socialPlatform, setSocialPlatform] = useState<SocialPlatform>('reddit');
  const [redditSubreddit, setRedditSubreddit] = useState('selva');
  const [feedbackSummary, setFeedbackSummary] = useState('');

  const {
    status: campaignStatus,
    error: campaignError,
    lastImport,
    lastHandoff,
    importPacks,
    submitSchedule,
    submitFeedback,
    reset: resetCampaigns,
  } = useCampaigns();

  // Never resolve a previous selection against a replacement import by SKU alone.
  const accepted = lastImport?.accepted ?? [];
  const activeSku = selectedSku ?? accepted[0]?.sku_key ?? '';
  const matches = accepted.filter((pack) => pack.sku_key === activeSku);
  const selectedPack = matches.length === 1 ? matches[0] : null;
  const previousText =
    Boolean(draftVariants || feedbackSummary) && (!selectedPack || textOwner !== selectedPack);
  const actionBlocked = !selectedPack || previousText || campaignStatus === 'loading';
  const reviewDraft = useMemo(() => {
    if (actionBlocked || textOwner !== selectedPack) return;
    return firstReviewDraft(draftVariants);
  }, [actionBlocked, textOwner, selectedPack, draftVariants]);

  const { board, refresh: refreshBoard } = useTaskBoard();
  const {
    actions,
    loading: actionsLoading,
    error: actionsError,
    decide: decideAction,
    refresh: refreshActions,
  } = useScheduledActions();
  const schedules = useSchedules(open);

  const campaignTasks = useMemo(() => campaignTasksFromBoard(board), [board]);
  const waiting: Partial<Record<TabId, number>> = {
    scheduled: actions.filter(isWaiting).length,
    recurring: schedules.schedules.filter((s) => s.hitl_status === 'pending').length,
  };

  useEffect(() => {
    if (open) {
      gameEventBus.emit(EVENT_CHAT_FOCUS, true);
      return () => {
        gameEventBus.emit(EVENT_CHAT_FOCUS, false);
      };
    }
    return undefined;
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const handler = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [open, onClose]);

  useLayoutEffect(() => {
    if (!open) {
      setTab('import');
      setImportJson('');
      setRequestPlanning(false);
      setSelectedSku(undefined);
      setTextOwner(null);
      setDraftVariants('');
      setFeedbackSummary('');
      resetCampaigns();
    }
  }, [open, resetCampaigns]);

  const handleImport = useCallback(async () => {
    setRequestPlanning(false);
    let packs: TulanaSkuCampaignPack[];
    try {
      packs = parseTulanaImportJson(importJson);
    } catch {
      addToast('Paste a JSON array of Tulana packs or an object with a packs array.', 'error');
      return;
    }
    const result = await importPacks(
      {
        packs,
        allow_blocked: allowBlocked,
        ...(requestPlanning ? { planning_mode: 'review_only' as const } : {}),
      },
      `tulana-import-ui:${Date.now()}`,
    );
    if (!result) return;
    if (lastImport) {
      setSelectedSku('');
      setTextOwner(null);
    }
    const tasks = result.dispatched_task_ids.length;
    const expected = requestPlanning ? result.accepted.length : 0;
    const summary = `Accepted ${result.accepted.length}. Rejected ${result.rejected.length}.`;
    if (tasks !== expected) {
      addToast(
        `${summary} Planning task count differs from the request. Check Campaign Tasks before retrying.`,
        'warning',
      );
    } else {
      addToast(
        `${summary} Planning tasks requested ${tasks}.`,
        result.rejected.length ? 'warning' : 'success',
      );
    }
    if (tasks) {
      void refreshBoard();
      setTab((current) => (current === 'import' ? 'tasks' : current));
    }
  }, [
    importJson,
    allowBlocked,
    requestPlanning,
    importPacks,
    lastImport,
    addToast,
    refreshBoard,
  ]);

  const handleScheduleSocial = useCallback(async () => {
    if (!selectedPack || actionBlocked || !reviewDraft) return;
    const bodyText = reviewDraft;
    const limit = TEXT_LIMITS[socialPlatform];
    if (lengthOf(bodyText) > limit) {
      addToast(
        `Shorten the first draft to ${limit.toLocaleString('en-GB')} characters. It has ${lengthOf(bodyText).toLocaleString('en-GB')}.`,
        'warning',
      );
      return;
    }
    const when = new Date(Date.now() + 60 * 60 * 1000);
    const payload: Record<string, unknown> =
      socialPlatform === 'reddit'
        ? {
            subreddit: redditSubreddit,
            title: `${selectedPack.sku_key} for ${selectedPack.audience}`,
            body: bodyText,
          }
        : socialPlatform === 'bluesky'
          ? { text: bodyText }
          : { instance: 'mastodon.social', status: bodyText };

    const result = await submitSchedule(
      {
        sku_key: selectedPack.sku_key,
        platform: socialPlatform,
        require_hitl: true,
        posts: [{ scheduled_for: when.toISOString(), payload }],
      },
      `schedule-social-ui:${selectedPack.sku_key}`,
    );
    if (!result) return;
    const expected = { ...payload, platform: socialPlatform, sku_key: selectedPack.sku_key };
    if (!confirmsReview(result, when, expected)) {
      addToast('Could not confirm this draft. Check Scheduled Posts before submitting again.', 'warning');
      return;
    }
    addToast('Submitted for human review.', 'success');
    setTab((current) => (current === 'actions' ? 'scheduled' : current));
    void refreshActions();
  }, [
    selectedPack,
    actionBlocked,
    reviewDraft,
    socialPlatform,
    redditSubreddit,
    submitSchedule,
    addToast,
    refreshActions,
  ]);

  const handleFeedback = useCallback(async () => {
    if (!selectedPack || actionBlocked || !feedbackSummary.trim()) {
      addToast('Pack + summary required for Tulana feedback', 'warning');
      return;
    }
    const result = await submitFeedback(
      {
        sku_key: selectedPack.sku_key,
        summary: feedbackSummary.trim(),
        outcomes: [{ metric: 'campaign_ui_signal', value: 1, source: 'selva_campaign_ui' }],
        campaign_name: `${selectedPack.sku_key} campaign`,
      },
      `tulana-feedback-ui:${selectedPack.sku_key}`,
    );
    if (result) {
      addToast(result.message || 'Feedback sent to Tulana', 'success');
    }
  }, [selectedPack, actionBlocked, feedbackSummary, submitFeedback, addToast]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-modal animate-fade-in"
      role="dialog"
      aria-modal="true"
      aria-label="Campaign dashboard"
    >
      <div className="absolute inset-0 bg-slate-900/95 backdrop-blur-sm" onClick={onClose} />

      <div
        ref={trapRef}
        className="absolute inset-4 sm:inset-6 lg:inset-8 retro-panel pixel-border-accent animate-pop-in flex flex-col overflow-hidden"
      >
        <div className="flex items-center justify-between gap-2 border-b border-edge px-4 py-3">
          <div className="min-w-0">
            <h2 className="pixel-text text-xs uppercase leading-relaxed tracking-wider text-ink">
              Campaign Dashboard
            </h2>
            <p className="mt-1 text-sm text-ink-muted">Tulana packs, plans and approvals</p>
          </div>
          <CloseButton
            onClick={onClose}
            label="Close campaigns"
            shortcut="ESC"
            className="size-11 shrink-0"
          />
        </div>

        <div className="flex gap-1 overflow-x-auto border-b border-slate-800 px-3 py-2">
          {TABS.map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => {
                if (t.id !== 'import') setRequestPlanning(false);
                setTab(t.id);
              }}
              aria-current={tab === t.id ? 'page' : undefined}
              className={`min-h-11 whitespace-nowrap px-3 font-mono text-xs transition-colors md:min-h-8 ${
                tab === t.id
                  ? 'bg-accent text-accent-fg'
                  : 'bg-slate-800 text-slate-300 hover:text-white'
              }`}
            >
              {t.label}
              {waiting[t.id] ? ` (${waiting[t.id]})` : ''}
            </button>
          ))}
        </div>

        <div key={tab} className="flex-1 overflow-y-auto px-4 py-4">
          {campaignError && (
            <p role="alert" className="mb-3 rounded border border-red-800 bg-red-950 px-3 py-2 text-sm text-red-100">
              {campaignError}
            </p>
          )}

          {tab === 'import' && (
            <div className="max-w-3xl space-y-4 text-sm text-ink">
              <label className="block space-y-1">
                <span className="font-medium">Tulana export (JSON)</span>
                <textarea
                  value={importJson}
                  onChange={(e) => {
                    setImportJson(e.target.value);
                    setRequestPlanning(false);
                  }}
                  disabled={campaignStatus === 'loading'}
                  aria-describedby={exportHint}
                  rows={6}
                  placeholder='[{ "sku_key": "…" }]'
                  className="block w-full resize-y rounded border border-edge bg-surface px-3 py-2 font-mono text-base text-ink placeholder:text-ink-muted"
                />
              </label>
              <p id={exportHint} className="text-ink-muted">
                Paste an array of packs or an object with a <code>packs</code> array.
              </p>
              <div>
                <label className="flex min-h-11 items-center gap-3">
                  <input
                    type="checkbox"
                    className="size-5 shrink-0 accent-accent"
                    checked={allowBlocked}
                    disabled={campaignStatus === 'loading'}
                    onChange={(e) => {
                      setAllowBlocked(e.target.checked);
                      setRequestPlanning(false);
                    }}
                  />
                  Allow blocked SKUs for the waitlist
                </label>
                <label className="flex min-h-11 items-center gap-3 font-medium">
                  <input
                    type="checkbox"
                    className="size-5 shrink-0 accent-accent"
                    checked={requestPlanning}
                    disabled={campaignStatus === 'loading' || !importJson.trim()}
                    aria-describedby={planningHint}
                    onChange={(e) => setRequestPlanning(e.target.checked)}
                  />
                  Request campaign planning for review only
                </label>
                <p id={planningHint} className="max-w-prose pl-8 text-ink-muted">
                  Request one task per accepted SKU. AI drafting may incur charges.
                  Drafts stop for human review. Schedule posts separately.
                </p>
              </div>
              <button
                type="button"
                onClick={() => void handleImport()}
                disabled={campaignStatus === 'loading' || !importJson.trim()}
                className="retro-btn min-h-11 rounded bg-accent px-4 py-2 font-medium text-accent-fg hover:bg-accent-hover disabled:opacity-50"
              >
                {campaignStatus === 'loading'
                  ? 'Importing…'
                  : requestPlanning ? 'Import and request planning' : 'Import Tulana Pack'}
              </button>

              {lastImport && (
                <div className="space-y-2 pt-2">
                  <h3 className="font-medium">Last import</h3>
                  {lastImport.accepted.map((pack, index) => (
                    <div
                      key={`${index}-${pack.sku_key}`}
                      className="retro-panel flex items-center justify-between gap-2 p-2"
                    >
                      <span className="min-w-0 font-mono [overflow-wrap:anywhere]">{pack.sku_key}</span>
                      <TulanaReadinessBadge readiness={pack.ga_readiness} />
                    </div>
                  ))}
                  {lastImport.rejected.map((row) => (
                    <div
                      key={row.sku_key}
                      className="rounded border border-red-800 bg-red-950 p-2 text-red-100 [overflow-wrap:anywhere]"
                    >
                      Rejected {row.sku_key}: {row.errors.join(', ')}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {tab === 'tasks' && (
            <div className="space-y-2">
              {campaignTasks.length === 0 ? (
                <p className="text-sm text-ink-muted">
                  No campaign tasks to show yet. Recent requests may take a moment to appear.
                </p>
              ) : (
                campaignTasks.map((task) => (
                  <div
                    key={task.id}
                    className="retro-panel p-3 border-l-2 border-indigo-500 animate-fade-in-up"
                  >
                    <div className="flex flex-wrap items-center gap-2 mb-1">
                      <span className="pixel-text text-[8px] text-indigo-300">
                        {task.title ?? task.description.slice(0, 60)}
                      </span>
                      <span className="font-mono text-[7px] text-slate-500 uppercase">
                        {task.graph_type} · {task.status}
                      </span>
                    </div>
                    <p className="font-mono text-[8px] text-slate-400 line-clamp-2">
                      {task.description}
                    </p>
                    <div className="mt-2 flex flex-wrap gap-1">
                      {task.labels.map((label) => (
                        <span
                          key={label}
                          className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[7px] text-slate-400 border border-slate-700"
                        >
                          {label}
                        </span>
                      ))}
                    </div>
                  </div>
                ))
              )}
            </div>
          )}

          {tab === 'scheduled' && (
            <ScheduledPosts
              actions={actions}
              loading={actionsLoading}
              error={actionsError}
              access={schedules.access}
              onDecide={decideAction}
              onRetry={() => {
                void refreshActions();
                void schedules.refresh();
              }}
            />
          )}

          {tab === 'recurring' && <RecurringSchedules {...schedules} />}

          {tab === 'actions' && (
            <div className="grid gap-4 lg:grid-cols-2 max-w-5xl">
              <div className="min-w-0 space-y-4">
                <label className="block min-w-0 space-y-1">
                  <span className="block text-sm font-medium text-ink">Active SKU</span>
                  <select
                    ref={skuRef}
                    value={activeSku}
                    disabled={campaignStatus === 'loading'}
                    onChange={(e) => setSelectedSku(e.target.value)}
                    className="h-11 w-full min-w-0 rounded border border-slate-700 bg-slate-800 px-3 py-2 text-base text-ink font-mono"
                  >
                    <option value="">Select imported SKU…</option>
                    {accepted.map((pack, index) => (
                      <option key={`${index}-${pack.sku_key}`} value={pack.sku_key}>
                        {pack.sku_key} ({pack.audience})
                      </option>
                    ))}
                  </select>
                </label>
                {!selectedPack && (
                  <p role="status" className="text-sm text-ink-muted">
                    {matches.length > 1
                      ? 'This SKU appears more than once. Import a single pack for it to continue.'
                      : accepted.length
                        ? 'Choose a SKU from the latest import to work with drafts and feedback.'
                        : 'Import a Tulana pack to work with drafts and feedback.'}
                  </p>
                )}
                {selectedPack && (
                  <div className="retro-panel space-y-2 p-4 [overflow-wrap:anywhere]">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-sm text-ink">{selectedPack.sku_key}</span>
                      <TulanaReadinessBadge readiness={selectedPack.ga_readiness} />
                    </div>
                    <p className="text-sm leading-5 text-ink-muted">{selectedPack.audience}</p>
                    {selectedPack.value_prop && (
                      <p className="text-sm leading-6 text-slate-300">{selectedPack.value_prop}</p>
                    )}
                  </div>
                )}

                {previousText && (
                  <div className="space-y-2">
                    <p id={textHint} role="status" className="max-w-prose text-sm text-ink">
                      Drafts and feedback from a previous selection are read-only.
                      Copy any text you need before clearing both fields.
                    </p>
                    <button
                      type="button"
                      className="min-h-11 rounded border border-edge px-3 text-sm font-medium text-ink"
                      disabled={campaignStatus === 'loading'}
                      onClick={() => {
                        setDraftVariants('');
                        setFeedbackSummary('');
                        setTextOwner(null);
                        skuRef.current?.focus();
                      }}
                    >
                      Clear previous text
                    </button>
                  </div>
                )}
                <label className="block">
                  <span className="text-sm font-medium text-ink">
                    Draft variants (separate with ---)
                  </span>
                  <textarea
                    value={draftVariants}
                    readOnly={actionBlocked}
                    aria-describedby={previousText ? textHint : reviewHint}
                    onChange={(e) => {
                      if (actionBlocked) return;
                      setTextOwner(selectedPack);
                      setDraftVariants(e.target.value);
                    }}
                    rows={6}
                    className="mt-1 min-h-11 w-full min-w-0 rounded border border-slate-700 bg-slate-800 px-3 py-2 text-base text-ink placeholder:text-ink-faint"
                    placeholder="Variant A…&#10;---&#10;Variant B…"
                  />
                </label>
              </div>

              <div className="min-w-0 space-y-4">
                <section aria-label="CRM handoff" className="retro-panel space-y-2 p-4">
                  <h3 className="text-base font-semibold leading-6 text-ink">
                    Phynd CRM handoff unavailable
                  </h3>
                  <p className="max-w-[60ch] text-sm leading-6 text-slate-300">
                    You can edit the draft here. Sending requires a named recipient, an assigned
                    agent from your organization and human approval for each email.
                  </p>
                  {lastHandoff?.status === 'queued' && (
                    <p className="max-w-[60ch] text-sm leading-6 text-slate-300">
                      The previous receipt shows that an earlier request entered the queue. It
                      cannot confirm this draft, a CRM import or delivery.
                    </p>
                  )}
                </section>

                <div className="retro-panel space-y-2 p-4 [overflow-wrap:anywhere]">
                  <h3 className="text-base font-semibold leading-6 text-ink">Schedule social</h3>
                  <div className="grid gap-3 xl:grid-cols-2">
                    <label className="block min-w-0 space-y-1">
                      <span className="block text-sm font-medium text-ink">Platform</span>
                      <select
                        value={socialPlatform}
                        onChange={(e) => setSocialPlatform(e.target.value as SocialPlatform)}
                        className="h-11 w-full min-w-0 rounded border border-slate-700 bg-slate-800 px-3 py-2 text-base text-ink"
                      >
                        <option value="reddit">Reddit</option>
                        <option value="bluesky">Bluesky</option>
                        <option value="mastodon">Mastodon</option>
                      </select>
                    </label>
                    {socialPlatform === 'reddit' && (
                      <label className="block min-w-0 space-y-1">
                        <span className="block text-sm font-medium text-ink">Subreddit</span>
                        <input
                          value={redditSubreddit}
                          onChange={(e) => setRedditSubreddit(e.target.value)}
                          placeholder="subreddit"
                          className="min-h-11 w-full min-w-0 rounded border border-slate-700 bg-slate-800 px-3 py-2 text-base text-ink"
                        />
                      </label>
                    )}
                  </div>
                  <p id={reviewHint} className="max-w-prose text-sm leading-5 text-ink-muted">
                    Enter a draft for the selected SKU. Only the first nonblank variant goes to
                    a person for review.
                  </p>
                  <button
                    type="button"
                    onClick={() => void handleScheduleSocial()}
                    aria-describedby={previousText ? textHint : reviewHint}
                    disabled={!reviewDraft}
                    className="rounded bg-cyan-700 min-h-11 px-4 py-2 text-sm font-medium text-solid-fg retro-btn disabled:opacity-50"
                  >
                    Submit for scheduling review
                  </button>
                </div>

                <div className="retro-panel space-y-2 p-4 [overflow-wrap:anywhere]">
                  <h3 className="text-base font-semibold leading-6 text-ink">Tulana feedback</h3>
                  <label className="block min-w-0 space-y-1">
                    <span className="block text-sm font-medium text-ink">
                      Campaign outcome summary
                    </span>
                    <textarea
                      value={feedbackSummary}
                      readOnly={actionBlocked}
                      aria-describedby={previousText ? textHint : undefined}
                      onChange={(e) => {
                        if (actionBlocked) return;
                        setTextOwner(selectedPack);
                        setFeedbackSummary(e.target.value);
                      }}
                      rows={3}
                      placeholder="Describe the result for Tulana…"
                      className="min-h-11 w-full min-w-0 rounded border border-slate-700 bg-slate-800 px-3 py-2 text-base text-ink placeholder:text-ink-faint"
                    />
                  </label>
                  <button
                    type="button"
                    onClick={() => void handleFeedback()}
                    disabled={actionBlocked}
                    className="rounded bg-purple-700 min-h-11 px-4 py-2 text-sm font-medium text-solid-fg retro-btn disabled:opacity-50"
                  >
                    Push to Tulana
                  </button>
                </div>
              </div>
            </div>
          )}

          {tab === 'authorize' && <CampaignAuthorizations />}
        </div>
      </div>
    </div>
  );
};
