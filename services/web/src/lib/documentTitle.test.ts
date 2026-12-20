import { expect, test } from 'vitest';
import { getDocumentTitle } from './documentTitle';

test('the clinician pages have their own tab titles', () => {
  expect(getDocumentTitle('/clinical/ask')).toBe('Ask about a patient | Charité Wearables platform');
  expect(getDocumentTitle('/clinical/handover')).toBe('Shift handover | Charité Wearables platform');
  expect(getDocumentTitle('/clinical/rules')).toBe('Watch rules | Charité Wearables platform');
  expect(getDocumentTitle('/clinical/groups')).toBe('Patient groups | Charité Wearables platform');
});
