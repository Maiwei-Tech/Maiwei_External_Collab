import type { FbaRun } from "@/api/fba-inbound";

/** 货件记录负责防重；自动任务的执行状态以队列为准，不改货件状态机。 */
export function runState(run: FbaRun) {
  const job = run.automationJob?.status === "MANUAL_TAKEN_OVER" ? undefined : run.automationJob;
  const status = job?.status || run.status;
  const abandoned = !job && run.isAbandoned;
  const labels: Record<string, string> = {
    PLANNING: "规划中",
    CONFIRMING: "确认中",
    AWAITING_CONFIRMATION: "待确认",
    QUEUED: "排队中",
    RUNNING: "执行中",
    WAITING_DATA: "等待补资料",
    FAILED: "已失败",
    PARTIAL_SUCCESS: "部分完成",
    NEEDS_RECONCILIATION: "待核实",
    COMPLETED: "已完成"
  };
  return {
    label: abandoned ? "已放弃" : labels[status] || status,
    tone:
      status === "COMPLETED"
        ? "ok"
        : status === "FAILED"
          ? abandoned
            ? "muted"
            : "bad"
          : [
                "PARTIAL_SUCCESS",
                "NEEDS_RECONCILIATION",
                "WAITING_DATA",
                "AWAITING_CONFIRMATION"
              ].includes(status)
            ? "warn"
            : "run",
    busy: ["PLANNING", "CONFIRMING", "RUNNING"].includes(status),
    poll: [
      "PLANNING",
      "CONFIRMING",
      "AWAITING_CONFIRMATION",
      "RUNNING",
      "QUEUED"
    ].includes(status),
    step: status === "QUEUED" ? "等待执行" : job ? job.step : run.step,
    error: job ? job.errorMessage : run.errorMessage
  };
}

export function manualPlanningBlocked(run?: FbaRun | null) {
  return !!run?.automationJob?.locked && !run.automationJob.canTakeover;
}
