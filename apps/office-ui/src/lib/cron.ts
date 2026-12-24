/**
 * Five-field cron expressions, in words and as dates.
 *
 * Reads an expression the way the API and the worker do
 * (`packages/workflows/src/selva_workflows/cron.py`): change both together.
 * Everything here is UTC, because that is the clock the worker uses.
 */

const MONTHS = [
  'January', 'February', 'March', 'April', 'May', 'June',
  'July', 'August', 'September', 'October', 'November', 'December',
];
const WEEKDAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];

const MINUTE_MS = 60_000;
const DAY_MS = 24 * 60 * MINUTE_MS;
/** 29 February can be eight years away (2096 to 2104). */
const SEARCH_DAYS = 366 * 9;
/** More separate times than this read better as a range or a list of hours. */
const MAX_LISTED_TIMES = 8;

/** The text is not a cron expression the worker can run. */
export class CronError extends Error {}

export interface CronExpression {
  minutes: number[];
  hours: number[];
  days: number[];
  months: number[];
  /** Sunday (0) to Saturday (6). */
  weekdays: number[];
  /** Both day fields are restricted, so a day that satisfies either one matches. */
  eitherDayField: boolean;
}

interface Field {
  label: string;
  low: number;
  high: number;
  names?: Record<string, number>;
}

const byShortName = (names: string[], first: number): Record<string, number> =>
  Object.fromEntries(names.map((name, i) => [name.slice(0, 3).toUpperCase(), i + first]));

const FIELDS: Field[] = [
  { label: 'minute', low: 0, high: 59 },
  { label: 'hour', low: 0, high: 23 },
  { label: 'day of month', low: 1, high: 31 },
  { label: 'month', low: 1, high: 12, names: byShortName(MONTHS, 1) },
  { label: 'day of week', low: 0, high: 7, names: byShortName(WEEKDAYS, 0) },
];

export function parseCron(expression: string): CronExpression {
  const parts = expression.trim().split(/\s+/).filter(Boolean);
  if (parts.length !== FIELDS.length) {
    throw new CronError(
      `expected 5 fields (minute hour day month weekday), got ${parts.length}`,
    );
  }
  const [minutes, hours, days, months, weekdays] = parts.map((text, i) =>
    parseField(text, FIELDS[i]),
  );
  return {
    minutes,
    hours,
    days,
    months,
    weekdays: sorted(new Set(weekdays.map((day) => day % 7))),
    eitherDayField: !(parts[2].startsWith('*') || parts[4].startsWith('*')),
  };
}

function parseField(text: string, field: Field): number[] {
  const values = new Set<number>();
  for (const item of text.split(',')) {
    const [span, stepText] = splitOnce(item, '/');
    const [startText, endText] = splitOnce(span, '-');
    let start: number;
    let end: number;
    if (span === '*') {
      start = field.low;
      end = field.high;
    } else if (endText !== undefined) {
      start = parseValue(startText, field);
      end = parseValue(endText, field);
      if (field.high === 7 && end === 0) end = 7; // a range that ends on Sunday, such as FRI-SUN
    } else if (stepText !== undefined) {
      throw new CronError(`${field.label}: a step needs '*' or a range before it, got '${item}'`);
    } else {
      start = end = parseValue(span, field);
    }
    if (start > end) throw new CronError(`${field.label}: range '${span}' runs backwards`);

    let step = 1;
    if (stepText !== undefined) {
      step = /^[0-9]+$/.test(stepText) ? Number(stepText) : 0;
      if (step < 1) throw new CronError(`${field.label}: '${stepText}' is not a step`);
    }
    for (let value = start; value <= end; value += step) values.add(value);
  }
  return sorted(values);
}

function parseValue(text: string, field: Field): number {
  const named = field.names?.[text.toUpperCase()];
  if (named !== undefined) return named;
  if (!/^[0-9]+$/.test(text)) throw new CronError(`${field.label}: '${text}' is not a value`);
  const value = Number(text);
  if (value < field.low || value > field.high) {
    throw new CronError(`${field.label}: ${value} is outside ${field.low}-${field.high}`);
  }
  return value;
}

function splitOnce(text: string, separator: string): [string, string | undefined] {
  const at = text.indexOf(separator);
  return at === -1 ? [text, undefined] : [text.slice(0, at), text.slice(at + 1)];
}

function sorted(values: Set<number>): number[] {
  return [...values].sort((a, b) => a - b);
}

// ---------------------------------------------------------------------------
// Dates
// ---------------------------------------------------------------------------

function matchesDay(cron: CronExpression, date: Date): boolean {
  if (!cron.months.includes(date.getUTCMonth() + 1)) return false;
  const day = cron.days.includes(date.getUTCDate());
  const weekday = cron.weekdays.includes(date.getUTCDay());
  return cron.eitherDayField ? day || weekday : day && weekday;
}

/** Every run after `from`, in order, until the search limit. */
function* runsAfter(cron: CronExpression, from: Date): Generator<Date> {
  const midnight = Date.UTC(from.getUTCFullYear(), from.getUTCMonth(), from.getUTCDate());
  for (let offset = 0; offset < SEARCH_DAYS; offset += 1) {
    const day = midnight + offset * DAY_MS;
    if (!matchesDay(cron, new Date(day))) continue;
    for (const hour of cron.hours) {
      for (const minute of cron.minutes) {
        const run = day + (hour * 60 + minute) * MINUTE_MS;
        if (run > from.getTime()) yield new Date(run);
      }
    }
  }
}

