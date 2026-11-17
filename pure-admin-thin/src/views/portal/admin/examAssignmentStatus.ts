import type { AssignmentBatchMetrics, AssignmentStatus } from "@/api/exam";

/**
 * 员工指派派生状态 + 批次聚合口径的展示映射。
 *
 * 状态 9 态来自设计 §6.6,由后端 `assignments.assignment_status` 现算下发 ——
 * 前端只负责翻译成中文,不复制任何资格判断。
 * 聚合口径见设计 §6.7:通过人数 / 通过率没有及格线时是 null,必须显示「未设及格线」,
 * **不能伪造成 0%**。
 */

type Tone = "default" | "brand" | "success" | "warning" | "danger";

const STATUS_LABELS: Record<AssignmentStatus, { label: string; tone: Tone }> = {
  not_started: { label: "未参加", tone: "default" },
  in_progress: { label: "进行中", tone: "brand" },
  grading: { label: "判分中", tone: "brand" },
  passed: { label: "已通过", tone: "success" },
  completed: { label: "已完成", tone: "success" },
  failed_retryable: { label: "未通过 · 可重考", tone: "warning" },
  failed_final: { label: "未通过", tone: "danger" },
  expired: { label: "已逾期", tone: "danger" },
  canceled: { label: "已取消", tone: "default" }
};

export function assignmentStatusMeta(status: AssignmentStatus | string): {
  label: string;
  tone: Tone;
} {
  return (
    STATUS_LABELS[status as AssignmentStatus] ?? {
      label: status,
      tone: "default"
    }
  );
}

/** 批次详情名单的状态筛选项(全 9 态 + 全部)。 */
export const ASSIGNMENT_STATUS_OPTIONS: { value: string; label: string }[] = [
  { value: "", label: "全部状态" },
  ...(Object.keys(STATUS_LABELS) as AssignmentStatus[]).map(value => ({
    value,
    label: STATUS_LABELS[value].label
  }))
];

/** 设计 §7.3 的稳定错误码 —— 名单里 blocked_reason 直接复用同一张表。 */
const BLOCKED_REASON_LABELS: Record<string, string> = {
  assignment_canceled: "指派已取消",
  assignment_expired: "已过截止日",
  paper_inactive: "试卷已停用",
  paper_audience_mismatch: "试卷受众不符",
  paper_pool_insufficient: "题池不足,无法按冻结抽题规则出卷",
  attempts_exhausted: "考试次数已用尽",
  retake_not_ready: "未到重考间隔",
  attempt_already_submitted: "答卷已提交",
  assignment_has_active_attempt: "已有进行中答卷"
};

export function blockedReasonLabel(code: string | null): string {
  if (!code) return "";
  return BLOCKED_REASON_LABELS[code] ?? code;
}

/** 完成率 = 已提交 ÷ 应考;应考为 0 时后端给 null。 */
export function completionRateText(metrics: AssignmentBatchMetrics): string {
  if (metrics.completion_rate === null) return "—";
  return `${Math.round(metrics.completion_rate * 100)}%`;
}

/**
 * 通过率(设计 §6.7 关键口径)。
 *
 * 后端 `pass_rate` 为 null 有**两种**不同含义,靠 `passed_count` 区分:
 * - `passed_count === null` → 该批次没设及格线 → 「未设及格线」
 * - `passed_count !== null` 但 `pass_rate === null` → 设了及格线但还没人判分 → 「暂无判分」
 *
 * 两种都**不是** 0%。
 */
export function passRateText(metrics: AssignmentBatchMetrics): string {
  if (metrics.passed_count === null) return "未设及格线";
  if (metrics.pass_rate === null) return "暂无判分";
  return `${Math.round(metrics.pass_rate * 100)}%`;
}

/**
 * 通过 / 未通过**人数**列(设计 §8.2)。与 passRateText 同一套 null 纪律:
 * `passed_count` / `failed_count` 为 null = 该批次没设及格线 → 「—」,**绝不印成 0**
 * (0 是「设了及格线但一个都没过」,是完全不同的事实)。
 */
export function scoredCountText(value: number | null): string {
  return value === null ? "—" : String(value);
}

/**
 * 跨批次汇总「已通过」—— 未设及格线的批次(passed_count === null)不参与求和,
 * 也不按 0 计入,只在 caption 里说明有几个批次没设及格线。
 */
export function aggregatePassed(list: { metrics: AssignmentBatchMetrics }[]): {
  /** null = 所有批次都没设及格线 → 展示「—」+「未设及格线」 */
  passed: number | null;
  /** 未设及格线的批次数,用于 caption 提示口径 */
  noPassLineBatches: number;
} {
  const scored = list.filter(item => item.metrics.passed_count !== null);
  return {
    passed: scored.length
      ? scored.reduce((sum, item) => sum + (item.metrics.passed_count ?? 0), 0)
      : null,
    noPassLineBatches: list.length - scored.length
  };
}

/**
 * 「已通过」指标卡的 caption。
 *
 * `batchCount === 0` 必须**先于** passed===null 分支返回:aggregatePassed([]) 的 passed
 * 也是 null,但那是「一个批次都没有」,不是「批次都没设及格线」—— 后者会对着空列表
 * 断言一件根本不存在的事(MetricGrid 渲染在 EmptyState 之上,新装环境一进页面就看得到)。
 */
export function passedCaptionText(args: {
  batchCount: number;
  passed: number | null;
  noPassLineBatches: number;
  gradedCount: number;
}): string {
  if (args.batchCount === 0) return "暂无批次";
  if (args.passed === null) return "所选批次均未设及格线";
  if (args.noPassLineBatches > 0)
    return `不含 ${args.noPassLineBatches} 个未设及格线的批次`;
  return `已判分 ${args.gradedCount} 人`;
}
