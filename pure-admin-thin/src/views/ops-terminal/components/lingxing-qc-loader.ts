import { reactive } from "vue";

interface QcImage {
  id: number;
  status: "idle" | "queued" | "loading" | "ready" | "error";
  url: string;
}

interface QcSource {
  list: (
    sku: string,
    signal: AbortSignal
  ) => Promise<{ fileIds: number[]; count: number }>;
  image: (id: number, signal: AbortSignal) => Promise<Blob>;
}

/** 本页专用：可见图片排队下载，切换 SKU 时废弃旧请求并释放图片。 */
export function createLingxingQcLoader(source: QcSource) {
  const state = reactive({
    sku: "",
    phase: "missing" as "missing" | "loading" | "ready" | "error",
    total: 0,
    images: [] as QcImage[]
  });
  let sequence = 0;
  let controller: AbortController | undefined;
  let downloads = Promise.resolve();

  function clear() {
    sequence += 1;
    controller?.abort();
    for (const image of state.images) {
      if (image.url) URL.revokeObjectURL(image.url);
    }
    state.images = [];
    state.total = 0;
  }

  async function load(sku: string) {
    clear();
    state.sku = sku.trim();
    state.phase = state.sku ? "loading" : "missing";
    if (!state.sku) return;
    const current = sequence;
    const request = new AbortController();
    controller = request;
    try {
      const result = await source.list(state.sku, request.signal);
      if (current !== sequence || request.signal.aborted) return;
      const ids = [...new Set(result.fileIds)].filter(
        id => Number.isSafeInteger(id) && id > 0
      );
      state.total = Math.max(
        ids.length,
        Number.isFinite(result.count) ? Math.max(0, result.count) : 0
      );
      state.images = ids.map(id => ({ id, status: "idle", url: "" }));
      state.phase = "ready";
    } catch {
      if (current === sequence && !request.signal.aborted)
        state.phase = "error";
    }
  }

  function enqueue(id: number) {
    const image = state.images.find(item => item.id === id);
    if (!image || !["idle", "error"].includes(image.status) || !controller)
      return downloads;
    const current = sequence;
    const request = controller;
    image.status = "queued";
    // 整个组件只有一条队列；取消尚未结束时也不并发启动下一张。
    downloads = downloads.then(async () => {
      if (current !== sequence || request.signal.aborted) return;
      image.status = "loading";
      try {
        const blob = await source.image(id, request.signal);
        if (current !== sequence || request.signal.aborted) return;
        image.url = URL.createObjectURL(blob);
        image.status = "ready";
      } catch {
        if (current === sequence && !request.signal.aborted)
          image.status = "error";
      }
    });
    return downloads;
  }

  function imageFailed(id: number, failedUrl: string) {
    const image = state.images.find(item => item.id === id);
    if (!image || image.url !== failedUrl) return;
    if (image.url) URL.revokeObjectURL(image.url);
    image.url = "";
    image.status = "error";
  }

  function dispose() {
    clear();
    state.sku = "";
    state.phase = "missing";
  }

  return { state, load, enqueue, imageFailed, dispose };
}
