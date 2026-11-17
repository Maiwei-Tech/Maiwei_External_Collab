import {
  computed,
  onActivated,
  onBeforeUnmount,
  onDeactivated,
  ref,
  watch
} from "vue";
import {
  lookupTrackTasks,
  type TrackLookupIdentity,
  type TrackLookupItem
} from "@/api/restock-tracking";

export function trackIdentityKey(item: TrackLookupIdentity) {
  return JSON.stringify([
    String(item.sid).trim(),
    item.asin.trim(),
    item.sellerSku.trim()
  ]);
}

/** 当前页附加查询；独立于产品队列，离页或上下文变化立即丢弃旧结果。 */
export function useRestockTracking(
  context: () => {
    enabled: boolean;
    scope: string;
    items: TrackLookupIdentity[];
  }
) {
  const active = ref(true);
  const matches = ref<Record<string, TrackLookupItem>>({});
  const pending = ref(false);
  const error = ref("");
  let sequence = 0;
  let controller: AbortController | null = null;
  const contextKey = computed(() => JSON.stringify([active.value, context()]));

  async function reload() {
    const request = ++sequence;
    controller?.abort();
    controller = null;
    matches.value = {};
    error.value = "";
    pending.value = false;
    const current = context();
    if (!active.value || !current.enabled) return;
    const items = [
      ...new Map(
        current.items
          .map(item => ({
            sid: String(item.sid).trim(),
            asin: item.asin.trim(),
            sellerSku: item.sellerSku.trim()
          }))
          .filter(item => item.sid && item.asin && item.sellerSku)
          .map(item => [trackIdentityKey(item), item])
      ).values()
    ];
    if (!items.length) return;
    const key = contextKey.value;
    const requested = new Set(items.map(trackIdentityKey));
    controller = new AbortController();
    pending.value = true;
    const isCurrent = () =>
      request === sequence &&
      active.value &&
      context().enabled &&
      key === contextKey.value;
    try {
      const result = await lookupTrackTasks(items, controller.signal);
      if (!isCurrent()) return;
      if (!result.ready) {
        error.value = "备货跟踪数据尚未就绪";
        return;
      }
      matches.value = Object.fromEntries(
        result.items
          .filter(item => requested.has(trackIdentityKey(item)))
          .map(item => [trackIdentityKey(item), item])
      );
    } catch (cause: any) {
      if (!isCurrent()) return;
      error.value =
        cause?.response?.status === 403
          ? "当前无权查询备货跟踪状态"
          : cause?.response?.status === 409
            ? "备货身份对应多条任务，请核对后重试"
            : "备货跟踪状态查询失败，尚不能判断是否有任务";
    } finally {
      if (request === sequence) pending.value = false;
    }
  }

  watch(contextKey, () => void reload(), { immediate: true, flush: "sync" });
  onActivated(() => {
    active.value = true;
  });
  onDeactivated(() => {
    active.value = false;
  });
  onBeforeUnmount(() => {
    active.value = false;
    controller?.abort();
    sequence++;
  });
  return {
    pending,
    error,
    reload,
    taskFor: (item: TrackLookupIdentity) =>
      active.value && context().enabled
        ? matches.value[trackIdentityKey(item)]
        : undefined
  };
}
