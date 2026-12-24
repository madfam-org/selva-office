/**
 * Shared time-formatting helpers.
 *
 * Centralizes the variations that were previously reimplemented in
 * ChatPanel, SimplifiedView, ApprovalPanel, CalendarPanel, OpsFeed,
 * MetricsDashboard, and DashboardPanel. Keeping these here ensures a
 * consistent localization story (locale-aware via `toLocaleTimeString`)
 * and one place to fix bugs.
 *
 * Inputs accept Date, ISO string, or epoch ms — caller convenience.
 * All helpers return an empty string on parse failure rather than
 * throwing, so they can be used safely inside JSX without wrappers.
 */

type TimeInput = Date | string | number;

function toDate(input: TimeInput): Date | null {
  try {
    const d = input instanceof Date ? input : new Date(input);
    if (Number.isNaN(d.getTime())) return null;
    return d;
  } catch {
    return null;
  }
}

/**
 * Format as `HH:MM` using the user's locale.
 *
 * Used for lightweight chat-message timestamps where seconds would be
 * noise and where the message itself carries the date context.
 */
export function formatHM(input: TimeInput): string {
  const d = toDate(input);
  if (!d) return '';
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

/** Format as a short date and `HH:MM` using the user's locale: `Dec 31, 02:00 PM`. */
export function formatDateHM(input: TimeInput): string {
  const d = toDate(input);
  if (!d) return '';
  return d.toLocaleString([], {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

/**
 * Format as `HH:MM:SS` using the user's locale.
 *
 * Used for event-stream timestamps (OpsFeed, dashboard timeline) where
 * second-level granularity matters for ordering.
 */
export function formatHMS(input: TimeInput): string {
  const d = toDate(input);
  if (!d) return '';
  return d.toLocaleTimeString([], {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  });
}

/**
 * Relative time in coarse buckets: "Xs ago", "Xm ago", "Xh ago", "Xd ago".
 *
 * Adapted from the previous ApprovalPanel implementation, which was the
 * most thoughtful of the duplicate variants. Chosen over more elaborate
 * libraries (date-fns, dayjs) because the buckets here are sufficient
 * for queue UIs and we avoid pulling in a 30 KB dependency.
 */
export function timeAgo(input: TimeInput): string {
  const d = toDate(input);
  if (!d) return '';
  const seconds = Math.floor((Date.now() - d.getTime()) / 1000);
  if (seconds < 0) return 'just now';
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  return `${days}d ago`;
}

/**
 * Format a duration in seconds for compact display: `42s`, `12m 5s`,
 * `1h 2m`. Returns an empty string for a negative or non-finite input.
 */
export function formatDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return '';
  const s = Math.round(seconds);
  if (s < 60) return `${s}s`;
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (h > 0) return m > 0 ? `${h}h ${m}m` : `${h}h`;
  const rest = s % 60;
  return rest > 0 ? `${m}m ${rest}s` : `${m}m`;
}

function dateParts(d: Date, timeZone?: string): Record<string, string> {
  const parts = new Intl.DateTimeFormat('en-GB', {
    timeZone,
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).formatToParts(d);
  return Object.fromEntries(parts.map(({ type, value }) => [type, value]));
}

/** Format in UTC and say so: `Mon 28 Dec 2026, 09:00 UTC`. */
export function formatUtc(input: TimeInput): string {
  const d = toDate(input);
  if (!d) return '';
  const p = dateParts(d, 'UTC');
  return `${p.weekday} ${p.day} ${p.month} ${p.year}, ${p.hour}:${p.minute} UTC`;
}

/**
 * The same moment on the reader's clock, `03:00 your time`, with the weekday
 * when it is another day there. Empty when that clock reads the same as UTC.
 */
export function formatYourTime(input: TimeInput, timeZone?: string): string {
  const d = toDate(input);
  if (!d) return '';
  const utc = dateParts(d, 'UTC');
  const local = dateParts(d, timeZone);
  const sameDay = utc.weekday === local.weekday;
  if (sameDay && utc.hour === local.hour && utc.minute === local.minute) return '';
  return `${sameDay ? '' : `${local.weekday} `}${local.hour}:${local.minute} your time`;
}
