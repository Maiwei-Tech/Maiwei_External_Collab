import type { TrackDecisionBody, TrackTask } from "@/api/restock-tracking";

export const channels = [
  { key: "air", label: "空派" },
  { key: "kahang", label: "卡航" },
  { key: "sea", label: "海派" }
] as const;

const executing = [
  "采购进度待同步",
  "待采购下单",
  "采购在途",
  "发货审批中",
  "发货待核实",
  "物流在途"
];

export function decisionBlockedReason(task: TrackTask) {
  if (task.decisionBlockedReason) return task.decisionBlockedReason;
  if (task.closedAt) return "已关闭记录仅可查看";
  if (
    task.status === "系统问题" ||
    task.category === "系统问题" ||
    task.responsibility === "系统"
  )
    return "系统问题需先核对数据，当前仅可查看";
  if (executing.includes(task.status)) return "已在执行的记录仅可查看";
  if (!task.canDecide) return "当前记录仅可查看";
  if (!Number.isSafeInteger(task.version) || task.version < 1)
    return "版本未加载，请重新加载后核对";
  return "";
}

export function canDecide(task: TrackTask) {
  return !decisionBlockedReason(task);
}

export function defaultDecision(task: TrackTask): "确认" | "改量" {
  // Reopening an existing manual decision must preserve its deliberate adjustment.
  if (task.decision === "改量") return "改量";
  const latest = task.latest;
  const groups = ["buy", "local"] as const;
  const valid = groups.every(group => {
    const values = channels.map(c => latest?.[group]?.[c.key]);
    return (
      values.every(v => Number.isSafeInteger(v) && v >= 0 && v <= 1000000) &&
      values.reduce((sum, v) => sum + v, 0) === latest?.[`${group}_total`]
    );
  });
  return valid && latest.buy_total + latest.local_total > 0 ? "确认" : "改量";
}

export function todayInShanghai() {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Shanghai" }).format(
    new Date()
  );
}

/** 返回字段错误；整数和总量在提交前校验，不把空值或小数转成有效数量。 */
export function validateDecision(
  body: TrackDecisionBody,
  today = todayInShanghai(),
  localOnly = false
) {
  const errors: {
    action?: string;
    reason?: string;
    reviewDate?: string;
    quantities?: string;
    supplyChecked?: string;
  } = {};
  if (body.action !== "确认" && !body.reason.trim())
    errors.reason = "请填写处理原因";
  else if (body.reason.trim().length > 1000)
    errors.reason = "处理原因最多 1000 字";
  if (body.action === "暂缓" || body.action === "不补") {
    const date = body.reviewDate || "";
    const parsed = new Date(`${date}T00:00:00Z`);
    if (
      !/^\d{4}-\d{2}-\d{2}$/.test(date) ||
      !Number.isFinite(parsed.getTime()) ||
      parsed.toISOString().slice(0, 10) !== date ||
      date <= today
    )
      errors.reviewDate = "请选择今天之后重新核对的日期（按北京时间）";
  }
  if (body.action === "确认" && body.supplyChecked !== true)
    errors.supplyChecked = "请核对已有采购和发货后勾选确认";
  if (body.action === "改量") {
    const values = [
      ...(localOnly ? [] : [body.buy?.air, body.buy?.kahang, body.buy?.sea]),
      body.local?.air,
      body.local?.kahang,
      body.local?.sea
    ];
    if (values.some(v => !Number.isSafeInteger(v) || v < 0))
      errors.quantities = localOnly
        ? "本地发货的3个数量都须填写大于等于0的整数"
        : "采购和本地发货的6个数量都须填写大于等于0的整数";
    else if (values.some(v => v > 1000000))
      errors.quantities = "每个渠道数量最多 1,000,000 件";
    else if (!localOnly && values.reduce((sum, v) => sum + v, 0) <= 0)
      errors.quantities = "采购与本地仓发的总量必须大于 0";
    if (body.supplyChecked !== true)
      errors.supplyChecked = "请先核对库存、在途和已有计划，再勾选确认";
  }
  return errors;
}
