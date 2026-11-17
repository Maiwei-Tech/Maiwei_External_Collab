import { onBeforeUnmount, ref, watch, type Ref } from "vue";
import {
  getUrgencyStatus,
  type UrgencyStatus,
  type UrgencyStatusRequest
} from "@/api/warehouse-urgency";

/** 每次列表换页批量读取；旧请求不能覆盖新一页，失败不能冒充“没有加急”。 */
export function usePoUrgency<T>(
  rows: Ref<T[]>,
  select: (rows: T[]) => UrgencyStatusRequest
) {
  const data = ref<UrgencyStatus>({ packages: {}, units: {}, orders: {} });
  const error = ref("");
  let revision = 0;
  let controller: AbortController | undefined;
  async function refresh() {
    const value = rows.value;
    const ticket = ++revision;
    controller?.abort();
    data.value = { packages: {}, units: {}, orders: {} };
    error.value = "";
    if (!value.length) return;
    controller = new AbortController();
    try {
      const request = select(value);
      const packages = [...new Set(request.package_ids || [])];
      const units = [...new Set(request.unit_ids || [])];
      const orders = [...new Set(request.order_sns || [])];
      const merged: UrgencyStatus = { packages: {}, units: {}, orders: {} };
      // 每页可能包含多板多件；分批遵守服务端上限，不截断末尾货物。
      const count = Math.max(
        Math.ceil(packages.length / 100),
        Math.ceil(units.length / 200),
        Math.ceil(orders.length / 100)
      );
      for (let i = 0; i < count; i++) {
        const got = await getUrgencyStatus(
          {
            package_ids: packages.slice(i * 100, (i + 1) * 100),
            unit_ids: units.slice(i * 200, (i + 1) * 200),
            order_sns: orders.slice(i * 100, (i + 1) * 100)
          },
          controller.signal
        );
        if (ticket !== revision) return;
        Object.assign(merged.packages, got.packages);
        Object.assign(merged.units, got.units);
        Object.assign(merged.orders, got.orders);
      }
      if (ticket === revision) data.value = merged;
    } catch {
      if (ticket === revision)
        error.value = "采购加急标记暂时读取失败，请刷新重试。";
    }
  }
  watch(rows, refresh, { immediate: true });
  onBeforeUnmount(() => {
    ++revision;
    controller?.abort();
  });
  return { poUrgency: data, poUrgencyError: error, refreshPoUrgency: refresh };
}
