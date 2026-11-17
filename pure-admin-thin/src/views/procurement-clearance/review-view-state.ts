export type ReviewView = { file: string; page: number };
const files = new Set(["multi", "amazon", "australia", "distribution"]);
const key = (id: string) => `clearance.review-view.v1:${id}`;

export function readReviewView(id: string): ReviewView {
  try {
    const value = JSON.parse(sessionStorage.getItem(key(id)) || "null");
    if (value && files.has(value.file))
      return {
        file: value.file,
        page:
          Number.isSafeInteger(value.page) && value.page > 0 ? value.page : 1
      };
  } catch {
    /* Storage unavailable or an obsolete value: use the initial view. */
  }
  return { file: "multi", page: 1 };
}

export function writeReviewView(id: string, value: ReviewView) {
  try {
    sessionStorage.setItem(key(id), JSON.stringify(value));
  } catch {
    /* Navigation still works when browser storage is unavailable. */
  }
}
