import { computed, effectScope, type ComputedRef, type Ref } from "vue";
import { getExceptionPendingCount } from "@/api/warehouse-exception";
import { useBadgeCount } from "./useBadgeCount";
import { useQcReviewCount } from "./useQcReviewCount";

let shared:
  | {
      count: ComputedRef<number>;
      productCount: Ref<number>;
      exceptionCount: Ref<number>;
      refresh: () => Promise<void>;
    }
  | undefined;

/** 菜单、父组红点和两个页签共用；每个业务源各一份轮询与身份隔离。 */
export function useWarehouseConfirmationCount() {
  if (!shared) {
    shared = effectScope(true).run(() => {
      const product = useQcReviewCount();
      const exception = useBadgeCount(async () => {
        const result = await getExceptionPendingCount();
        return result?.count ?? 0;
      });
      return {
        count: computed(() => product.count.value + exception.count.value),
        productCount: product.count,
        exceptionCount: exception.count,
        async refresh() {
          await Promise.all([product.refresh(), exception.refresh()]);
        }
      };
    });
  }
  return shared!;
}
