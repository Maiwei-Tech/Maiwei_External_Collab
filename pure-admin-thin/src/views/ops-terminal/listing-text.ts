/** Only legacy line breaks are normalized; Vue still escapes all markup. */
export function readableListingText(value: string | null | undefined): string {
  return String(value || "").replace(/<br\s*\/?\s*>/gi, "\n");
}
