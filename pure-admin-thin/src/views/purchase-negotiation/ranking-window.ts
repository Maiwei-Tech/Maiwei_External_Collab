export const RANKING_PAGE_SIZE = 12;

export function rankingWindow(total: number, start: number) {
  const first = Math.max(
    0,
    Math.min(Math.round(start), total - RANKING_PAGE_SIZE)
  );
  return { start: first, end: Math.min(first + RANKING_PAGE_SIZE, total) };
}

/** Normalize wheel pixels/lines/pages; accumulate small trackpad gestures. */
export function rankingWheel(delta: number, mode: number, remainder: number) {
  const pixels = delta * (mode === 1 ? 16 : mode === 2 ? 480 : 1);
  const carried = Math.sign(remainder) === Math.sign(pixels) ? remainder : 0;
  const distance = Math.max(-480, Math.min(480, pixels + carried));
  const rows = Math.trunc(distance / 40) || 0;
  return { rows, remainder: distance - rows * 40 };
}
