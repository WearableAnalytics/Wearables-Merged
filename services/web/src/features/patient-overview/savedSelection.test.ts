import { act, renderHook } from '@testing-library/react';
import { beforeEach, expect, test } from 'vitest';
import { loadSelection, MAX_PATIENTS, useSavedSelection } from './savedSelection';

beforeEach(() => window.localStorage.clear());

test('is still there after a reload, in the same order and only as case IDs', () => {
  const first = renderHook(() => useSavedSelection('user-1'));
  act(() => first.result.current[1](['b', 'a']));
  first.unmount();
  expect(renderHook(() => useSavedSelection('user-1')).result.current[0]).toEqual(['b', 'a']);
  expect({ ...window.localStorage }).toEqual({ 'wearables.patientOverview.user-1': '["b","a"]' });
});

test('each user has an own selection', () => {
  const { result, rerender } = renderHook(({ userId }) => useSavedSelection(userId), {
    initialProps: { userId: 'user-1' },
  });
  act(() => result.current[1](['a']));
  rerender({ userId: 'user-2' });
  expect(result.current[0]).toEqual([]);
  act(() => result.current[1](['b']));
  rerender({ userId: 'user-1' });
  expect(result.current[0]).toEqual(['a']);
});

test('removes repeated IDs and keeps to the limit', () => {
  const { result } = renderHook(() => useSavedSelection('user-1'));
  act(() => result.current[1](['a', 'a', ...Array.from({ length: 100 }, (_, i) => `id-${i}`)]));
  expect(new Set(result.current[0]).size).toBe(MAX_PATIENTS);
  expect(result.current[0]).toHaveLength(MAX_PATIENTS);
});

test.each(['not json', '{"a":1}', 'null', '[1, null, ""]'])('ignores broken storage: %s', (value) => {
  window.localStorage.setItem('wearables.patientOverview.user-1', value);
  expect(loadSelection('user-1')).toEqual([]);
});
