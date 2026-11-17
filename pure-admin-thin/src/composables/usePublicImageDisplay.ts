import { onBeforeUnmount, shallowRef, watch } from "vue";
import { localProductImage } from "@/utils/imageDisplay";
import { prefetchPublicImages } from "@/utils/publicImageCache";
import { needsPublicImageLookup } from "@/utils/publicImageRegistry";

/** Prop-backed public pictures wait for metadata lookup before using their remote fallback. */
export function usePublicImageDisplay(sources: () => readonly unknown[]) {
  const ready = shallowRef(new Set<unknown>());
  let controller: AbortController | undefined;
  watch(sources, async values => {
    controller?.abort();
    const current = new AbortController();
    controller = current;
    ready.value = new Set();
    await prefetchPublicImages(values, current.signal);
    if (!current.signal.aborted && controller === current) ready.value = new Set(values);
  }, { immediate: true, flush: "sync" });
  onBeforeUnmount(() => controller?.abort());
  return (source: string, thumbnail = false) =>
    needsPublicImageLookup(source) && !ready.value.has(source)
      ? "" : localProductImage(source, thumbnail);
}
