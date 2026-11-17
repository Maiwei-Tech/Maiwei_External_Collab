/**
 * Todo 页面内部共享类型。
 *
 * View — 当前选中的视图(左侧栏 + 中区列表都用它判断展示)。
 * SmartCounts — 4 个智能视图 + 未分类的徽章数字(由父组件 index.vue 计算)。
 */

export type View =
  | { kind: "all" }
  | { kind: "today" }
  | { kind: "overdue" }
  | { kind: "done" }
  | { kind: "uncategorized" } // list_id IS NULL 的任务
  | { kind: "list"; listId: number };

export interface SmartCounts {
  all: number; // pending 总数
  today: number; // pending && due_at in today
  overdue: number; // pending && due_at < now
  done: number; // 所有 done 任务(含历史)
  uncategorized: number; // pending && list_id IS NULL
}

export function viewsEqual(a: View, b: View): boolean {
  if (a.kind !== b.kind) return false;
  if (a.kind === "list" && b.kind === "list") return a.listId === b.listId;
  return true;
}
