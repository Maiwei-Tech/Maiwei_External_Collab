import type { DataValue, LifecycleEvent, Shop } from "@/api/store-lifecycle";

export const stages = [
  ["UNVERIFIED", "待核实"],
  ["REQUESTED", "申请中"],
  ["PENDING_HANDOVER", "待交接"],
  ["NURTURING", "养店中"],
  ["OPERATING", "经营中"],
  ["RESTRICTED", "限制中"],
  ["STOPPING", "停用处理中"],
  ["STOPPED", "已停用"]
].map(([value, label]) => ({ value, label }));
const labels: Record<string, string> = {
  PROFILE_CREATED: "建立店铺档案",
  HANDOVER: "完成店铺交接",
  OWNER_CHANGE: "变更负责人",
  OPEN_CONFIRMED: "确认店铺开通",
  START_NURTURE: "开始养店",
  IMPORT_OLD: "核验已有店铺",
  STOP_REQUEST: "登记停用",
  STOP_CONFIRM: "确认停用",
  STOP_ITEM: "更新停用处置",
  BIND_IDENTITY: "关联店铺资料",
  ACCOUNT_STATUS: "核验账号状态",
  RENAME: "店铺更名",
  MONITOR_REMOVED: "已移出监控",
  MONITOR_RESTORED: "已恢复监控",
  ...Object.fromEntries(stages.map(x => [x.value, x.label])),
  UNKNOWN: "待核",
  NORMAL: "正常",
  ACTIVE: "正常",
  RISK: "有风险",
  SUSPENDED: "已停用",
  UNLINKED: "未关联",
  AUTH_ERROR: "授权异常",
  STOPPED: "已停用",
  OVERDUE: "欠费",
  UNBOUND: "未关联",
  ARCHIVED: "源档案已归档",
  AT_RISK: "有风险",
  OK: "已获取",
  MISSING: "缺少数据",
  STALE: "来源过期",
  ERROR: "读取失败",
  NOT_REFRESHED: "尚未同步来源，请先同步明细",
  SNAPSHOT_STALE: "显示最近已知结果，来源已过期",
  INCOMPLETE_SOURCE_VALUES: "部分源字段缺失，保留逐条记录供核对",
  PARENT_GRAIN_UNVERIFIED: "存在父体或粒度待核的记录，暂不合计",
  CURRENCY_UNVERIFIED: "币种未核验，暂不显示余额合计",
  SOURCE_COVERAGE_UNVERIFIED: "来源覆盖范围未知，当前记录可能不完整",
  IDENTITY_UNBOUND: "请先核对店铺与数据源的关联",
  BUSINESS_ID_MISMATCH: "店铺关联信息不一致，请重新核对",
  SOURCE_ROW_LIMIT: "来源记录较多，请缩短同步日期范围",
  HISTORY_SEGMENT_LIMIT: "同步区间过长，请分段同步",
  SOURCE_TIMEZONE_UNEXPECTED: "来源时间口径发生变化，需核对后同步",
  SOURCE_TIME_INVALID: "来源时间无效，本次记录未采用",
  SOURCE_DATE_MISMATCH: "来源日期与查询区间不一致，本次记录未采用",
  INVENTORY_HISTORY_SID_TYPE_INVALID: "库存来源的店铺编号格式需核对",
  INVENTORY_IDENTITY_MISSING: "库存来源缺少商品或库存池标识",
  INVENTORY_POOL_CONFLICT: "同一库存池存在冲突记录，需核对来源",
  LISTING_HISTORY_IDENTITY_MISMATCH: "链接操作记录与店铺关联不一致",
  OFFER_IDENTITY_MISSING: "链接操作记录缺少商品标识",
  LISTING_OPERATION_CONFLICT: "同一链接操作存在冲突记录",
  AD_REPORT_UNAVAILABLE: "广告来源暂不可用，请稍后重试",
  AD_REPORT_TIME_LIMIT: "广告来源读取超时，保留上次结果",
  AD_REPORT_ROW_LIMIT: "广告记录超出单次读取上限，需核对来源",
  AD_REPORT_PAGE_LIMIT: "广告记录超出单次分页上限，需核对来源",
  AD_REPORT_CHANGED_DURING_READ: "广告报表读取期间发生变化，请重试",
  AD_REPORT_PROFILE_MISMATCH: "广告账户与店铺关联不一致",
  AD_REPORT_DATE_MISMATCH: "广告报表日期与查询日期不一致",
  AD_REPORT_CURRENCY_INVALID: "广告币种待核，暂不计算金额指标",
  AD_REPORT_METRIC_INVALID: "广告报表包含无效指标，本次记录未采用",
  AD_REPORT_INCOMPLETE: "广告分页记录不完整，保留上次结果",
  AD_REPORT_TOTAL_MISMATCH: "广告记录数与来源合计不一致",
  AD_REPORT_DUPLICATE_CAMPAIGN: "广告报表含重复活动，需核对来源",
  AD_REPORT_SHAPE_INVALID: "广告来源格式发生变化，需核对接口",
  AD_REPORT_REPEATED_CURSOR: "广告分页返回重复记录，保留上次结果",
  NO_DATA: "暂无来源记录",
  NOT_CONFIGURED: "尚未配置来源",
  NOT_APPLICABLE: "不适用",
  VERIFIED: "已核验",
  OBSERVED: "已读取，覆盖范围未知",
  PARTIAL: "部分数据",
  UNVERIFIED: "待核实",
  COMPLETE: "完整",
  PROVISIONAL: "暂定，可能回补",
  FINAL: "来源确认最终",
  INCOMPLETE: "对比未完整",
  INCOMPARABLE: "口径不可比",
  DRAFT: "草稿",
  READY: "待提交",
  SUBMITTING: "提交中",
  SUBMITTED: "已发起",
  NOT_SUBMITTED: "尚未发起",
  IN_PROGRESS: "处理中",
  CREATE_REJECTED: "创建被拒绝",
  PENDING: "待确认",
  APPROVED: "审批通过",
  REJECTED: "已拒绝",
  CANCELED: "已撤回",
  DELETED: "已删除",
  TODO: "今日待做",
  DONE: "已完成",
  NEEDS_REVIEW: "待核",
  MISSED: "确认未完成",
  EXEMPT: "已豁免",
  ELIGIBLE: "适用",
  INELIGIBLE: "不适用",
  UNCLAIMED: "未领取",
  AVAILABLE: "可使用",
  EXHAUSTED: "已用完",
  EXPIRED: "已到期",
  APPLICABLE: "适用",
  PENDING_REVIEW: "待核",
  PENDING_CONFIRMATION: "待确认",
  COMPLETED: "已完成",
  CONFIRMED_MISSING: "确认未完成",
  TODAY_PENDING: "今日待做",
  LISTING_CREATED: "新建链接",
  LISTING_OBSERVED: "首次观察链接",
  SHIPMENT_DISPATCHED: "实际发出",
  LOGISTICS_SIGNED: "物流签收",
  AMAZON_RECEIVED: "Amazon接收",
  INVENTORY_AVAILABLE: "可售",
  AD_CHANGED: "广告调整",
  NURTURE_EVIDENCE: "养店候选证据",
  FIRST_SHIPMENT: "首次实际发货里程碑",
  CORRECT_FIRST_SHIPMENT: "首发更正里程碑",
  DEACTIVATE: "登记停用",
  RESTORE: "恢复经营",
  FORBIDDEN: "当前账号没有查看这项数据的权限。",
  MISSING_DAYS: "存在缺失日",
  FUTURE_DATES: "观察窗口尚未结束",
  COVERAGE_UNVERIFIED: "来源覆盖范围未知",
  TIMEZONE_UNVERIFIED: "统计日期规则未提供",
  ATTRIBUTION_UNVERIFIED: "广告归因周期未提供",
  CURRENCY_MISMATCH: "币种不一致",
  BASELINE_ZERO: "基期为0，增幅不适用"
};
export const label = (value?: string | null) =>
  value ? labels[value] || value : "未登记";
