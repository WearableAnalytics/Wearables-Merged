export type TileSize = 'large' | 'medium' | 'small';

export type TileLayout = {
  size: TileSize;
  columns: number;
  tileWidth: number;
  tileHeight: number;
};

export const TILE_GAP = 12;
export const MAX_TILE = { width: 480, height: 320 };

// Smallest tile of each size that still holds a name of two lines and all four vitals.
export const MIN_TILE: Record<TileSize, { width: number; height: number }> = {
  large: { width: 360, height: 250 },
  medium: { width: 260, height: 205 },
  small: { width: 200, height: 180 },
};

const howMany = (available: number, tile: number) =>
  Math.floor((available + TILE_GAP) / (tile + TILE_GAP));

const share = (available: number, count: number) =>
  Math.floor((available - (count - 1) * TILE_GAP) / count);

/**
 * Picks the largest tile size that shows all patients without scrolling, otherwise the smallest
 * size with scrolling. Fills as few rows as possible, with as few columns as these rows need.
 */
export function getTileLayout(count: number, width: number, height: number): TileLayout {
  for (const size of ['large', 'medium', 'small'] as const) {
    const min = MIN_TILE[size];
    const maxColumns = howMany(width, min.width);
    if (count < 1 || maxColumns < 1) continue;
    const rows = Math.ceil(count / maxColumns);
    if (rows > howMany(height, min.height)) continue;
    const columns = Math.ceil(count / rows);
    return {
      size,
      columns,
      tileWidth: Math.min(MAX_TILE.width, share(width, columns)),
      tileHeight: Math.min(MAX_TILE.height, share(height, rows)),
    };
  }

  const columns = Math.max(1, Math.min(count, howMany(width, MIN_TILE.small.width)));
  return {
    size: 'small',
    columns,
    tileWidth: Math.max(0, Math.min(MAX_TILE.width, share(width, columns))),
    tileHeight: MIN_TILE.small.height,
  };
}
