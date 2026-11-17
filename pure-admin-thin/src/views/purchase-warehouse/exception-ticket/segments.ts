/**
 * 队列分段 —— 容器(自动选中 / 跟随状态变化)与队列(段头 / 行过滤)共用同一张表。
 *
 * 段名说的是「这单现在停在谁手上」。决策人那一侧把「待决策」叫成「待我决定」—— 主语是他;
 * 「待关闭复核」是 admin 的事,决策人视图里并进「处理中」,免得他名下的单凭空消失。
 */
export interface QueueSegment {
  key: string;
  label: string;
  statuses: string[];
}

export const SEGMENTS_MINE: QueueSegment[] = [
  { key: "待决策", label: "待我决定", statuses: ["待决策"] },
  { key: "处理中", label: "处理中", statuses: ["处理中", "待关闭复核"] },
  { key: "已关闭", label: "已关闭", statuses: ["已关闭"] }
];

export const SEGMENTS_ALL: QueueSegment[] = [
  { key: "待决策", label: "待决策", statuses: ["待决策"] },
  { key: "处理中", label: "处理中", statuses: ["处理中"] },
  { key: "待关闭复核", label: "待复核", statuses: ["待关闭复核"] },
  { key: "已关闭", label: "已关闭", statuses: ["已关闭"] }
];

export function segmentsFor(scope: "all" | "mine"): QueueSegment[] {
  return scope === "all" ? SEGMENTS_ALL : SEGMENTS_MINE;
}

/** 某个状态落在哪一段;找不到时退回第一段(不会发生,兜底给类型用)。 */
export function segmentOf(scope: "all" | "mine", status: string): string {
  const segs = segmentsFor(scope);
  return (segs.find(s => s.statuses.includes(status)) ?? segs[0]).key;
}