export const recordedAccountStatus = (value?: string | null) =>
  value && value !== "UNVERIFIED" ? label(value) : null;
const todoLabels: Record<string, string> = {
  DATA_REVIEW: "经营数据有缺口",
  IDENTITY_UNVERIFIED: "核对店铺关联信息",
  ACCOUNT_RISK: "核查亚马逊账号风险",
  NURTURE: "查看今日养店任务",
  STOP_ITEM: "跟进停用处置",
  BENEFIT_EXPIRING: "新卖家优惠即将到期"
};
export function todoLabel(todo: NonNullable<Shop["todos"]>[number]) {
  if (todo.type === "BENEFIT_EXPIRING" && todo.name)
    return `优惠即将到期：${todo.name}`;
  return (
    todo.title || todo.name || todoLabels[todo.type || ""] || "查看待办详情"
  );
}
export const tone = (
  value?: string | null
): "success" | "warning" | "danger" | "neutral" => {
  if (["ERROR", "AUTH_ERROR", "RISK", "MISSED", "REJECTED"].includes(value))
    return "danger";
  if (
    [
      "UNKNOWN",
      "UNVERIFIED",
      "PENDING",
      "AT_RISK",
      "NEEDS_REVIEW",
      "STALE",
      "INCOMPLETE",
      "PARTIAL",
      "SUBMITTING"
    ].includes(value)
  )
    return "warning";
  if (["DONE", "VERIFIED", "COMPLETE", "SUBMITTED", "APPROVED", "OPERATING", "NORMAL", "ACTIVE", "OK", "正常"].includes(value))
    return "success";
  return "neutral";
};
export function schemaUpdatePending(error: unknown): boolean {
  const response = (
    error as {
      response?: { status?: number; data?: { detail?: unknown } };
    } | null
  )?.response;
  const detail = response?.data?.detail;
  return (
    response?.status === 503 &&
    typeof detail === "string" &&
    (detail.startsWith("店铺管理数据表尚未就绪") ||
      detail.startsWith("店铺停用审批明细尚未就绪"))
  );
}
export function errorText(error: unknown): string {
  if (schemaUpdatePending(error))
    return "请联系门户管理员完成店铺模块的数据库更新，然后重试。";
  const e = error as {
    response?: { status?: number; data?: { detail?: unknown } };
    message?: string;
  };
  const detail = e.response?.data?.detail;
  if (typeof detail === "string") return detail;
  if (detail && typeof detail === "object" && "message" in detail)
    return String(detail.message);
  if (e.response?.status === 409)
    return "记录已更新。已保留当前输入，请先查看最新记录后重新核对。";
  if (e.response?.status === 404) return "记录不存在或当前没有访问权限。";
  if (e.response?.status === 403) return "当前账号没有此操作权限。";
  if (e.response?.status === 422)
    return "字段校验未通过，请检查日期、必填字段及金额格式。";
  return "暂时无法读取或保存，请稍后重新获取。";
}
export const numberText = (value: unknown, digits = 0) =>
  value === null || value === undefined || value === ""
    ? "—"
    : Number.isFinite(Number(value))
      ? Number(value).toLocaleString("zh-CN", { maximumFractionDigits: digits })
      : "—";
