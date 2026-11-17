import { ref, watch, onBeforeUnmount } from "vue";

/** Authenticated previews: load visible cards, cap concurrency and discard stale responses. */
export function useHistoryThumbnails(
  rows: () => { id: number }[],
  load: (id: number, signal: AbortSignal) => Promise<Blob>
) {
  const thumbs = ref<Record<number, string>>({});
  const nodes = new Map<number, Element>();
  const pending = new Map<number, AbortController>();
  const queue = new Set<number>();
  let wanted = new Set<number>();
  let active = 0;
  let disposed = false;
  const observer =
    typeof IntersectionObserver === "undefined"
      ? null
      : new IntersectionObserver(
          entries => {
            for (const entry of entries) {
              if (!entry.isIntersecting) continue;
              const id = Number(
                (entry.target as HTMLElement).dataset.historyImage
              );
              queue.add(id);
              observer?.unobserve(entry.target);
            }
            drain();
          },
          { rootMargin: "200px" }
        );

  function drain() {
    while (!disposed && active < 4 && queue.size) {
      const id = queue.values().next().value!;
      queue.delete(id);
      if (!wanted.has(id) || thumbs.value[id] || pending.has(id)) continue;
      const controller = new AbortController();
      pending.set(id, controller);
      active++;
      void load(id, controller.signal)
        .then(blob => {
          if (!disposed && !controller.signal.aborted && wanted.has(id)) {
            thumbs.value[id] = URL.createObjectURL(blob);
          }
        })
        .catch(() => {
          /* Keep the existing placeholder. */
        })
        .finally(() => {
          if (pending.get(id) === controller) pending.delete(id);
          active--;
          drain();
        });
    }
  }

  watch(
    () => rows().map(row => row.id),
    ids => {
      wanted = new Set(ids);
      for (const [id, url] of Object.entries(thumbs.value)) {
        if (!wanted.has(Number(id))) {
          URL.revokeObjectURL(url);
          delete thumbs.value[Number(id)];
        }
      }
      for (const [id, controller] of pending) {
        if (!wanted.has(id)) {
          controller.abort();
          pending.delete(id);
        }
      }
      for (const id of queue) if (!wanted.has(id)) queue.delete(id);
      for (const [id, node] of nodes) {
        if (!wanted.has(id)) {
          observer?.unobserve(node);
          nodes.delete(id);
        }
      }
      if (!observer) {
        ids.forEach(id => queue.add(id));
        drain();
      }
    },
    { immediate: true }
  );

  function observeThumb(id: number, node: unknown) {
    const old = nodes.get(id);
    if (old) observer?.unobserve(old);
    nodes.delete(id);
    if (node instanceof Element && wanted.has(id) && !thumbs.value[id]) {
      (node as HTMLElement).dataset.historyImage = String(id);
      nodes.set(id, node);
      observer?.observe(node);
    }
  }

  onBeforeUnmount(() => {
    disposed = true;
    observer?.disconnect();
    pending.forEach(controller => controller.abort());
    Object.values(thumbs.value).forEach(url => URL.revokeObjectURL(url));
    thumbs.value = {};
    queue.clear();
  });
  return { thumbs, observeThumb };
}