export interface UpcomingRuns {
  /** The next runs. Empty when no date ever matches, such as 31 February. */
  next: Date[];
  /** Runs inside the window. */
  count: number;
  /** Fewest minutes between two runs in the window; null with fewer than two. */
  closestMinutes: number | null;
}

export function upcomingRuns(
  cron: CronExpression,
  from: Date,
  { show = 3, days = 30 }: { show?: number; days?: number } = {},
): UpcomingRuns {
  const windowEnd = from.getTime() + days * DAY_MS;
  const result: UpcomingRuns = { next: [], count: 0, closestMinutes: null };
  let previous: number | null = null;
  for (const run of runsAfter(cron, from)) {
    const inWindow = run.getTime() <= windowEnd;
    if (!inWindow && result.next.length >= show) break;
    if (result.next.length < show) result.next.push(run);
    if (!inWindow) continue;
    result.count += 1;
    if (previous !== null) {
      const gap = (run.getTime() - previous) / MINUTE_MS;
      result.closestMinutes = Math.min(result.closestMinutes ?? gap, gap);
    }
    previous = run.getTime();
  }
  return result;
}

// ---------------------------------------------------------------------------
// Words
// ---------------------------------------------------------------------------

/** For example "Monday to Friday at 09:00 UTC". */
export function describeCron(cron: CronExpression): string {
  const days = describeDays(cron);
  const times = describeTimes(cron);
  const comma = times.startsWith('every') || days.includes(', and ') ? ',' : '';
  return `${days}${comma} ${times}${describeMonths(cron.months)}`;
}

function describeDays({ days, weekdays, eitherDayField }: CronExpression): string {
  const anyDay = days.length === 31;
  const anyWeekday = weekdays.length === 7;
  if (eitherDayField ? anyDay || anyWeekday : anyDay && anyWeekday) return 'Every day';

  const daysOfMonth = `On ${days.length === 1 ? 'day' : 'days'} ${joinRuns(days, String)} of the month`;
  if (anyWeekday) return daysOfMonth;
  if (anyDay) return capitalize(everyWeekday(weekdays));
  if (eitherDayField) return `${daysOfMonth}, and ${everyWeekday(weekdays)}`;
  const names = weekdays.map((day) => `a ${WEEKDAYS[day]}`);
  return `${daysOfMonth} when it is ${join(names, 'or')}`;
}

function everyWeekday(weekdays: number[]): string {
  const fromMonday = [...weekdays].sort((a, b) => ((a + 6) % 7) - ((b + 6) % 7));
  const names = fromMonday.map((day) => WEEKDAYS[day]);
  const positions = fromMonday.map((day) => (day + 6) % 7);
  if (names.length >= 3 && isConsecutive(positions)) return `${names[0]} to ${names.at(-1)}`;
  return `every ${join(names)}`;
}

function describeTimes({ minutes, hours }: CronExpression): string {
  if (minutes.length * hours.length <= MAX_LISTED_TIMES) {
    const times = hours.flatMap((hour) => minutes.map((minute) => clock(hour, minute)));
    return `at ${join(times)} UTC`;
  }

  const range = `from ${clock(hours[0], minutes[0])} to ${clock(hours.at(-1)!, minutes.at(-1)!)} UTC`;
  const every = everyMinutes(minutes);
  if (hours.length === 24) {
    if (every) return every;
    if (minutes.length === 1 && minutes[0] === 0) return 'every hour, on the hour';
    return `every hour at ${minuteList(minutes)}`;
  }
  if (isConsecutive(hours)) {
    if (every) return `${every} ${range}`;
    if (minutes.length === 1) return `every hour ${range}`;
    return `every hour at ${minuteList(minutes)}, ${range}`;
  }
  const during = `during the hours ${join(hours.map((hour) => clock(hour, 0)))} UTC`;
  return every ? `${every} ${during}` : `at ${minuteList(minutes)} ${during}`;
}

/** "every 15 minutes" when the minutes divide the hour evenly from zero. */
function everyMinutes(minutes: number[]): string | null {
  if (minutes.length === 60) return 'every minute';
  const step = 60 / minutes.length;
  const even = minutes.length > 1 && minutes.every((minute, i) => minute === i * step);
  return even ? `every ${step} minutes` : null;
}

function minuteList(minutes: number[]): string {
  return `${minutes.length === 1 ? 'minute' : 'minutes'} ${joinRuns(minutes, String)}`;
}

function describeMonths(months: number[]): string {
  if (months.length === 12) return '';
  const names = months.map((month) => MONTHS[month - 1]);
  if (names.length >= 3 && isConsecutive(months)) {
    return `, only from ${names[0]} to ${names.at(-1)}`;
  }
  return `, only in ${join(names)}`;
}

function clock(hour: number, minute: number): string {
  return `${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}`;
}

function isConsecutive(values: number[]): boolean {
  return values.every((value, i) => i === 0 || value === values[i - 1] + 1);
}

/** Joins values, shortening three or more in a row to "1 to 5". */
function joinRuns(values: number[], label: (value: number) => string): string {
  const parts: string[] = [];
  let start = 0;
  for (let i = 1; i <= values.length; i += 1) {
    if (i < values.length && values[i] === values[i - 1] + 1) continue;
    const run = values.slice(start, i);
    if (run.length >= 3) parts.push(`${label(run[0])} to ${label(run.at(-1)!)}`);
    else parts.push(...run.map(label));
    start = i;
  }
  return join(parts);
}

function join(parts: string[], word = 'and'): string {
  if (parts.length < 2) return parts[0] ?? '';
  return `${parts.slice(0, -1).join(', ')} ${word} ${parts.at(-1)}`;
}

function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}
