import type {
  OfferChangeEvent,
  OpsActionLog,
  OpsItemState,
  OpsProductRow,
  OpsQueueState,
  OpsTerminalPayload
} from "@/api/ops-terminal";
import { parseDispatchAllocation, pendingPurchaseDispatchSummary, purchaseReceiptLabel } from "./execution-advice";
import { supplyRisks } from "./supply-risk";

export const REVIEW_DAYS = 14;
export const NEW_PRODUCT_ACTION_DAYS = 30;

const ACTION_LABELS: Record<string, string> = {
  观察: "建议观察",
  已备货: "建议备货",
  暂不备货: "建议暂不备货",
  调整广告: "建议调整广告",
  优化Listing: "建议优化 Listing",
  降价: "建议降价",
  涨价: "建议涨价",
  清库存: "建议清库存 / 停止补货",
  下架: "建议下架",
  淘汰评估: "建议淘汰评估",
  补上架日期: "建议补上架日期"
};

function normalizedIdentityText(value?: string | number | null) {
  return String(value ?? "")
    .trim()
    .toLowerCase();
}

function normalizedAsin(value?: string | null) {
  return String(value || "")
    .trim()
    .toUpperCase();
}

export function actionLabel(value?: string | null) {
  const action = String(value || "").trim();
  return ACTION_LABELS[action] || action || "运营判断";
}

function historicalOptionalText(value?: string | null) {
  const text = String(value || "").trim();
  return !text || /^(?:none|null|undefined|-)$/i.test(text) ? "" : text;
}

export function productIdentity(row: OpsProductRow) {
  return JSON.stringify([
    normalizedIdentityText(row.sid),
    normalizedIdentityText(row.shop),
    normalizedAsin(row.asin),
    normalizedIdentityText(row.sku),
    normalizedIdentityText(row.localSku),
    row.id,
    row.gradeSnapshotId || 0,
    row.source || ""
  ]);
}

/**
 * 跨快照合并不能依赖 SID：历史备货建议行可能没有 SID。只有店铺、ASIN、
 * Seller SKU、本地 SKU 四项都完整，并且两侧都只有一个候选时才允许合并。
 * 不完整或有歧义的行宁可分别展示，也不能把两个经营对象拼在一起。
 */
function conservativeMergeKey(row: OpsProductRow) {
  const parts = [
    normalizedIdentityText(row.shop),
    normalizedAsin(row.asin),
    normalizedIdentityText(row.sku),
    normalizedIdentityText(row.localSku)
  ];
  return parts.every(Boolean) ? JSON.stringify(parts) : null;
}

function groupByMergeKey(rows: OpsProductRow[]) {
  const groups = new Map<string, OpsProductRow[]>();
  for (const row of rows) {
    const key = conservativeMergeKey(row);
    if (!key) continue;
    const group = groups.get(key);
    if (group) group.push(row);
    else groups.set(key, [row]);
  }
  return groups;
}

function mergeSnapshotPair(
  gradeRow: OpsProductRow,
  restockRow: OpsProductRow
): OpsProductRow {
  return {
    ...gradeRow,
    ...restockRow,
    // SID 以精确备货行为先；旧建议行为空时保留等级快照 SID。
    sid: restockRow.sid || gradeRow.sid,
    // 写入目标必须始终来自真实 restock suggestion 行。
    id: restockRow.id,
    canSave: restockRow.canSave ?? restockRow.id > 0,
    // 等级事实必须始终来自等级快照，不接受旧建议行覆盖。
    grade: gradeRow.grade,
    gradeSnapshotId: gradeRow.gradeSnapshotId,
    source: gradeRow.source || restockRow.source
  };
}

export function mergeProductRows(payload: OpsTerminalPayload | null) {
  if (!payload) return [];
  const gradeRows = payload.gradeRows || [];
  const restockRows = payload.rows || [];
  const gradeGroups = groupByMergeKey(gradeRows);
  const restockGroups = groupByMergeKey(restockRows);
  const consumedRestockRows = new Set<OpsProductRow>();
  const result: OpsProductRow[] = [];

  for (const gradeRow of gradeRows) {
    const key = conservativeMergeKey(gradeRow);
    const gradeCandidates = key ? gradeGroups.get(key) || [] : [];
    const restockCandidates = key ? restockGroups.get(key) || [] : [];
    const restockRow = restockCandidates[0];
    const sidCompatible =
      !gradeRow.sid ||
      !restockRow?.sid ||
      normalizedIdentityText(gradeRow.sid) ===
        normalizedIdentityText(restockRow.sid);
    if (
      gradeCandidates.length === 1 &&
      restockCandidates.length === 1 &&
      sidCompatible
    ) {
      result.push(mergeSnapshotPair(gradeRow, restockRow));
      consumedRestockRows.add(restockRow);
    } else {
      result.push(gradeRow);
    }
  }

  for (const restockRow of restockRows) {
    if (!consumedRestockRows.has(restockRow)) result.push(restockRow);
  }
  return result;
}

