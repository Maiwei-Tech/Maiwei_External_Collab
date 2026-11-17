import type { AutomationJob, JobDetail } from "@/api/fba-automation";

export function handoffLocation(task: AutomationJob) {
  const runId = task.relatedManualRun?.runId ?? task.manualRun?.runId ?? task.runId;
  return {
    path: "/fba-inbound/index",
    query: { handoffSerial: task.serialNumber, ...(runId ? { runId } : {}) }
  };
}

export function recoveryActionState(job: JobDetail) {
  if (
    job.relatedManualRun ||
    !["NEEDS_RECONCILIATION", "FAILED", "PARTIAL_SUCCESS"].includes(job.status)
  )
    return null;
  const actions = job.allowedActions;
  const recovery = job.inputs.createRecovery;
  if (actions.includes("confirmAbsent"))
    return {
      title: "未查到原入仓计划",
      description:
        "确认卖家后台也没有这票计划或货件后，选择转人工创建，或按原文件自动恢复。",
      retryLabel: "重试失败步骤"
    };
  if (actions.includes("retry") && job.shipmentCodes.length)
    return {
      title: "货件已创建",
      description: `货件 ${job.shipmentCodes.join("、")} 已创建。处理失败原因后，在原任务继续剩余步骤。`,
      retryLabel: "继续剩余步骤"
    };
  if (actions.includes("retry"))
    return recovery?.state === "MATCHED"
      ? {
          title: "已找到原入仓计划",
          description:
            "点击继续，沿用已找到的计划完成后续步骤，不会再创建一份计划。",
          retryLabel: "沿用原计划继续"
        }
      : {
          title: "可以从原步骤继续",
          description: "处理上方失败原因后，点击重试；已经完成的步骤会保留。",
          retryLabel: "重试失败步骤"
        };
  if (actions.includes("reconcile"))
    return recovery?.state === "BLOCKED"
      ? {
          title: "发现可能关联的计划",
          description:
            "下方列出需要核对的计划号。先在卖家后台确认它们是否属于这票，再重新核实；已有计划不能直接重建。",
          retryLabel: "重试失败步骤"
        }
      : job.steps.some(
            s =>
              s.step_key.startsWith("create_inbound_plan:") &&
              !s.operation_id &&
              ["PREPARED", "SUBMITTED", "UNKNOWN"].includes(s.state)
          )
        ? {
            title: "先查找这票的创建结果",
            description:
              "点击核实处理结果。找到原计划后可以继续执行；完整查询仍未找到时，会提供确认未创建后的转人工或自动恢复入口。",
            retryLabel: "重试失败步骤"
          }
        : {
            title: "核实上次操作是否完成",
            description:
              "点击核实处理结果，读取原 Amazon 操作或审批评论的实际结果；核实明确后可以从保存步骤继续。",
            retryLabel: "重试失败步骤"
          };
  if (actions.includes("forceManual"))
    return {
      title: "可转人工处理",
      description: "点击后停止原自动任务，直接进入 FBA 补货入库。",
      retryLabel: "重试失败步骤"
    };
  return null;
}

export function groupedReconciliationEvents(events: JobDetail["events"]) {
  const groups: {
    event: JobDetail["events"][number];
    repeats: JobDetail["events"];
  }[] = [];
  const isCheck = (e: JobDetail["events"][number]) =>
    e.kind === "audit" &&
    e.notify_state === "NONE" &&
    ["reconcile", "reconcile_create"].includes(e.detail?.action);
  for (const event of events) {
    const previous = groups.at(-1);
    if (
      previous &&
      isCheck(event) &&
      isCheck(previous.event) &&
      event.message === previous.event.message
    )
      previous.repeats.push(event);
    else groups.push({ event, repeats: [event] });
  }
  return groups;
}

export function manualInvoiceState(job: AutomationJob) {
  if (
    job.status !== "MANUAL_TAKEN_OVER" ||
    !job.manualInvoice?.fbaCode ||
    job.shipmentCodes.length ||
    job.manualRun?.confirmationNeedsReview ||
    job.manualRun?.status !== "FAILED"
  )
    return null;
  return {
    step: "已补开发票，货件号由人工填写",
    shipment: job.manualInvoice.fbaCode + "（来自手工发票）",
    warehouse: "手工发票未记录仓库代码",
    invoice: "手工发票已生成（记录 #" + job.manualInvoice.invoiceId + "）",
    description:
      "货件号来自门户手工发票，未核验 Amazon 建单结果；仓库代码尚未同步。下方保留原自动执行记录。"
  };
}