export function quantityText(value: unknown, unit = "", digits = 0) {
  const formatted = numberText(value, digits);
  if (formatted === "—") return "暂无数据";
  return unit ? `${formatted} ${unit}` : formatted;
}
export const ratioText = (value: unknown) =>
  value === null || value === undefined
    ? "—"
    : `${numberText(Number(value) * 100, 1)}%`;
export function dateText(value?: string | null) {
  if (!value) return "时间未提供";
  if (/[T ]\d{2}:\d{2}/.test(value) && /(?:Z|[+-]\d{2}:\d{2})$/i.test(value)) {
    const date = new Date(value);
    if (!Number.isNaN(date.getTime()))
      return `${new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false }).format(date)}（北京时间）`;
  }
  const localTimestamp =
    /^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})(?::\d{2}(?:\.\d+)?)?$/.exec(value);
  if (localTimestamp)
    return `${localTimestamp[1]} ${localTimestamp[2]}（时区未提供）`;
  return value;
}
const sourceObservations = [
  {
    source: "inventory",
    type: "INVENTORY_AVAILABLE",
    title: "首次观察到可售",
    label: "库存同步",
    reason: "FIRST_OBSERVATION_NOT_ACTUAL_AVAILABILITY",
    description: "库存同步时首次看到该商品有可售库存"
  },
  {
    source: "listing",
    type: "LISTING_OBSERVED",
    title: "商品目录观察",
    label: "商品目录",
    reason: "CATALOG_DATE_NOT_CREATION_PROOF",
    description: "同步时在商品目录看到该链接"
  },
  {
    source: "amazon_receiving",
    type: "AMAZON_RECEIVED",
    title: "亚马逊接收状态快照",
    label: "亚马逊货件",
    reason: "CURRENT_STATUS_HAS_NO_RECEIPT_TIMESTAMP",
    description: "同步时读取到的亚马逊货件接收状态"
  }
];
const observationReasons = Object.fromEntries(
  sourceObservations.map(item => [item.reason, item.description])
);
function sourceObservation(event: LifecycleEvent) {
  return sourceObservations.find(
    item =>
      item.source === event.source &&
      item.type === event.type &&
      (event.payload?.observation_only === true ||
        event.payload?.reason === item.reason)
  );
}
export const isSourceObservation = (event: LifecycleEvent) =>
  !!sourceObservation(event);