export function isExactProduct(
  row: OpsProductRow,
  identity: {
    sid: string;
    asin: string;
    sellerSku: string;
    localSku?: string;
    shop?: string;
  }
) {
  if (
    normalizedIdentityText(row.sid) !== normalizedIdentityText(identity.sid) ||
    normalizedAsin(row.asin) !== normalizedAsin(identity.asin) ||
    normalizedIdentityText(row.sku) !==
      normalizedIdentityText(identity.sellerSku)
  ) {
    return false;
  }
  if (
    identity.localSku &&
    normalizedIdentityText(row.localSku) !==
      normalizedIdentityText(identity.localSku)
  )
    return false;
  if (
    identity.shop &&
    normalizedIdentityText(row.shop) !== normalizedIdentityText(identity.shop)
  )
    return false;
  return true;
}

function sameProduct(row: OpsProductRow, log: OpsActionLog) {
  const sameScope =
    normalizedIdentityText(log.shop) === normalizedIdentityText(row.shop) &&
    (!log.operator ||
      normalizedIdentityText(log.operator) ===
        normalizedIdentityText(row.operator));
  const sameAsin =
    Boolean(row.asin) && normalizedAsin(log.asin) === normalizedAsin(row.asin);
  const sameSellerSku =
    Boolean(row.sku) &&
    normalizedIdentityText(log.sellerSku) === normalizedIdentityText(row.sku);
  const sameLocalSku =
    Boolean(row.localSku) &&
    normalizedIdentityText(log.localSku) ===
      normalizedIdentityText(row.localSku);
  return sameScope && sameAsin && sameSellerSku && sameLocalSku;
}

interface LatestActionIndex {
  exact: Map<string, OpsActionLog>;
  withoutOperator: Map<string, OpsActionLog>;
}

const latestActionIndexCache = new WeakMap<OpsActionLog[], LatestActionIndex>();

function actionIdentityKey(
  shop: string,
  operator: string,
  asin: string,
  sellerSku: string,
  localSku: string
) {
  return JSON.stringify([
    normalizedIdentityText(shop),
    normalizedIdentityText(operator),
    normalizedAsin(asin),
    normalizedIdentityText(sellerSku),
    normalizedIdentityText(localSku)
  ]);
}

function actionProductKey(
  shop: string,
  asin: string,
  sellerSku: string,
  localSku: string
) {
  return JSON.stringify([
    normalizedIdentityText(shop),
    normalizedAsin(asin),
    normalizedIdentityText(sellerSku),
    normalizedIdentityText(localSku)
  ]);
}

function isLaterAction(candidate: OpsActionLog, current?: OpsActionLog | null) {
  return (
    !current ||
    String(candidate.createdAt || "") > String(current.createdAt || "") ||
    (candidate.createdAt === current.createdAt && candidate.id > current.id)
  );
}

function latestActionIndex(logs: OpsActionLog[]) {
  const cached = latestActionIndexCache.get(logs);
  if (cached) return cached;

  const index: LatestActionIndex = {
    exact: new Map(),
    withoutOperator: new Map()
  };
  for (const log of logs) {
    if (!log.shop || !log.asin || !log.sellerSku || !log.localSku) continue;
    const target = log.operator ? index.exact : index.withoutOperator;
    const key = log.operator
      ? actionIdentityKey(
          log.shop,
          log.operator,
          log.asin,
          log.sellerSku,
          log.localSku
        )
      : actionProductKey(log.shop, log.asin, log.sellerSku, log.localSku);
    if (isLaterAction(log, target.get(key))) target.set(key, log);
  }
  // 接口每次刷新都会替换 actionLogs 数组；按数组实例缓存即可安全复用。
  latestActionIndexCache.set(logs, index);
  return index;
}

export function matchingActionLogs(row: OpsProductRow, logs: OpsActionLog[]) {
  return logs.filter(log => sameProduct(row, log));
}

export function latestActionLog(
  row: OpsProductRow,
  logs: OpsActionLog[]
): OpsActionLog | null {
  if (!row.shop || !row.asin || !row.sku || !row.localSku) return null;
  const index = latestActionIndex(logs);
  const exact = index.exact.get(
    actionIdentityKey(row.shop, row.operator, row.asin, row.sku, row.localSku)
  );
  const withoutOperator = index.withoutOperator.get(
    actionProductKey(row.shop, row.asin, row.sku, row.localSku)
  );
  if (!exact) return withoutOperator || null;
  if (!withoutOperator) return exact;
  return isLaterAction(withoutOperator, exact) ? withoutOperator : exact;
}

function startOfDay(value: Date) {
  return new Date(value.getFullYear(), value.getMonth(), value.getDate());
}

