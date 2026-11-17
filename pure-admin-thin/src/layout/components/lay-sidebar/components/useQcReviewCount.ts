import { effectScope } from "vue";
import { getQcReviewPendingCount } from "@/api/warehouse-exception";
import { useBadgeCount } from "./useBadgeCount";

/**
 * 本人新品待处理的共享源，管理员也只统计本人负责的事项。
 * 仓库确认聚合计数复用这一份，不因菜单、父组红点或页签重复建立轮询。
 * 全部范围的公司数量由页面独立展示。
 */
let shared: ReturnType<typeof useBadgeCount> | undefined;

export function useQcReviewCount() {
  if (!shared) {
    shared = effectScope(true).run(() =>
      useBadgeCount(async () => {
        const result = await getQcReviewPendingCount();
        return result?.count ?? 0;
      })
    );
  }
  return shared!;
}
