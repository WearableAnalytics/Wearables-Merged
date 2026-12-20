import { expect, test } from 'vitest';
import { getPageWidth, PAGE_WIDTH_CLASS } from './pageWidth';

test('case pages and the dashboard preview use the full width', () => {
  expect(getPageWidth('/cases/abc')).toBe('full');
  expect(getPageWidth('/cases/abc/dashboard')).toBe('full');
  expect(getPageWidth('/dev/dashboard')).toBe('full');
});

test('the clinician pages use the wide layout', () => {
  expect(getPageWidth('/clinical/ask')).toBe('wide');
  expect(getPageWidth('/clinical/handover')).toBe('wide');
});

test('other pages use the default width', () => {
  expect(getPageWidth('/')).toBe('default');
  expect(getPageWidth('/overview')).toBe('default');
  expect(getPageWidth('/cases/abc/other')).toBe('default');
  expect(getPageWidth('/clinical')).toBe('default');
});

test('each width maps to its container classes', () => {
  expect(PAGE_WIDTH_CLASS.full).toBe('w-full');
  expect(PAGE_WIDTH_CLASS.wide).toBe('mx-auto w-full max-w-[1600px]');
  expect(PAGE_WIDTH_CLASS.default).toBe('mx-auto max-w-[1100px]');
});
