export interface ReviewDraft {
  key: string;
  week: string;
  sid: string;
  listing_asin: string;
  note: string;
}

/** Serial internal reviews, not an atomic batch or an external execution command. */
export async function submitWeeklyReviews(
  rows: ReviewDraft[],
  save: (row: ReviewDraft) => Promise<unknown>,
  stillCurrent: () => boolean,
  saved: (key: string) => void
) {
  let succeeded = 0;
  for (const row of rows) {
    if (!stillCurrent()) return { succeeded, remaining: rows.length - succeeded, interrupted: true };
    try {
      await save(row);
      succeeded++;
      if (stillCurrent()) saved(row.key);
    } catch {
      // A timeout may have committed. Keep this and subsequent drafts for review,
      // stop the batch, and never automatically retry an uncertain write.
      return { succeeded, remaining: rows.length - succeeded, interrupted: false };
    }
  }
  return { succeeded, remaining: 0, interrupted: false };
}
