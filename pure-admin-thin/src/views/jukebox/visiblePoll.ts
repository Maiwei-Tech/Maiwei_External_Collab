export function createVisiblePoll(
  refresh: (signal: AbortSignal) => Promise<void>,
  page: Pick<Document, "hidden" | "addEventListener" | "removeEventListener">
) {
  let running = false;
  let scope: AbortController | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;

  function pause() {
    scope?.abort();
    scope = undefined;
    clearTimeout(timer);
  }

  async function tick(current: AbortController) {
    try {
      await refresh(current.signal);
    } finally {
      if (
        running &&
        !page.hidden &&
        scope === current &&
        !current.signal.aborted
      ) {
        timer = setTimeout(() => void tick(current), 3000);
      }
    }
  }

  function visibility() {
    pause();
    if (!running || page.hidden) return;
    scope = new AbortController();
    void tick(scope);
  }

  return {
    start() {
      if (running) return;
      running = true;
      page.addEventListener("visibilitychange", visibility);
      visibility();
    },
    stop() {
      running = false;
      page.removeEventListener("visibilitychange", visibility);
      pause();
    }
  };
}
