import { onBeforeUnmount, ref } from "vue";
import { BlobSlot, errorMessage, RequestGate } from "./logic";

export function useProtectedBlob() {
  const url = ref("");
  const loading = ref(false);
  const error = ref("");
  const gate = new RequestGate();
  const slot = new BlobSlot();
  function clear() {
    gate.cancel();
    slot.clear();
    url.value = "";
    error.value = "";
    loading.value = false;
  }
  async function load(
    fetcher: (signal: AbortSignal) => Promise<Blob>,
    kind: "image" | "pdf" | "file" = "file"
  ) {
    clear();
    const request = gate.begin();
    loading.value = true;
    try {
      const blob = await fetcher(request.signal);
      if (!request.current()) return;
      const allowed =
        kind === "image"
          ? ["image/jpeg", "image/png", "image/webp", "image/gif", "image/bmp"]
          : ["application/pdf"];
      if (kind !== "file" && !allowed.includes(blob.type.split(";")[0])) {
        error.value = "文件类型与预览不符，请下载核对";
        return;
      }
      url.value = slot.replace(blob);
    } catch (e) {
      if (request.current()) error.value = errorMessage(e);
    } finally {
      if (request.current()) loading.value = false;
    }
  }
  onBeforeUnmount(clear);
  return { url, loading, error, load, clear };
}