export const sourceObservationTitle = (event: LifecycleEvent) =>
  sourceObservation(event)?.title || label(event.type);
export const sourceObservationLabel = (event: LifecycleEvent) =>
  sourceObservation(event)?.label || event.source || "未提供";
export function sourceObservationTime(event: LifecycleEvent) {
  const sourceTime = event.payload?.first_observed_available_at;
  return dateText(
    event.observed_at || (typeof sourceTime === "string" ? sourceTime : null)
  );
}
const factNames: Record<string, string> = {
  seller_sku: "Seller SKU",
  asin: "ASIN",
  shipment_id: "货件 / 交运编号",
  dispatch_batch_id: "发出批次",
  quantity: "数量",
  unit: "单位",
  object_id: "广告对象",
  ad_type: "广告类型",
  change: "调整内容",
  before: "调整前",
  after: "调整后",
  reason: "登记依据",
  name: "店铺名称",
  status: "核验状态",
  stage: "内部阶段",
  owner_user_id: "负责人编号",
  new_shop_confirmed: "确认新店",
  portal_store_id: "门户店铺编号",
  sid: "SID",
  seller_id: "卖家账号",
  marketplace_id: "站点编号",
  currency: "币种",
  timezone: "站点时区",
  item_id: "处置项编号",
  due_date: "截止日",
  event_id: "原事件编号",
  resume_nurture: "继续原养店周期",
  gap_reason: "停用期间说明"
};
export function payloadFacts(
  payload?: Record<string, unknown>
): { name: string; value: string }[] {
  return Object.entries(payload || {}).flatMap(([key, value]) =>
    key === "replacement" && value && typeof value === "object"
      ? payloadFacts(value as Record<string, unknown>).map(x => ({
          name: `更正后 · ${x.name}`,
          value: x.value
        }))
      : factNames[key] && value !== null && value !== undefined && value !== ""
        ? [
            {
              name: factNames[key],
              value:
                typeof value === "boolean"
                  ? value
                    ? "是"
                    : "否"
                  : key === "reason" && typeof value === "string"
                    ? (observationReasons[value] ?? value)
                    : ["status", "stage"].includes(key)
                      ? label(String(value))
                      : String(value)
            }
          ]
        : []
  );
}
export const sourceText = (value?: DataValue) =>
  value
    ? `${label(value.quality)} · ${{ listing: "商品目录", fba: "FBA库存", "amz_shop_list.Store_status": "ERP店铺授权" }[value.source || ""] || "经营数据来源"} · 截至 ${dateText(value.source_as_of)}${value.reason ? " · " + value.reason : ""}`
    : "尚无来源数据";
export const dateShift = (date: string, days: number) =>
  new Date(Date.parse(`${date}T12:00:00Z`) + days * 86400000)
    .toISOString()
    .slice(0, 10);
export function isMobileFeishuClient() {
  const agent = globalThis.navigator;
  return (
    !!agent &&
    (/Android|iPhone|iPad|iPod/i.test(agent.userAgent) ||
      (agent.platform === "MacIntel" && agent.maxTouchPoints > 1))
  );
}
export const approvalStatusLabel = (status?: string) =>
  status === "PENDING" ? "审批中" : label(status);
export function approvalTime(value?: string | null) {
  if (!value) return "时间未提供";
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? "时间未提供"
    : date.toLocaleString("zh-CN", {
        timeZone: "Asia/Shanghai",
        hour12: false
      });
}
export function approvalDetailUrl(instanceCode?: string | null) {
  if (
    !instanceCode ||
    !/^[A-Za-z0-9_-]{1,100}$/.test(instanceCode) ||
    /^\d+$/.test(instanceCode)
  )
    return undefined;
  return feishuApprovalUrl(
    isMobileFeishuClient() ? "pages/detail/index" : "pc/pages/in-process/index",
    "instanceId",
    instanceCode
  );
}
export function approvalFormUrl(definitionId?: string) {
  if (!definitionId || !/^[1-9]\d{0,24}$/.test(definitionId)) return undefined;
  return feishuApprovalUrl(
    isMobileFeishuClient()
      ? "pages/approval-form/index"
      : "pc/pages/create-form/index",
    "id",
    definitionId
  );
}
function feishuApprovalUrl(path: string, key: string, code: string) {
  const url = new URL("https://applink.feishu.cn/client/mini_program/open");
  if (path.startsWith("pc/")) url.searchParams.set("mode", "appCenter");
  url.searchParams.set("appId", "external_demo_identity");
  url.searchParams.set("path", `${path}?${key}=${code}`);
  return url.href;
}
