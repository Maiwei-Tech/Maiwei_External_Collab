import type { ManualRun } from "@/api/fba-automation";

/** 门户后续结果单独展示，保留原自动提交或执行结果。 */
export function submissionState(
  run?: ManualRun | null,
  reason = "",
  source: "request" | "job" | "handoff" = "request"
) {
  let label = "未接单";
  let tone: "warning" | "success" | "danger" | "brand" | "neutral" = "warning";
  let step = reason;
  if (run) {
    if (run.confirmationNeedsReview) {
      label = "门户待核实";
      step = "确认结果待核实，请到门户核对原计划，不要重新创建";
    } else if (run.status === "COMPLETED" && run.shipmentCodes.length) {
      label = "门户已创建";
      tone = "success";
      step = "门户已创建货件";
    } else if (run.status === "FAILED") {
      label = "门户处理失败";
      tone = "danger";
      step = run.shipmentCodes.length
        ? "货件已创建，请到门户处理后续失败步骤"
        : "请到门户记录查看失败原因和已有结果";
    } else if (run.status === "AWAITING_CONFIRMATION") {
      label = "门户待确认";
      step = "请到门户确认入仓方案";
    } else if (["PLANNING", "CONFIRMING"].includes(run.status)) {
      label = "门户处理中";
      tone = "brand";
      step = run.shipmentCodes.length
        ? "货件已创建，正在门户处理后续步骤"
        : "正在门户处理，可查看关联记录";
    } else {
      label = "已关联门户";
      tone = "neutral";
      step = "请到门户查看处理结果";
    }
  }
  return {
    label,
    tone,
    step,
    description: run
      ? source === "handoff"
        ? "原任务已转人工，可查看同一审批的门户货件。下方保留原自动任务的执行记录。"
        : source === "job"
        ? "同一审批已有后续门户记录，请从门户记录查看实际处理结果。下方保留原自动执行的失败记录。"
        : "本次自动提交曾被拒绝，后续已关联同一审批和店铺的门户记录。下方保留原提交原因。"
      : reason,
    warehouse:
      run?.warehouses.join("、") ||
      (run ? "门户尚未返回仓库代码" : "未进入自动执行"),
    shipment:
      run?.shipmentCodes.join("、") ||
      (run?.confirmationNeedsReview
        ? "确认结果待核实"
        : run
          ? "门户尚未返回货件号"
          : "未进入自动执行")
  };
}

export function portalRunPending(run?: ManualRun | null) {
  return (
    !!run &&
    ["PLANNING", "AWAITING_CONFIRMATION", "CONFIRMING"].includes(run.status)
  );
}
