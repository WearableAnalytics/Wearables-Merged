import { afterEach, describe, expect, test } from 'vitest';
import { addDays, dayRange, daysBetween, fmtDateTime, fmtDay, fmtNumber, fmtShortDay, fmtSd } from './format';

afterEach(() => {
  Object.defineProperty(window.navigator, 'language', { value: 'en-GB', configurable: true });
});

describe('dates', () => {
  test('a night reads as weekday, day and month, never as an ISO date', () => {
    expect(fmtDay('2026-03-12')).toBe('Thu 12 Mar');
    expect(fmtShortDay('2026-03-12')).toBe('12 Mar');
  });

  test('a time reads as day, month and 24-hour clock in the given time zone', () => {
    expect(fmtDateTime('2026-03-15T05:30:00Z', 'Europe/Berlin')).toBe('15 Mar, 06:30');
  });

  test('follow the language of the pages, not of the browser', () => {
    Object.defineProperty(window.navigator, 'language', { value: 'zh-TW', configurable: true });
    expect(fmtDay('2026-03-12')).toBe('Thu 12 Mar');
    expect(fmtNumber(8432)).toBe('8,432');
  });

  test('day arithmetic ignores the local time zone', () => {
    expect(addDays('2026-03-14', -6)).toBe('2026-03-08');
    expect(daysBetween('2026-03-08', '2026-03-14')).toBe(6);
    expect(dayRange('2026-03-12', '2026-03-14')).toEqual(['2026-03-12', '2026-03-13', '2026-03-14']);
  });
});

describe('numbers', () => {
  test('keep fewer decimals the larger the value', () => {
    expect(fmtNumber(8432)).toBe('8,432');
    expect(fmtNumber(22.54)).toBe('22.5');
    expect(fmtNumber(0.75)).toBe('0.75');
    expect(fmtNumber(null)).toBe('–');
  });

  test('a z value reads as signed standard deviations', () => {
    expect(fmtSd(0.3)).toBe('+0.3 SD');
    expect(fmtSd(-2)).toBe('−2.0 SD');
  });
});
