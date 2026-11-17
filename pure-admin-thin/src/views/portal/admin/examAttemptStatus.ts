export interface ExamAttemptStatusInput {
  status: string;
  ai_pending_count?: number;
  ai_failed_count?: number;
}

export type ExamAttemptStatusType = "success" | "warning" | "info" | "danger";

export function examAttemptStatus(attempt: ExamAttemptStatusInput): {
  type: ExamAttemptStatusType;
  label: string;
} {
  if (attempt.status === "graded") {
    return { type: "success", label: "已完成" };
  }
  if (attempt.status === "submitted" && (attempt.ai_failed_count || 0) > 0) {
    return { type: "danger", label: "AI 失败 / 需人工" };
  }
  if (attempt.status === "submitted" && (attempt.ai_pending_count || 0) > 0) {
    return { type: "warning", label: "AI 判分中" };
  }
  if (attempt.status === "submitted") {
    return { type: "warning", label: "待评分" };
  }
  return { type: "info", label: "进行中" };
}
