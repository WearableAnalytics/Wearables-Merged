import { expect, test } from 'vitest';
import { getTileLayout, MAX_TILE, TILE_GAP } from './tileLayout';

// Room for the tiles, measured in the browser: the window without header and margins
const SCREENS = {
  fullHd: [1854, 821], // window of 1920 x 945, the rest is taken by the browser
  laptop: [1374, 646], // 1440 x 770
  tablet: [958, 644], // 1024 x 768
  phone: [333, 519], // 375 x 667
  fourK: [3774, 1826], // 3840 x 1950
} as const;

test.each([
  ['fullHd', 1, 1, 'large', 'fits'],
  ['fullHd', 6, 3, 'large', 'fits'],
  ['fullHd', 12, 4, 'large', 'fits'],
  ['fullHd', 20, 7, 'small', 'fits'],
  ['fullHd', 32, 8, 'small', 'fits'],
  ['fullHd', 64, 8, 'small', 'scrolls'],
  ['laptop', 1, 1, 'large', 'fits'],
  ['laptop', 6, 3, 'large', 'fits'],
  ['laptop', 12, 4, 'medium', 'fits'],
  ['laptop', 20, 6, 'small', 'scrolls'],
  ['laptop', 32, 6, 'small', 'scrolls'],
  ['laptop', 64, 6, 'small', 'scrolls'],
  ['tablet', 1, 1, 'large', 'fits'],
  ['tablet', 6, 3, 'medium', 'fits'],
  ['tablet', 12, 4, 'small', 'fits'],
  ['tablet', 20, 4, 'small', 'scrolls'],
  ['tablet', 64, 4, 'small', 'scrolls'],
  ['phone', 1, 1, 'medium', 'fits'],
  ['phone', 6, 1, 'small', 'scrolls'],
  ['phone', 64, 1, 'small', 'scrolls'],
  ['fourK', 64, 10, 'large', 'fits'],
] as const)('%s, %i patients: %i columns, %s, %s', (screen, count, columns, size, fit) => {
  const [width, height] = SCREENS[screen];
  const layout = getTileLayout(count, width, height);
  const rows = Math.ceil(count / layout.columns);
  const usedHeight = rows * layout.tileHeight + (rows - 1) * TILE_GAP;
  expect([layout.columns, layout.size, usedHeight > height ? 'scrolls' : 'fits']).toEqual([columns, size, fit]);
});

test.each(Object.entries(SCREENS))('is never wider than the screen: %s', (_, [width, height]) => {
  for (let count = 1; count <= 64; count += 1) {
    const { columns, tileWidth } = getTileLayout(count, width, height);
    expect(columns).toBeLessThanOrEqual(count);
    expect(columns * tileWidth + (columns - 1) * TILE_GAP).toBeLessThanOrEqual(width);
  }
});

test('one patient does not fill a large screen', () => {
  const [width, height] = SCREENS.fullHd;
  expect(getTileLayout(1, width, height)).toMatchObject({
    tileWidth: MAX_TILE.width,
    tileHeight: MAX_TILE.height,
  });
});

test('works without patients and without any room', () => {
  expect(getTileLayout(0, 1000, 800).columns).toBe(1);
  expect(getTileLayout(6, 0, 0)).toMatchObject({ columns: 1, tileWidth: 0 });
});