export function detailState(j: JobDetail) {
  const manualInvoice = manualInvoiceState(j);
  const manual = j.status === "MANUAL_TAKEN_OVER";
  const unknown = j.status === "NEEDS_RECONCILIATION";
  const stopped = [
    "FAILED",
    "PARTIAL_SUCCESS",
    "MANUAL_TAKEN_OVER",
    "NEEDS_RECONCILIATION"
  ].includes(j.status);
  const noWrites =
    !unknown &&
    !j.inputs.amazonStarted &&
    !j.steps.length &&
    !j.inputs.inboundPlanId &&
    !j.shipmentCodes.length &&
    !j.inputs.placementConfirmed &&
    !j.inputs.confirmed;
  const beforeCreation = noWrites && !j.inputs.preflightPassed;
  // 创建请求未决，且写日志没有进入后续步骤时，箱标、发票和审批评论尚未开始。
  const waitingOnCreate =
    unknown &&
    j.steps.some(
      s =>
        s.step_key?.startsWith("create_inbound_plan:") &&
        ["PREPARED", "SUBMITTED", "UNKNOWN"].includes(s.state)
    ) &&
    j.steps.every(s =>
      /^(set_prep_details|create_inbound_plan):/.test(s.step_key)
    ) &&
    !j.inputs.proposal &&
    !j.inputs.placementConfirmed &&
    !j.inputs.confirmed &&
    !j.shipmentCodes.length &&
    !j.invoiceId &&
    !j.artifacts.label &&
    !j.artifacts.invoice &&
    !j.comments.label &&
    !j.comments.invoice;
  // 自动流程要等箱标发布回执落库后才会排发票。
  const waitingOnLabelComment =
    unknown &&
    (j.step === "发布箱标到审批" ||
      j.originalError?.step === "发布箱标到审批") &&
    j.artifacts.label &&
    !j.comments.label &&
    !j.invoiceId &&
    !j.artifacts.invoice &&
    !j.comments.invoice;
  const missingInput =
    stopped || j.status === "COMPLETED" ? "该次执行未记录" : "等待预检查读取";
  const missingFile = manual
    ? "请到 FBA 补货入库查看"
    : beforeCreation || waitingOnCreate || waitingOnLabelComment
      ? "尚未执行生成"
      : unknown
        ? "生成结果待核实"
        : "尚未取得文件";
  return {
    manualInvoice,
    plan: manual
      ? j.manualRun?.inboundPlanId || "请到 FBA 补货入库查看"
      : j.inputs.inboundPlanId ||
        (j.shipmentCodes.length
          ? "该次执行未记录计划编号"
          : noWrites
            ? "未创建入仓计划"
            : "未取得计划编号，需核实创建结果"),
    shipment:
      j.shipmentCodes.join("、") ||
      manualInvoice?.shipment ||
      (manual
        ? j.manualRun?.confirmationNeedsReview
          ? "确认结果待核实"
          : "门户尚未返回货件号"
        : noWrites
          ? "未创建货件"
          : unknown || j.inputs.placementConfirmed || j.inputs.confirmed
            ? "未取得货件号，需核实创建结果"
            : "尚未取得货件号"),
    warehouse:
      j.artifacts.warehouses?.join("、") ||
      manualInvoice?.warehouse ||
      (manual
        ? "门户尚未返回仓库代码"
        : noWrites
          ? "尚未执行分仓"
          : "尚未取得目的仓"),
    missingFile,
    missingInput,
    address:
      j.inputs.addressDisplay ||
      (j.error?.code?.startsWith("ADDRESS_")
        ? "地址检查未通过，见上方失败原因"
        : missingInput),
    comment(kind: "label" | "invoice") {
      if (j.comments[kind]) return "已发布 · " + j.comments[kind];
      if (manual) return "请到 FBA 补货入库查看";
      if (
        beforeCreation ||
        waitingOnCreate ||
        (kind === "invoice" && waitingOnLabelComment)
      )
        return "尚未执行发布";
      if (unknown) return "发布结果待核实";
      return j.artifacts[kind]
        ? "未确认发布，请查看执行进度"
        : "尚未执行发布，等待文件生成";
    },
    stopped
  };
}
