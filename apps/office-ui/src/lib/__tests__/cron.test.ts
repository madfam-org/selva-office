import { describe, expect, it } from 'vitest';

import { CronError, describeCron, parseCron, upcomingRuns } from '../cron';

const NOW = new Date('2026-12-23T19:07:30Z'); // a Wednesday
const inWords = (expression: string) => describeCron(parseCron(expression));
const next = (expression: string, from = NOW) =>
  upcomingRuns(parseCron(expression), from, { show: 1 }).next[0]?.toISOString();

describe('parseCron', () => {
  it('reads names in any case, lists, ranges and steps', () => {
    const cron = parseCron('*/20 8-12/2 1,15 jan-MAR mon');
    expect(cron.minutes).toEqual([0, 20, 40]);
    expect(cron.hours).toEqual([8, 10, 12]);
    expect(cron.days).toEqual([1, 15]);
    expect(cron.months).toEqual([1, 2, 3]);
    expect(cron.weekdays).toEqual([1]);
  });

  it('takes both 0 and 7 as Sunday, and a range that ends on Sunday', () => {
    expect(parseCron('0 9 * * 7').weekdays).toEqual([0]);
    expect(parseCron('0 9 * * FRI-SUN').weekdays).toEqual([0, 5, 6]);
    expect(parseCron('0 9 * * 5-0').weekdays).toEqual([0, 5, 6]);
  });

  it.each([
    ['0 9 * *', 'expected 5 fields (minute hour day month weekday), got 4'],
    ['60 9 * * *', 'minute: 60 is outside 0-59'],
    ['0 9 * * noon', "day of week: 'noon' is not a value"],
    ['0 17-9 * * *', "hour: range '17-9' runs backwards"],
    ['0 9/2 * * *', "hour: a step needs '*' or a range before it, got '9/2'"],
    ['*/0 * * * *', "minute: '0' is not a step"],
    ['@daily', 'expected 5 fields (minute hour day month weekday), got 1'],
  ])('refuses %s with the reason the API gives', (expression, message) => {
    expect(() => parseCron(expression)).toThrow(new CronError(message));
  });
});

describe('describeCron', () => {
  it.each([
    ['0 9 * * MON', 'Every Monday at 09:00 UTC'],
    ['0 9 * * MON-FRI', 'Monday to Friday at 09:00 UTC'],
    ['0 9 * * SAT,SUN', 'Every Saturday and Sunday at 09:00 UTC'],
    ['0 9,17 * * *', 'Every day at 09:00 and 17:00 UTC'],
    ['*/15 * * * *', 'Every day, every 15 minutes'],
    ['0 * * * *', 'Every day, every hour, on the hour'],
    ['5,35 * * * *', 'Every day, every hour at minutes 5 and 35'],
    ['0 9-20 * * MON-FRI', 'Monday to Friday, every hour from 09:00 to 20:00 UTC'],
    ['*/15 9-17 * * *', 'Every day, every 15 minutes from 09:00 to 17:45 UTC'],
    ['0 9 1,15 * *', 'On days 1 and 15 of the month at 09:00 UTC'],
    ['0 9 * 3-5 *', 'Every day at 09:00 UTC, only from March to May'],
    ['0 9 1 1,6 *', 'On day 1 of the month at 09:00 UTC, only in January and June'],
  ])('%s is "%s"', (expression, words) => {
    expect(inWords(expression)).toBe(words);
  });

  it('says "and" when either day field is enough, "when" when both are needed', () => {
    expect(inWords('0 9 1 * MON')).toBe(
      'On day 1 of the month, and every Monday, at 09:00 UTC',
    );
    expect(inWords('0 9 */10 * MON')).toBe(
      'On days 1, 11, 21 and 31 of the month when it is a Monday at 09:00 UTC',
    );
  });
});

describe('upcomingRuns', () => {
  it('starts after the given moment, in UTC', () => {
    expect(next('0 9 * * MON')).toBe('2026-12-28T09:00:00.000Z');
    expect(next('0 9 * * *', new Date('2026-12-23T09:00:00Z'))).toBe('2026-12-24T09:00:00.000Z');
  });

  it('runs on either day when both day fields are restricted', () => {
    expect(next('0 9 1 * MON')).toBe('2026-12-28T09:00:00.000Z');
    expect(next('0 9 25 * MON')).toBe('2026-12-25T09:00:00.000Z');
  });

  it('counts the posts of the next 30 days and the closest two', () => {
    const runs = upcomingRuns(parseCron('0,10 9 * * *'), NOW);
    expect(runs.count).toBe(60);
    expect(runs.closestMinutes).toBe(10);
    expect(runs.next).toHaveLength(3);
  });

  it('finds 29 February and says when no date ever matches', () => {
    expect(next('0 9 29 2 *')).toBe('2028-02-29T09:00:00.000Z');
    expect(upcomingRuns(parseCron('0 9 31 2 *'), NOW)).toEqual({
      next: [],
      count: 0,
      closestMinutes: null,
    });
  });
});
