import { http } from "@/utils/http";
import { needsPublicImageLookup, rememberPublicImage } from "./publicImageRegistry";

/** Read existing public mappings only. Failure never blocks the original business response. */
export async function prefetchPublicImages(values: readonly unknown[], signal?: AbortSignal): Promise<void> {
  const urls = [...new Set(values.filter(needsPublicImageLookup))];
  if (!urls.length || signal?.aborted) return;
  const controller = new AbortController();
  let stop!: (value: null) => void;
  const aborted = new Promise<null>(resolve => { stop = resolve; });
  const cancel = () => { controller.abort(); stop(null); };
  signal?.addEventListener("abort", cancel, { once: true });
  const timer = setTimeout(cancel, 2000);
  try {
    for (let start = 0; start < urls.length; start += 100) {
      if (controller.signal.aborted) return;
      const batch = urls.slice(start, start + 100);
      const response = await Promise.race([http.request<{ resolved: Record<string, string> }>(
        "post", "/api/portal/image-display/resolve",
        { data: { urls: batch }, signal: controller.signal, timeout: 2000 }
      ), aborted]);
      if (!response || controller.signal.aborted) return;
      const resolved = response?.resolved;
      if (!resolved || typeof resolved !== "object" || Array.isArray(resolved)) continue;
      for (const source of batch) {
        if (Object.hasOwn(resolved, source)) rememberPublicImage(source, resolved[source]);
      }
    }
  } catch {
    // A missing mapping, timeout or denied lookup retains the source URL.
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", cancel);
  }
}
