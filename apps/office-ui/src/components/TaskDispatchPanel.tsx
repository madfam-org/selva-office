'use client';

import { useState, useEffect, useCallback, useId, useRef, type FC } from 'react';
import type { Department } from '@selva/shared-types';
import type { DispatchRequest, DispatchResponse, DispatchStatus } from '@/hooks/useTaskDispatch';
import { gameEventBus } from '@/game/PhaserGame';
import { TASK_TYPES, type OfficeTaskType } from '@/lib/task-types';
import { EVENT_CHAT_FOCUS } from '@/lib/constants';
import { useFocusTrap } from '@/hooks/useFocusTrap';
import { useToast } from '@/hooks/useToast';

const GITHUB_REPOS = (process.env.NEXT_PUBLIC_GITHUB_REPOS ?? '')
  .split(',')
  .filter(Boolean);

interface TaskDispatchPanelProps {
  open: boolean;
  onClose: () => void;
  onDispatch: (request: DispatchRequest) => Promise<DispatchResponse | null>;
  status: DispatchStatus;
  error: string | null;
  lastDispatchedTask: DispatchResponse | null;
  departments: Department[];
  onReset: () => void;
}

export const TaskDispatchPanel: FC<TaskDispatchPanelProps> = ({
  open,
  onClose,
  onDispatch,
  status,
  error,
  lastDispatchedTask,
  departments,
  onReset,
}) => {
  const [visible, setVisible] = useState(false);
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const fieldId = useId();
  const [graphType, setGraphType] = useState<OfficeTaskType | null>(null);
  const [priority, setPriority] = useState<NonNullable<DispatchRequest['priority']>>('medium');
  const [labelsInput, setLabelsInput] = useState('');
  const [dueDate, setDueDate] = useState('');
  const [selectedAgents, setSelectedAgents] = useState<string[]>([]);
  const [skillsInput, setSkillsInput] = useState('');
  const [repoPath, setRepoPath] = useState('');
  const [agentsExpanded, setAgentsExpanded] = useState(false);
  const [skillsExpanded, setSkillsExpanded] = useState(false);
  const descRef = useRef<HTMLTextAreaElement>(null);
  const trapRef = useFocusTrap<HTMLElement>(open);
  const { addToast } = useToast();

  // Slide animation
  useEffect(() => {
    if (open) {
      requestAnimationFrame(() => setVisible(true));
    } else {
      setVisible(false);
      setGraphType(null);
    }
  }, [open]);

  // Toast on status change + auto-clear success after 3s
  useEffect(() => {
    if (status === 'success') {
      addToast('Task dispatched successfully', 'success');
      const timer = setTimeout(() => onReset(), 3000);
      return () => clearTimeout(timer);
    }
  }, [status, onReset, addToast]);

  useEffect(() => {
    if (error) {
      addToast(error, 'error');
    }
  }, [error, addToast]);

  // Suppress game input while text fields focused
  const handleFocus = useCallback(() => {
    gameEventBus.emit(EVENT_CHAT_FOCUS, true);
  }, []);
  const handleBlur = useCallback(() => {
    gameEventBus.emit(EVENT_CHAT_FOCUS, false);
  }, []);

  // ESC to close
  useEffect(() => {
    if (!open) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        handleBlur();
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [open, onClose, handleBlur]);

  const handleSubmit = useCallback(async () => {
    if (!graphType || !description.trim() || status === 'submitting') return;

    const request: DispatchRequest = {
      title: title.trim() || undefined,
      description: description.trim(),
      graph_type: graphType,
      priority,
    };
    if (selectedAgents.length > 0) {
      request.assigned_agent_ids = selectedAgents;
    }
    const skills = skillsInput
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);
    if (skills.length > 0) {
      request.required_skills = skills;
    }
    if (repoPath.trim()) {
      request.payload = { ...request.payload, repo_path: repoPath.trim() };
    }
    const labels = labelsInput
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);
    if (labels.length > 0) {
      request.labels = labels;
    }
    if (dueDate.trim()) {
      request.due_date = dueDate.trim();
    }

    const result = await onDispatch(request);
    if (result) {
      setGraphType(null);
      setTitle('');
      setDescription('');
      setSelectedAgents([]);
      setSkillsInput('');
      setLabelsInput('');
      setDueDate('');
      setRepoPath('');
    }
  }, [title, description, graphType, priority, labelsInput, dueDate, selectedAgents, skillsInput, repoPath, status, onDispatch]);

  const toggleAgent = useCallback((agentId: string) => {
    setSelectedAgents((prev) =>
      prev.includes(agentId)
        ? prev.filter((id) => id !== agentId)
        : [...prev, agentId],
    );
  }, []);

  if (!open) return null;

  return (
    <aside
      ref={trapRef}
      className={`fixed right-0 top-0 z-modal h-full w-full max-w-80 transform transition-transform duration-300 motion-reduce:transition-none sm:w-80 ${
        visible ? 'translate-x-0' : 'translate-x-full'
      }`}
      aria-label="Task dispatch panel"
      role="dialog"
      aria-modal="true"
    >
      <div className="flex h-full flex-col [color-scheme:dark] [[data-theme=day]_&]:[color-scheme:light] bg-slate-900/95 backdrop-blur-sm pixel-border-accent">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-700 px-4 py-3">
          <h2 className="pixel-text text-xs uppercase tracking-wider text-accent">
            Dispatch Task
          </h2>
          <button
            onClick={onClose}
            className="touch-target rounded px-2 py-1 text-xs text-slate-300 hover:bg-slate-700 hover:text-slate-200"
            aria-label="Close dispatch panel"
          >
            ESC
          </button>
        </div>

        <div className="flex-1 overflow-y-auto px-4 py-3 space-y-4">
          {/* Title */}
          <div>
            <label htmlFor={`${fieldId}-title`} className="block text-xs font-medium text-slate-200 mb-1">
              Title
            </label>
            <input
              type="text"
              id={`${fieldId}-title`}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              onFocus={handleFocus}
              onBlur={handleBlur}
              maxLength={200}
              className="touch-target w-full rounded bg-slate-800 border border-slate-700 px-3 py-2 text-xs text-slate-100 placeholder-slate-300 focus:border-indigo-500 focus:outline-none"
              placeholder="Short kanban card title..."
            />
          </div>

          {/* Description */}
          <div>
            <label htmlFor={`${fieldId}-description`} className="block text-xs font-medium text-slate-200 mb-1">
              Description *
            </label>
            <textarea
              id={`${fieldId}-description`}
              ref={descRef}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              onFocus={handleFocus}
              onBlur={handleBlur}
              maxLength={2000}
              rows={3}
              aria-required="true"
              className="touch-target w-full rounded bg-slate-800 border border-slate-700 px-3 py-2 text-xs text-slate-100 placeholder-slate-300 focus:border-indigo-500 focus:outline-none resize-none"
              placeholder="Describe the task..."
            />
            <p className="mt-0.5 font-mono text-[10px] text-slate-400 text-right">
              {description.length}/2000
            </p>
          </div>

          <fieldset disabled={status === 'submitting'}>
            <legend className="mb-2 text-xs font-medium text-slate-200">Task type *</legend>
            <div className="grid grid-cols-2 gap-2">
              {TASK_TYPES.map(([type, label]) => (
                <label
                  key={type}
                  className={`flex min-h-11 cursor-pointer items-center gap-2 rounded border px-2.5 text-xs transition-colors focus-within:border-indigo-400 ${
                    graphType === type
                      ? 'border-indigo-400 bg-indigo-600/10 text-indigo-300'
                      : 'border-slate-700 bg-slate-800 text-slate-200 hover:border-slate-400'
                  }`}
                >
                  <input
                    type="radio"
                    name={fieldId}
                    value={type}
                    required
                    checked={graphType === type}
                    onChange={() => setGraphType(type)}
                    onFocus={handleFocus}
                    onBlur={handleBlur}
                    className="h-4 w-4 shrink-0 accent-indigo-600"
                  />
                  {label}
                </label>
              ))}
            </div>
          </fieldset>

          {/* Kanban metadata */}
          <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,1.75fr)] gap-2">
            <div>
              <label htmlFor={`${fieldId}-priority`} className="block text-xs font-medium text-slate-200 mb-1">
                Priority
              </label>
              <select
                id={`${fieldId}-priority`}
                value={priority}
                onChange={(e) => setPriority(e.target.value as NonNullable<DispatchRequest['priority']>)}
                onFocus={handleFocus}
                onBlur={handleBlur}
                className="touch-target w-full rounded bg-slate-800 border border-slate-700 px-3 py-2 text-xs text-slate-100 focus:border-indigo-500 focus:outline-none"
              >
                <option value="low">Low</option>
                <option value="medium">Medium</option>
                <option value="high">High</option>
                <option value="critical">Critical</option>
              </select>
            </div>
            <div>
              <label htmlFor={`${fieldId}-due`} className="block text-xs font-medium text-slate-200 mb-1">
                Due Date
              </label>
              <input
                id={`${fieldId}-due`}
                type="datetime-local"
                value={dueDate}
                onChange={(e) => setDueDate(e.target.value)}
                onFocus={handleFocus}
                onBlur={handleBlur}
                className="touch-target w-full min-w-0 rounded bg-slate-800 border border-slate-700 px-1.5 py-2 text-xs text-slate-100 focus:border-indigo-500 focus:outline-none"
              />
            </div>
          </div>

          <div>
            <label htmlFor={`${fieldId}-labels`} className="block text-xs font-medium text-slate-200 mb-1">
              Labels
            </label>
            <input
              type="text"
              id={`${fieldId}-labels`}
              value={labelsInput}
              onChange={(e) => setLabelsInput(e.target.value)}
              onFocus={handleFocus}
              onBlur={handleBlur}
              className="touch-target w-full rounded bg-slate-800 border border-slate-700 px-3 py-2 text-xs text-slate-100 placeholder-slate-300 focus:border-indigo-500 focus:outline-none"
              placeholder="client, blocked-by-vendor, infra..."
            />
          </div>

          {/* Target Repository */}
          <div>
            <label htmlFor={`${fieldId}-repository`} className="block text-xs font-medium text-slate-200 mb-1">
              Target Repository (optional)
            </label>
            {GITHUB_REPOS.length > 0 ? (
              <select
                id={`${fieldId}-repository`}
                value={repoPath}
                onChange={(e) => setRepoPath(e.target.value)}
                onFocus={handleFocus}
                onBlur={handleBlur}
                className="touch-target w-full rounded bg-slate-800 border border-slate-700 px-3 py-2 text-xs text-slate-100 focus:border-indigo-500 focus:outline-none"
              >
                <option value="">None</option>
                {GITHUB_REPOS.map((repo) => (
                  <option key={repo} value={repo}>
                    {repo}
                  </option>
                ))}
              </select>
            ) : (
              <input
                type="text"
                id={`${fieldId}-repository`}
                value={repoPath}
                onChange={(e) => setRepoPath(e.target.value)}
                onFocus={handleFocus}
                onBlur={handleBlur}
                className="touch-target w-full rounded bg-slate-800 border border-slate-700 px-3 py-2 text-xs text-slate-100 placeholder-slate-300 focus:border-indigo-500 focus:outline-none"
                placeholder="/path/to/repo or owner/repo..."
              />
            )}
          </div>

          {/* Agent Selection (collapsible) */}
          <div>
            <button
              aria-expanded={agentsExpanded}
              onClick={() => setAgentsExpanded((prev) => !prev)}
              className="touch-target flex items-center gap-1 text-xs text-slate-300 hover:text-slate-100"
            >
              <span>{agentsExpanded ? '-' : '+'}</span>
              Assign Agents (optional)
              {selectedAgents.length > 0 && (
                <span className="text-indigo-400">({selectedAgents.length})</span>
              )}
            </button>
            {agentsExpanded && (
              <div className="mt-2 space-y-2 max-h-48 overflow-y-auto">
                {!departments.some((dept) => dept.agents.length > 0) && (
                  <p className="text-xs text-slate-300">No agents to show.</p>
                )}
                {departments.map((dept) => (
                  <div key={dept.id}>
                    <p className="font-mono text-[10px] uppercase text-slate-400 mb-1">
                      {dept.name}
                    </p>
                    {dept.agents.map((agent) => (
                      <label
                        key={agent.id}
                        className="touch-target flex cursor-pointer items-center gap-2 px-1 py-1.5 hover:bg-slate-800/60"
                      >
                        <input
                          type="checkbox"
                          checked={selectedAgents.includes(agent.id)}
                          onChange={() => toggleAgent(agent.id)}
                          className="h-4 w-4 shrink-0 accent-indigo-600"
                        />
                        <span className="min-w-0 break-words text-xs text-slate-200">
                          {agent.name}
                        </span>
                        <span className="min-w-0 break-words text-xs text-slate-400">
                          {agent.role} / {agent.status}
                        </span>
                      </label>
                    ))}
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Skill Requirements (collapsible) */}
          <div>
            <button
              aria-expanded={skillsExpanded}
              onClick={() => setSkillsExpanded((prev) => !prev)}
              className="touch-target flex items-center gap-1 text-xs text-slate-300 hover:text-slate-100"
            >
              <span>{skillsExpanded ? '-' : '+'}</span>
              Required Skills (optional)
            </button>
            {skillsExpanded && (
              <input
                type="text"
                aria-label="Required skills"
                value={skillsInput}
                onChange={(e) => setSkillsInput(e.target.value)}
                onFocus={handleFocus}
                onBlur={handleBlur}
                className="mt-2 touch-target w-full rounded bg-slate-800 border border-slate-700 px-3 py-2 text-xs text-slate-100 placeholder-slate-300 focus:border-indigo-500 focus:outline-none"
                placeholder="coding, review, testing..."
              />
            )}
          </div>
        </div>

        {/* Footer */}
        <div className="border-t border-slate-700 px-4 py-3 space-y-2">
          {/* Success flash */}
          {status === 'success' && lastDispatchedTask && (
            <p role="status" className="font-mono text-xs text-emerald-400">
              Task queued: {lastDispatchedTask.id.substring(0, 8)}
            </p>
          )}

          {/* Error message */}
          {error && (
            <p role="alert" className="break-words text-xs text-red-400">{error}</p>
          )}

          <button
            onClick={handleSubmit}
            disabled={!graphType || !description.trim() || status === 'submitting'}
            className="min-h-11 w-full rounded bg-indigo-600 px-4 py-2 font-mono text-xs uppercase text-accent-fg transition-colors hover:bg-accent-hover disabled:bg-slate-700 disabled:text-white disabled:opacity-75 disabled:cursor-not-allowed"
          >
            {status === 'submitting' ? (
              <span className="flex items-center justify-center gap-2">
                <span className="inline-block h-3 w-3 animate-spin rounded-full border-2 border-white border-t-transparent" />
                Dispatching...
              </span>
            ) : 'Dispatch'}
          </button>
        </div>
      </div>
    </aside>
  );
};
