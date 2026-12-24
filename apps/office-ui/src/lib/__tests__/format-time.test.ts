import { describe, it, expect } from 'vitest';
import { formatDuration, formatUtc, formatYourTime } from '../format-time';

describe('formatDuration', () => {
  it('formats seconds, minutes and hours compactly', () => {
    expect(formatDuration(42.4)).toBe('42s');
    expect(formatDuration(725)).toBe('12m 5s');
    expect(formatDuration(720)).toBe('12m');
    expect(formatDuration(3725.4)).toBe('1h 2m');
    expect(formatDuration(7200)).toBe('2h');
  });

  it('returns an empty string for unusable input', () => {
    expect(formatDuration(-1)).toBe('');
    expect(formatDuration(Number.NaN)).toBe('');
  });
});

describe('formatUtc', () => {
  it('names the day and the clock', () => {
    expect(formatUtc('2026-12-28T09:05:00Z')).toBe('Mon 28 Dec 2026, 09:05 UTC');
    expect(formatUtc('2026-12-28T00:00:00Z')).toBe('Mon 28 Dec 2026, 00:00 UTC');
  });

  it('returns an empty string for unusable input', () => {
    expect(formatUtc('not a date')).toBe('');
  });
});

describe('formatYourTime', () => {
  it('shows the same moment on the reader’s clock', () => {
    expect(formatYourTime('2026-12-28T15:00:00Z', 'America/Mexico_City')).toBe('09:00 your time');
  });

  it('names the weekday when it is another day there', () => {
    expect(formatYourTime('2026-12-28T03:00:00Z', 'America/Mexico_City')).toBe(
      'Sun 21:00 your time',
    );
  });

  it('says nothing when the clocks agree', () => {
    expect(formatYourTime('2026-12-28T15:00:00Z', 'UTC')).toBe('');
  });
});