function parseLocalDate(value?: string | null) {
  if (!value) return null;
  const dateOnly = value.slice(0, 10);
  const parts = dateOnly.split("-").map(Number);
  if (parts.length !== 3 || parts.some(Number.isNaN)) return null;
  const parsed = new Date(parts[0], parts[1] - 1, parts[2]);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

export function reviewDate(log: OpsActionLog | null) {
  if (!log) return null;
  const explicit = parseLocalDate(log.nextDate);
  if (explicit) return explicit;
  const created = parseLocalDate(log.createdAt);
  if (!created) return null;
  created.setDate(created.getDate() + REVIEW_DAYS);
  return created;
}

export function formatDate(value: Date | null) {
  if (!value) return "—";
  const year = value.getFullYear();
  const month = String(value.getMonth() + 1).padStart(2, "0");
  const day = String(value.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

export function defaultReviewDate() {
  const date = startOfDay(new Date());
  date.setDate(date.getDate() + REVIEW_DAYS);
  return formatDate(date);
}

export function isNewProductWithoutFirstAction(row: OpsProductRow) {
  const listingDays = Number(row.listingDays);
  return (
    Boolean(String(row.shelfTime || "").trim()) &&
    Number.isFinite(listingDays) &&
    listingDays >= 1 &&
    listingDays <= NEW_PRODUCT_ACTION_DAYS
  );
}

export function needsDecision(row: OpsProductRow) {
  const grade = String(row.grade || "")
    .trim()
    .toUpperCase();
  return (
    row.inputSuggestTotal > 0 ||
    /[CD]$/.test(grade) ||
    isNewProductWithoutFirstAction(row)
  );
}

export function gradeChange(row: OpsProductRow, log?: OpsActionLog | null) {
  const before = String(log?.grade || "").trim().toUpperCase();
  const after = String(row.grade || "").trim().toUpperCase();
  const grades = ["S", "A", "B", "C", "D"];
  const oldRank = grades.indexOf(before.replace(/^新/, ""));
  const newRank = grades.indexOf(after.replace(/^新/, ""));
  if (oldRank < 0 || newRank < 0 || before === after) return null;
  return { before, after, worsened: newRank > oldRank };
}

export function productState(
  row: OpsProductRow,
  logs: OpsActionLog[]
): Exclude<OpsQueueState, "all"> | "quiet" {
  if (row.canSave === false) return "blocked";
  const log = latestActionLog(row, logs);
  if (!log) return needsDecision(row) ? "pending" : "quiet";
  const change = gradeChange(row, log);
  if (change) return change.worsened ? "pending" : "review";
  const due = reviewDate(log);
  if (due && due <= startOfDay(new Date())) return "review";
  return "tracking";
}

export function stateLabel(state: ReturnType<typeof productState>) {
  switch (state) {
    case "pending":
      return "待判断";
    case "review":
      return "到期复盘";
    case "tracking":
      return "跟踪中";
    case "blocked":
      return "数据待补齐";
    default:
      return "无需处理";
  }
}

function frozenEvidenceParts(value: string) {
  const match = value.match(
    /^保存时快照：(.*?)。判断来源：(.*?)。依据：(.*?)。?$/
  );
  return match
    ? { facts: match[1], source: match[2], basis: match[3] }
    : { facts: "", source: "", basis: "" };
}

function decisionSnapshotFacts(log: OpsActionLog) {
  const snapshot = log.evidenceSnapshot;
  if (!snapshot?.available) return [] as Array<[string, string | number]>;
  return [
    ["等级", snapshot.grade],
    ["售价", snapshot.price],
    ["30天销量", snapshot.sales30],
    ["FBA可售", snapshot.fba],
    ["预留", snapshot.reserved],
    ["可售天数", snapshot.stockDays],
    ["备货建议数量", snapshot.suggestedTotal],
    ["30天利润", snapshot.monthProfit],
    ["单件利润", snapshot.unitProfit]
  ].filter(([, value]) => value !== null && value !== undefined && value !== "") as Array<
    [string, string | number]
  >;
}

function derivedDecisionSource(log: OpsActionLog, source: string) {
  if (source) return source.replace(/^待判断来源：/, "");
  const snapshot = log.evidenceSnapshot;
  if (Number(snapshot?.suggestedTotal) > 0) return "系统备货建议";
  if (snapshot?.fba === 0) return "库存风险观察";
  if (/到货|发货/.test(String(log.action || ""))) return "采购与发货记录";
  return "历史经营记录";
}

function derivedAiDecision(log: OpsActionLog, source: string, basis: string) {
  const snapshot = log.evidenceSnapshot;
  const normalizedSource = source.replace(/^待判断来源：/, "");
  const suggestedTotal = Number(snapshot?.suggestedTotal || 0);
  const sales30 = Number(snapshot?.sales30 || 0);
  const fba = snapshot?.fba;
  const price = snapshot?.price;
  if (/推广/.test(normalizedSource)) {
    if (/低于主推|单价(?:很)?低/.test(basis) || (price != null && price < 12))
      return "不建议推广：未达到主推客单价门槛";
    return "推广前复核：客单价须达到 12 美元";
  }
  if (suggestedTotal > 0) return `建议备货 ${suggestedTotal} 件`;
  if (fba === 0 && sales30 > 0) return "建议补货，避免继续断货";
  if (sales30 === 0 && fba != null && fba > 0)
    return "暂不备货，观察库存消化";
  if (snapshot?.monthProfit != null && snapshot.monthProfit < 0)
    return "建议止损复盘";
  return "建议继续观察";
}

function derivedBasis(log: OpsActionLog) {
  const snapshot = log.evidenceSnapshot;
  if (!snapshot?.available) return "";
  const basis: string[] = [];
  if (snapshot.fba === 0) basis.push("FBA 已断货");
  if (snapshot.stockDays === 0) basis.push("无可售覆盖");
  else if (snapshot.stockDays != null && snapshot.stockDays < 7)
    basis.push(`仅可售 ${snapshot.stockDays} 天`);
  if (Number(snapshot.suggestedTotal) > 0)
    basis.push(`建议备货 ${snapshot.suggestedTotal} 件`);
  if (snapshot.monthProfit != null && snapshot.monthProfit < 0)
    basis.push(`近30天亏损 ${Math.abs(snapshot.monthProfit)} 元`);
  if (snapshot.sales30 === 0) basis.push("近30天无销量");
  return basis.join("；") || "保存时未命中库存、销量或利润预警";
}

function decisionDataComparison(current: OpsActionLog, previous?: OpsActionLog) {
  if (!previous) return "";
  const currentFacts = new Map(decisionSnapshotFacts(current));
  const previousFacts = new Map(decisionSnapshotFacts(previous));
  const changes: string[] = [];
  for (const label of [
    "等级",
    "售价",
    "30天销量",
    "FBA可售",
    "可售天数",
    "备货建议数量",
    "30天利润"
  ]) {
    const before = previousFacts.get(label);
    const after = currentFacts.get(label);
    if (before !== undefined && after !== undefined && before !== after)
      changes.push(`${label} ${before}→${after}`);
  }
  return changes.length ? `较上次记录：${changes.join("；")}` : "较上次记录：关键数据无变化";
}

/** 将运营已保存的内部判断纳入动作时间线，并保留“判断≠执行”的边界。 */
export function decisionActionEvents(
  row: OpsProductRow,
  logs: OpsActionLog[]
): OfferChangeEvent[] {
  const seen = new Set<number>();
  const matched = matchingActionLogs(row, logs).filter(log => {
    if (!log.id) return true;
    if (seen.has(log.id)) return false;
    seen.add(log.id);
    return true;
  }).sort(
    (a, b) =>
      String(b.createdAt).localeCompare(String(a.createdAt)) || b.id - a.id
  );
  const events = matched.map((log, index) => {
    const adviceText = historicalOptionalText(log.adviceText);
    const frozenEvidence = adviceText.startsWith("保存时快照：")
      ? adviceText
      : "";
    const evidenceParts = frozenEvidenceParts(frozenEvidence);
    const snapshotFacts = decisionSnapshotFacts(log);
    const rawFactText =
      evidenceParts.facts ||
      (snapshotFacts.length
        ? snapshotFacts.map(([label, value]) => `${label}${value}`).join("；")
        : "");
    const factText = rawFactText.replace(/^快照[^；]*；?/, "");
    const basis = evidenceParts.basis || derivedBasis(log);
    const snapshotDate =
      log.evidenceSnapshot?.snapshotDate || log.snapshotDate || "日期未知";
    const note =
      historicalOptionalText(log.note) ||
      (frozenEvidence ? "未填写备注" : adviceText || "未填写备注");
    return {
      id: `restock_stage_action_log:${log.id}`,
      date: log.createdAt || log.snapshotDate || "",
      kind: "judgment" as const,
      title: actionLabel(log.action),
      before: "",
      after: "",
      actor: log.createdBy || log.operator || "",
      note,
      evidence: frozenEvidence,
      aiDecision: derivedAiDecision(log, evidenceParts.source, basis),
      decisionSource: derivedDecisionSource(log, evidenceParts.source),
      decisionReason: basis || "该历史记录未保存进入待判断的原因",
      snapshotData: factText
        ? `快照 ${snapshotDate}：${factText}`
        : "该历史记录未保存当时数据",
      dataBasis: factText
        ? `为什么处理：${basis || "未保存"}；快照 ${snapshotDate}：${factText}`
        : "该历史记录未保存当时数据",
      dataComparison: decisionDataComparison(log, matched[index + 1]),
      reviewDate: formatDate(reviewDate(log)),
      sourceLabel: "运营内部判断",
      scope: "offer" as const,
      statusLabel: "内部判断，未核验外部执行",
      recordedAt: log.createdAt || ""
    };
  });
  if (events.length || !String(row.operatorAdvice || "").trim()) return events;
  return [
    {
      id: `restock_snapshot_advice:${row.id}`,
      date: row.opsUpdatedAt || row.snapshotDate || "",
      kind: "judgment",
      title: "历史运营判断",
      before: "",
      after: "",
      actor: row.operator || "",
      note: String(row.operatorAdvice).trim(),
      aiDecision: "历史运营判断",
      decisionSource: "备货快照运营说明",
      decisionReason: "该历史记录未保存进入待判断的原因",
      snapshotData: "该历史记录未保存当时数据",
      dataBasis: "该历史记录未保存当时数据",
      sourceLabel: "备货快照运营说明",
      scope: "offer",
      statusLabel: "历史快照说明，缺少独立动作日志",
      recordedAt: row.opsUpdatedAt || ""
    }
  ];
}

function listingSearchStatus(row: OpsProductRow) {
  if (row.source !== "listing_search") return null;
  const status = row.listingStatus?.trim();
  return status === "0" ? "停售" : status === "1" ? "在售" : "状态待核";
}

export function queueStateBadge(row: OpsProductRow & { queueState: OpsItemState; latestActionLog?: OpsActionLog | null }) {
  const status = listingSearchStatus(row);
  if (status) return {label:`${status} · 搜索结果`,className:"state-blocked"};
  if (row.source === "jingpu_listing") {
    if (
      row.executionAdviceStatus !== "available" ||
      !row.observationEvidence?.available
    )
      return { label: "精铺快照待核", className: "state-blocked" };
    if (row.recommendationPending)
      return { label: "精铺需求待核", className: "state-review" };
    const purchase =
      (row.executionAdvice?.procurement.formalChannels.total || 0) > 0;
    const dispatch = parseDispatchAllocation(row.executionAdvice).executable;
    return {
      label:
        purchase && dispatch
          ? "采购与发货待核"
          : purchase
            ? "精铺采购待核"
            : dispatch
              ? "精铺发货待核"
              : "精铺供应跟进",
      className: purchase || dispatch ? "state-supply" : "state-review"
    };
  }
  if (row.queueState === 'blocked') return { label: blockedReason(row).title, className: 'state-blocked' };
  if (row.queueState === 'quiet') {
    const available = row.currentShippingStockQuantity;
    if (row.currentShippingStockStatus === 'available' && typeof available === 'number' && Number.isSafeInteger(available) && available > 0)
      return { label: '待安排发货', className: 'state-supply' };
    if (pendingPurchaseDispatchSummary(row.executionAdvice, row))
      return { label: purchaseReceiptLabel, className: 'state-review' };
  }
  if (row.queueState !== 'pending') return { label: stateLabel(row.queueState), className: `state-${row.queueState}` };
  if (gradeChange(row, row.latestActionLog)?.worsened) {
    return { label: '等级变差 · 待判断', className: 'state-review' };
  }
  if (row.weeklyPriority?.kind === 'promotion') {
    return { label: '推广机会 · 待判断', className: 'state-tracking' };
  }
  if (row.inputSuggestTotal > 0 || /备货|补货|发货/.test(row.weeklyPriority?.action || '')) {
    return { label: '补货 / 发货 · 待判断', className: 'state-supply' };
  }
  if (/止损|清库存|清仓/.test(row.weeklyPriority?.action || '')) {
    return { label: '止损评估 · 待判断', className: 'state-review' };
  }
  return { label: '待优化 · 待判断', className: 'state-review' };
}

export function stateTone(state: ReturnType<typeof productState>) {
  switch (state) {
    case "pending":
      return "danger";
    case "review":
      return "warning";
    case "tracking":
      return "success";
    case "blocked":
      return "warning";
    default:
      return "info";
  }
}

export interface WorkReason {
  title: string;
  detail: string;
  tone: "danger" | "warning" | "success" | "muted";
  /** 该行的具体预警(带数字),让「为什么处理」不再是同一句模板 */
  alerts?: RowAlert[];
}

export function visibleReasonAlerts(reason: WorkReason) {
  return (reason.alerts || []).filter(alert => alert.label.trim() !== reason.title.trim());
}

export interface RowAlert {
  key: string;
  label: string;
  tone: "danger" | "warning";
}

function weeklyPriorityLabel(row: OpsProductRow) {
  const priority = row.weeklyPriority;
  if (!priority) return "";
  if (priority.kind === "promotion") return "推广机会";
  if (
    priority.kind === "supply" ||
    /备货|补货|发货/.test(priority.action || "")
  )
    return "补货 / 发货机会";
  if (
    priority.kind === "ads" ||
    /止损|清库存|清仓|无转化广告/.test(priority.action || "")
  )
    return "广告止损机会";
  return "其他重点事项";
}

function reviewPlanText(
  latestLog?: OpsActionLog | null,
  dueDate?: string | null
) {
  const date = dueDate || formatDate(reviewDate(latestLog || null));
  return date === "—"
    ? "当前仅为门户内部跟踪，不代表领星已经执行。"
    : `计划 ${date} 复盘；当前仅为门户内部跟踪。`;
}

function reasonNumber(value: number, digits = 0) {
  return Number(value).toLocaleString("zh-CN", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits
  });
}

function evidenceNumber(value: number | null | undefined, suffix = "") {
  if (value == null || !Number.isFinite(Number(value))) return "未知";
  return `${Number(value).toLocaleString("zh-CN", {
    maximumFractionDigits: 2
  })}${suffix}`;
}

/** 保存当刻的经营事实；后续库存、销量变化时，历史记录仍能解释原判断。 */
export function decisionEvidenceText(row: OpsProductRow, reason: WorkReason) {
  const facts = [
    `快照${row.snapshotDate || "日期未知"}`,
    `等级${row.grade || "未知"}`,
    `售价${row.currency || ""}${evidenceNumber(row.price)}`,
    `30天销量${evidenceNumber(row.s30, "件")}`,
    `FBA可售${evidenceNumber(row.fba, "件")}`,
    `预留${evidenceNumber(row.reserved, "件")}`,
    `可售${evidenceNumber(row.stockDays, "天")}`,
    `系统建议${evidenceNumber(row.inputSuggestTotal, "件")}`,
    `30天利润${evidenceNumber(row.monthProfit, "元")}`,
    `单件利润${evidenceNumber(row.profitCny, "元")}`
  ];
  const source = String(reason.title || "运营人工判断")
    .replace(/^(?:本周)?待判断来源：/, "")
    .replace(/\s*·\s*(已记录|已有内部判断).*$/, "");
  const basis =
    row.weeklyPriority?.basis ||
    reason.alerts?.map(item => item.label).join("、") ||
    row.weeklyPriority?.action ||
    "运营结合当前数据判断";
  return `保存时快照：${facts.join("；")}。判断来源：${source}。依据：${basis}。`;
}

/**
 * 店铺后缀 → 亚马逊前台域名。覆盖生产库 amz_shop_list 实际存在的 13 个站点
 * (UK 87 / DE 29 / AU 24 / FR 18 / ES 12 / IT 12 / BE 8 / NL 7 / PL 7 / SE 7 /
 *  IE 6 / US 5 / CA 2)。认不出来就不给链接,不猜域名 —— 猜错会把运营带到别的站点。
 */
const AMAZON_DOMAINS: Record<string, string> = {
  UK: "www.amazon.co.uk",
  DE: "www.amazon.de",
  FR: "www.amazon.fr",
  ES: "www.amazon.es",
  IT: "www.amazon.it",
  NL: "www.amazon.nl",
  BE: "www.amazon.com.be",
  PL: "www.amazon.pl",
  SE: "www.amazon.se",
  IE: "www.amazon.ie",
  US: "www.amazon.com",
  CA: "www.amazon.ca",
  AU: "www.amazon.com.au"
};

/** 亚马逊前台商品页。站点或 ASIN 缺失时返回空串,调用方据此不渲染链接。 */
export function amazonListingUrl(row: {
  shop?: string;
  asin?: string;
}): string {
  const asin = String(row.asin || "")
    .trim()
    .toUpperCase();
  if (!/^[A-Z0-9]{10}$/.test(asin)) return "";
  const suffix = String(row.shop || "")
    .trim()
    .toUpperCase()
    .split("-")
    .pop();
  const domain = suffix ? AMAZON_DOMAINS[suffix] : "";
  return domain ? `https://${domain}/dp/${asin}` : "";
}

/** 亚马逊前台评价页。当前接口只返回聚合星级与评价数，评论全文由前台页查看。 */
export function amazonReviewUrl(row: { shop?: string; asin?: string }): string {
  const listingUrl = amazonListingUrl(row);
  return listingUrl.replace("/dp/", "/product-reviews/");
}

/**
 * 库存覆盖分档。紧急线取自 mwkj2 备货文档 §四:
 * UK 21 天(采购4 + 空派15 + 质检打包2)、DE/FR/ES/CA 19 天、AU 15 天;
 * 45 天是空派桥接目标,低于它说明桥接段也不够。
 */
export function urgencyLineOf(shop: string): number {
  const s = String(shop || "").toUpperCase();
  if (s.endsWith("-AU")) return 15;
  if (s.endsWith("-UK")) return 21;
  return 19;
}

export type CoverTone = "danger" | "warning" | "muted" | "none";

export function coverTone(row: OpsProductRow): CoverTone {
  const days = row.stockDays;
  if (days == null) return "none";
  const d = Number(days);
  if (!Number.isFinite(d)) return "none";
  if (d <= 0) return "danger";
  if (d < urgencyLineOf(row.shop)) return "danger";
  if (d < 45) return "warning";
  return "muted";
}

/**
 * 一行的全部预警,按严重度排序。这是「预警要明细」的落点 ——
 * 不再只说「需要重新核对经营结果」,而是说清是断货、是覆盖不足还是在亏钱。
 */
export function rowAlerts(row: OpsProductRow): RowAlert[] {
  const out: RowAlert[] = [];
  const coverage = row.executionAdvice
    ? row.executionAdvice.inventory.immediateCoverageDays
    : row.stockDays;
  const days = coverage == null ? null : Number(coverage);
  const line = urgencyLineOf(row.shop);
  const sellable = row.executionAdvice ? row.executionAdvice.inventory.immediateSellable : row.fba;
  const fba = sellable == null ? null : Number(sellable);

  if (fba === 0) {
    out.push({ key: "oos", label: "FBA 已断货", tone: "danger" });
  }
  if (days != null && Number.isFinite(days)) {
    if (days <= 0) {
      out.push({ key: "cover0", label: "无可售覆盖", tone: "danger" });
    } else if (days < line) {
      out.push({
        key: "cover",
        // 说清「差多少」而不是只说「紧急」
        label: `可售 ${reasonNumber(days, 1)} 天 < 紧急线 ${line} 天`,
        tone: "danger"
      });
    } else if (days < 45) {
      out.push({
        key: "bridge",
        label: `可售 ${reasonNumber(days, 1)} 天 < 桥接 45 天`,
        tone: "warning"
      });
    }
  }
  const profit = row.monthProfit == null ? null : Number(row.monthProfit);
  if (profit != null && Number.isFinite(profit) && profit < 0) {
    out.push({
      key: "loss",
      label: `近30天利润 ${reasonNumber(profit)} 元`,
      tone: "danger"
    });
  }
  const suggested = Number(row.inputSuggestTotal || 0);
  if (suggested > 0) {
    out.push({
      key: "suggest",
      label: `系统建议 ${reasonNumber(suggested)} 件`,
      tone: "warning"
    });
  }
  return out;
}

/**
 * 把服务端工作状态翻译成运营能理解的“为什么现在处理”。
 * 这里只解释已有状态与快照事实，不推断领星动作是否执行或生效。
 */
function blockedReason(row: OpsProductRow): WorkReason {
  if (row.blockingReason === "inactive_offer") {
    return {
      title: "非在售 · 建议保留",
      detail: "当前链接非在售，保留当日备货建议供复核；非在售不等于停补，实际采购和发货仍需重新核对。",
      tone: "muted"
    };
  }
  if (row.blockingReason === "recommendation_missing") {
    return {
      title: String(row.grade).toUpperCase() === "NEW" ? "新品观察中" : "暂无备货建议",
      detail: "产品身份字段完整，当前尚无可匹配的备货建议，暂不能保存备货判断。请先查看发货与开售进度；无销量不代表身份缺失，也不能据此认定尚未开售。",
      tone: "muted"
    };
  }
  return {
    title: "产品身份待核验",
    detail: row.blockingReason === "identity_conflict"
      ? "同一产品匹配到多条记录或店铺SID冲突，需核对关联后才能保存判断。"
      : row.missingIdentityFields?.length
        ? `缺少：${row.missingIdentityFields.join("、")}。补齐后才能保存判断。`
        : "当前记录不能唯一对应到可写的备货建议行，需核验关联；不代表销量或库存缺失。",
    tone: "warning"
  };
}

export function suggestionText(row: OpsProductRow): string {
  if (row.canSave === false || row.inputSuggestTotal == null) return "—";
  return `${Number(row.inputSuggestTotal).toLocaleString("zh-CN")} 件`;
}

export function workReason(
  row: OpsProductRow,
  state: OpsItemState,
  latestLog?: OpsActionLog | null,
  dueDate?: string | null
): WorkReason {
  const status = listingSearchStatus(row);
  if (status) {
    return {
      title: `${status}搜索结果 · 暂无备货建议`,
      detail: `当前 Listing ${status === "停售" ? "已停售" : status}，暂无当前备货建议。可查看产品分析及发货与开售明细，暂不能保存备货判断。`,
      tone: status === "停售" ? "warning" : "muted"
    };
  }
  if (row.source === "jingpu_listing") {
    return {
      title: row.observationEvidence?.available
        ? `精铺正式备货建议 · ${row.observationCategory || "待核验"}`
        : "精铺在售 Listing · 正式备货表待匹配",
      detail: `等级暂统一为 D，未作经营评级。${row.observationReason || row.observationEvidence?.note || "正式备货表待匹配"}。销量来自 Listing，库存与实际利润按选中产品读取；暂不支持保存备货判断。`,
      tone: "warning"
    };
  }
  if (state === "blocked") {
    return blockedReason(row);
  }

  if (row.executionAdvice) {
    const allocation = parseDispatchAllocation(row.executionAdvice);
    const risks = supplyRisks(row, latestLog, dueDate || formatDate(reviewDate(latestLog || null)));
    const alerts = [...risks, ...rowAlerts(row)];
    return {
      title: allocation.executable ? "待安排发货" : row.executionAdvice.procurement.formalChannels.total
        ? "待安排采购" : allocation.valid ? "库存与供应跟进" : "发货分配待核",
      detail: latestLog ? reviewPlanText(latestLog, dueDate) : "按当前建议办理；进度以业务单据为准。",
      tone: alerts.some(alert => alert.tone === "danger") ? "danger" : "warning",
      alerts
    };
  }

  // 复盘/跟踪行原本只有一句模板文案(整屏 8 行一模一样),
  // 现在把该行自己的预警带上,运营扫一眼就知道哪个先处理。
  const alerts = rowAlerts(row);
  const suggestedTotal = Number(row.inputSuggestTotal || 0);

  const change = gradeChange(row, latestLog);
  const priorityLabel = weeklyPriorityLabel(row);
  if (!change && row.weeklyPriority && priorityLabel) {
    const tracking = state === "tracking";
    const priorityTone =
      row.weeklyPriority.kind === "promotion"
        ? "success"
        : row.weeklyPriority.kind === "ads"
          ? "danger"
          : "warning";
    return {
      title: tracking
        ? `本周待判断来源：${priorityLabel} · ${latestLog ? `已记录“${actionLabel(latestLog.action)}”` : "已有内部判断"}`
        : `本周待判断来源：${priorityLabel}`,
      detail: [
        row.weeklyPriority.action,
        row.weeklyPriority.basis,
        tracking ? reviewPlanText(latestLog, dueDate) : ""
      ]
        .filter(Boolean)
        .join("；"),
      tone: priorityTone,
      alerts
    };
  }

  if (change) {
    return {
      title: `等级变化 ${change.before} → ${change.after}`,
      detail: `上次记录“${actionLabel(latestLog!.action)}”；${change.worsened ? "等级变差，请重新判断" : "请复盘等级变化"}。原动作与反馈保留。`,
      tone: change.worsened ? "danger" : "warning",
      alerts: [{ key: "grade-change", label: `等级变化 ${change.before} → ${change.after}`,
        tone: change.worsened ? "danger" : "warning" }, ...alerts]
    };
  }

  if (state === "review") {
    const date = dueDate || formatDate(reviewDate(latestLog || null));
    const source =
      suggestedTotal > 0
        ? "系统备货建议"
        : row.diagnosisAction
          ? `产品诊断 · ${row.diagnosisAction}`
          : "历史内部判断";
    return {
      title: latestLog
        ? `待判断来源：${source} · “${actionLabel(latestLog.action)}”已到复盘日`
        : `待判断来源：${source} · 已到复盘日`,
      detail: date === "—" ? "需要重新核对经营结果。" : `原计划 ${date} 复盘。`,
      tone: alerts.some(a => a.tone === "danger") ? "danger" : "warning",
      alerts
    };
  }

  if (state === "tracking") {
    const source =
      suggestedTotal > 0
        ? "系统备货建议"
        : row.diagnosisAction
          ? `产品诊断 · ${row.diagnosisAction}`
          : "运营主动记录";
    return {
      title: latestLog
        ? `待判断来源：${source} · 已记录“${actionLabel(latestLog.action)}”`
        : `待判断来源：${source} · 已有内部判断`,
      detail: `${suggestedTotal > 0 ? `当前系统建议 ${reasonNumber(suggestedTotal)} 件；` : ""}${reviewPlanText(latestLog, dueDate)}`,
      tone: alerts.some(a => a.tone === "danger") ? "warning" : "success",
      alerts
    };
  }

  if (state === "quiet") {
    return {
      title: "当前没有命中处理规则",
      detail: "可进入产品分析查看经营、广告、库存和 Listing 事实。",
      tone: "muted"
    };
  }

  if (suggestedTotal > 0) {
    const stockDays = row.stockDays;
    return {
      title:
        stockDays != null && Number(stockDays) <= 0
          ? "备货快照显示当前无可售覆盖"
          : "系统已有备货建议",
      detail: "确认数量与渠道后留下判断。",
      tone: "danger",
      alerts
    };
  }

  if (isNewProductWithoutFirstAction(row)) {
    const listingDays = Number(row.listingDays);
    const noSales = Number(row.s30 || 0) <= 0;
    return {
      title: noSales
        ? `新品上架 ${listingDays} 天仍未出单，且尚无首轮动作`
        : `新品上架 ${listingDays} 天，已售 ${Number(row.s30 || 0)} 件`,
      detail: noSales
        ? "结合有货天数核对曝光、广告与 Listing，并记录首轮判断。"
        : "已形成动销；结合订单利润优化售价、成本和广告效率，并评估库存衔接。尚无内部判断记录不代表未开展运营。",
      tone: noSales ? "warning" : "success",
      alerts
    };
  }

  const grade = String(row.grade || "").trim();
  if (/[CD]$/i.test(grade)) {
    return {
      title: `经营等级 ${grade}，需要运营判断`,
      detail: "请确认继续观察、清库存或采取其它后续处理。",
      tone: "danger",
      alerts
    };
  }

  return {
    title: "等待运营判断",
    detail: "请结合产品详情中的经营事实留下判断。",
    tone: "danger",
    alerts
  };
}
