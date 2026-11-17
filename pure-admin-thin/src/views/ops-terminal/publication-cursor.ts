/** Pin a system publication across page/filter requests in one account/date. */
export function createPublicationCursor() {
  let scope = "";
  let date: string | undefined;
  let version: string | undefined;
  return {
    params(key: string) {
      if (scope !== key) {
        scope = key;
        date = undefined;
        version = undefined;
      }
      return { date, publication_version: version };
    },
    accept(result: {
      snapshotDate: string | null;
      publicationVersion?: string | null;
    }) {
      date = result.snapshotDate || undefined;
      version = result.publicationVersion || undefined;
    },
    reset() {
      scope = "";
      date = undefined;
      version = undefined;
    }
  };
}
