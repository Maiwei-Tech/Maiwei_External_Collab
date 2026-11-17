import { nextTick, onBeforeUnmount, watch } from "vue";
import { localProductImage } from "@/utils/imageDisplay";
import { localMarkdownImageHtml } from "@/utils/markdownImageDisplay";
import { prefetchPublicImages } from "@/utils/publicImageCache";
import { needsPublicImageLookup } from "@/utils/publicImageRegistry";

/** Rerender the preview through md-editor's public API; never edit Markdown or restart the editor. */
export function usePublicMarkdownImages(markdown: () => string, rerender: () => void) {
  const ready = new Set<string>(), queued = new Set<string>();
  let version = 0, scheduled = false, disposed = false;
  let controller: AbortController | undefined;
  watch(markdown, () => {
    version++;
    controller?.abort();
    ready.clear(); queued.clear(); scheduled = false;
  }, { flush: "sync" });
  onBeforeUnmount(() => { disposed = true; version++; controller?.abort(); });
  function schedule() {
    if (scheduled) return;
    scheduled = true;
    const current = version;
    void Promise.resolve().then(async () => {
      if (disposed || current !== version) return;
      const request = new AbortController();
      controller = request;
      const urls = [...queued]; queued.clear();
      await prefetchPublicImages(urls, request.signal);
      if (disposed || current !== version || request.signal.aborted) return;
      urls.forEach(url => ready.add(url));
      scheduled = false;
      await nextTick();
      if (!disposed && current === version) rerender();
    });
  }
  return (html: string) => localMarkdownImageHtml(html, source => {
    if (needsPublicImageLookup(source) && !ready.has(source)) {
      queued.add(source);
      schedule();
      return "";
    }
    return localProductImage(source);
  });
}
