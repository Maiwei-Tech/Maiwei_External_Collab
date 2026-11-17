import type {
  ExecutionChannels,
  DispatchAllocation,
  ExecutionView,
  ProcurementStatus,
  RestockExecutionAdvice
} from "@/api/restock-execution";

export const purchaseReceiptLabel = "采购中 · 待核签收";
const unknownPurchaseReceiptLabel = `${purchaseReceiptLabel}（数量待核）`;

export const executionViews: {
  value: ExecutionView; label: string; group?: "执行清单" | "跟进与风险" | "历史视图"
}[] = [
  { value: "all", label: "全部执行清单" },
  { value: "execution_purchase", label: "需新增采购", group: "执行清单" },
  { value: "execution_dispatch", label: "建议发货", group: "执行清单" },
  { value: "air_dispatch", label: "空派有建议量", group: "执行清单" },
  { value: "kahang_dispatch", label: "卡航有建议量", group: "执行清单" },
  { value: "sea_dispatch", label: "海派有建议量", group: "执行清单" },
  { value: "purchase_arrival", label: purchaseReceiptLabel, group: "跟进与风险" },
  { value: "plan_pending", label: "发货计划待处理", group: "跟进与风险" },
  { value: "gap", label: "预计衔接断层", group: "跟进与风险" },
  { value: "verify", label: "问题处理", group: "跟进与风险" },
  { value: "purchase", label: "待采购（原视图）", group: "历史视图" },
  { value: "dispatch", label: "待发货（含采购待签收）", group: "历史视图" },
  { value: "signed", label: "已签收待安排", group: "历史视图" },
  { value: "followup", label: "履约跟进", group: "历史视图" },
  { value: "consolidation", label: "待凑单", group: "历史视图" }
];
export function normalizeExecutionView(value: unknown): ExecutionView {
  return executionViews.find(item => item.value === value)?.value || "all";
}
export const procurementLabels: Record<ProcurementStatus, string> = {
  no_new_purchase: "当前无新增采购建议",
  wait_consolidation: "待凑单",
  verify_supply_before_purchase: "采购前核对供应 / 交期",
  review_purchase: "核对采购建议",
  price_observation: "调价观察·暂缓补货",
  price_review_due: "调价观察·需复核",
  price_evidence_missing: "价格依据待核·暂缓补货",
  recommendation_unknown: "正式建议数据不完整"
};
export const executionActionLabels: Record<string, string> = {
  new_purchase: "新增采购",
  local_dispatch: "现货发货",
  purchase_plan_followup: "计划转采购",
  purchase_followup: "采购交期跟进",
  signed_receipt_followup: "已签收发货核对",
  shipment_followup: "发货 / 物流跟进",
  observation_review: "调价观察复核",
  stockout_review: "断货处理"
};
export function executionNumber(value: unknown, digits = 0) {
  return typeof value === "number" && Number.isFinite(value) && value >= 0
    ? value.toLocaleString("zh-CN", { maximumFractionDigits: digits })
    : "待核";
}
export function channelText(channels: ExecutionChannels) {
  return `空派 ${executionNumber(channels.air)} / 卡航 ${executionNumber(channels.kahang)} / 海派 ${executionNumber(channels.sea)}`;
}

const quantity = (value: unknown): value is number =>
  typeof value === "number" && Number.isInteger(value) && value >= 0 && value <= 1000000;
const modes = ["air", "kahang", "sea"] as const;

export function priceObservationSummary(advice?: RestockExecutionAdvice | null): {
  label: string;
  reasons: string[];
  evidence: string;
  review: string;
  reviewOn: string | null;
  earlyReview: boolean;
} | null {
  const validity = advice?.adviceValidity;
  if (!advice || !["price_observation", "price_review_due", "price_evidence_missing"].includes(advice.procurement?.status) ||
    validity?.hold !== true) return null;
  const postChange = validity.postChange;
  const reasons = (validity.reasons || []).map(reason =>
    postChange?.profit == null && reason === "新价期利润证据不足或非正" ? "新价期利润待核" : reason);
  const reviewOn = typeof validity.reviewOn === "string" && /^\d{4}-\d{2}-\d{2}$/.test(validity.reviewOn) &&
    Number.isFinite(Date.parse(`${validity.reviewOn}T00:00:00Z`)) &&
    new Date(`${validity.reviewOn}T00:00:00Z`).toISOString().slice(0, 10) === validity.reviewOn ? validity.reviewOn : null;
  const earlyReview = validity.earlyReview === true;
  const evidence = quantity(postChange?.completeDays)
    ? `新价期${executionNumber(postChange.completeDays)}个完整销售日${quantity(postChange.units) && quantity(postChange.orders)
      ? ` · ${executionNumber(postChange.units)}件 / ${executionNumber(postChange.orders)}单` : ""}` : "";
  return {
    label: validity.label?.trim() || "调价观察，暂缓新增采购",
    reasons, evidence, review: reviewOn ? `${earlyReview ? "提前复核" : "复核"} ${reviewOn}` : "复核日期待核",
    reviewOn, earlyReview
  };
}

export function validExecutionChannels(value: ExecutionChannels | null | undefined) {
  return Boolean(value && [...modes, "total" as const].every(key => quantity(value[key])) &&
    value.total === modes.reduce((sum, key) => sum + value[key]!, 0));
}

function validDispatchTarget(advice: RestockExecutionAdvice, allocation: DispatchAllocation) {
  const input = allocation.input;
  const arrivalDays = input?.mode === "first-replenishment-arrival-30-v2" ? [14, 21, 30]
    : input?.mode === "stable-arrival-85-v1" ? [85] : null;
  if (arrivalDays) {
    const target = allocation.targetDate;
    const snapshot = advice.identity.snapshotDate;
    return allocation.targetAnchor === "fba_sellable_date" && input.targetAnchor === "fba_sellable_date" &&
      arrivalDays.includes(allocation.targetDays) && input.targetDays === allocation.targetDays && target === input.targetDate &&
      typeof target === "string" && /^\d{4}-\d{2}-\d{2}$/.test(target) &&
      Number.isFinite(Date.parse(`${target}T00:00:00Z`)) &&
      new Date(`${target}T00:00:00Z`).toISOString().slice(0, 10) === target &&
      typeof snapshot === "string" && /^\d{4}-\d{2}-\d{2}$/.test(snapshot) &&
      Number.isFinite(Date.parse(`${snapshot}T00:00:00Z`)) &&
      new Date(`${snapshot}T00:00:00Z`).toISOString().slice(0, 10) === snapshot && target >= snapshot;
  }
  return ["fresh_demand", "legacy_route_reclassification"].includes(input?.mode) &&
    allocation.targetAnchor === "snapshot_date";
}

// All surfaces read the same source allocation. Unsigned routing is never dispatch stock.
export function parseDispatchAllocation(advice?: RestockExecutionAdvice | null): {
  valid: boolean;
  executable: boolean;
  note: string;
  allocation: DispatchAllocation | null;
} {
  const invalid = (note = "发货分配待更新") => ({ valid: false, executable: false, note, allocation: null });
  const shipping = advice?.shipping;
  const allocation = shipping?.allocation;
  const observation = priceObservationSummary(advice);
  if (shipping?.allocationVersion !== "signed-ready-v1" || allocation?.version !== "signed-ready-v1")
    return invalid();
  if (shipping.dispatchAllocationStatus === "invalid" || shipping.dispatchAllocationStatus === "not_generated" ||
    shipping.pendingRoutingIsDispatchable !== false || allocation.realtimeVerified !== false ||
    allocation.writesBusinessOrder !== false || !validDispatchTarget(advice!, allocation))
    return invalid("发货分配数据待核");
  if (!validExecutionChannels(allocation.channels) || !validExecutionChannels(shipping.localChannels) ||
    !validExecutionChannels(allocation.unsignedChannels) || !validExecutionChannels(shipping.pendingPurchaseChannels) ||
    [...modes, "total" as const].some(mode => allocation.unsignedChannels[mode] !== shipping.pendingPurchaseChannels[mode]) ||
    ![allocation.readyQty, allocation.availableLocal, allocation.availableSigned, allocation.heldQty].every(quantity) ||
    allocation.readyQty !== allocation.availableLocal + allocation.availableSigned ||
    allocation.channels.total! > allocation.readyQty ||
    advice?.inventory.readyToDispatch !== allocation.readyQty || advice.inventory.signedReady !== allocation.availableSigned ||
    (allocation.targetDays != null && (typeof allocation.targetDays !== "number" || !Number.isFinite(allocation.targetDays) || allocation.targetDays < 0)))
    return invalid("发货分配数据待核");
  let local = 0;
  let signed = 0;
  for (const mode of modes) {
    const source = allocation.sources?.[mode];
    if (!source || !quantity(source.local) || !quantity(source.signed) ||
      source.local + source.signed !== allocation.channels[mode] ||
      shipping.localChannels[mode] !== allocation.channels[mode]) return invalid("发货来源数据待核");
    local += source.local;
    signed += source.signed;
  }
  if (local > allocation.availableLocal || signed > allocation.availableSigned ||
    (allocation.status !== "review_dispatch" && allocation.status !== "no_dispatch" && allocation.status !== "observation_hold") ||
    (allocation.status === "no_dispatch" && allocation.channels.total !== 0) ||
    (allocation.status === "review_dispatch" && (allocation.channels.total === 0 || shipping.status !== "review_dispatch"))) return invalid("发货分配数据待核");
  if (allocation.status === "observation_hold") {
    if (!observation || shipping.status !== "observation_hold" || allocation.input.enabled !== false ||
      !validExecutionChannels(advice.procurement.formalChannels) || advice.procurement.formalChannels.total !== 0 ||
      allocation.channels.total !== 0 || allocation.unsignedChannels.total !== 0) return invalid("发货分配数据待核");
    return { valid: true, executable: false, note: "调价观察，暂缓自动发货建议", allocation };
  }
  if (observation) return invalid("调价观察，暂缓自动发货建议");
  const executable = allocation.status === "review_dispatch" && shipping.status === "review_dispatch" &&
    typeof advice.identity.snapshotId === "number" && Number.isSafeInteger(advice.identity.snapshotId) && advice.identity.snapshotId > 0 &&
    Boolean(advice.source.generatedAt && Number.isFinite(Date.parse(advice.source.generatedAt)));
  return { valid: true, executable, note: executable ? "" : allocation.status === "no_dispatch" ? "暂无发货建议" : "发货确认数据待核", allocation };
}

export function signedReceiptQty(advice: RestockExecutionAdvice) {
  const receipts = advice.actions.filter(item => item.kind === "signed_receipt_followup");
  // v1只有聚合签收量；多条动作不能证明互斥，不自行相加。
  return receipts.length === 1 ? receipts[0].qty : null;
}

export function positiveChannelText(channels?: ExecutionChannels) {
  if (!channels) return "待核";
  return ([['空派', channels.air], ['卡航', channels.kahang], ['海派', channels.sea]] as const)
    .filter(([, qty]) => typeof qty === 'number' && qty > 0)
    .map(([name, qty]) => `${name} ${executionNumber(qty)} 件`).join(' · ') || "无正量渠道意向";
}

export function executionPurchaseSummary(advice: RestockExecutionAdvice) {
  const observation = priceObservationSummary(advice);
  if (observation) return observation.label;
  const qty = advice.procurement.formalChannels.total;
  if (advice.procurement.status === "recommendation_unknown" || typeof qty !== 'number' || !Number.isInteger(qty) || qty < 0)
    return "采购待核";
  return qty === 0 ? "无需新增采购" : `采购 ${executionNumber(qty)} 件`;
}

type CurrentExecutionIdentity = {
  sid?: string;
  shop: string;
  asin: string;
  sku: string;
  localSku: string;
  executionAdviceStatus?: string;
  buying?: number | null;
  currentShippingStockQuantity?: number | null;
  currentShippingStockStatus?: "available" | "unavailable" | "unknown";
  currentShippingSignedQuantity?: number | null;
  currentShippingPendingQuantity?: number | null;
  currentShippingReservedQuantity?: number | null;
  currentShippingStockReason?: string | null;
  currentShippingStockCheckedAt?: string | null;
  currentShippingWarehouseQuantity?: number | null;
  currentShippingWarehouseStatus?: "available" | "unavailable" | "unknown";
};

export type ShippingStockUpdate = {
  owner: string;
  identity: Pick<CurrentExecutionIdentity, "sid" | "shop" | "asin" | "sku" | "localSku">;
  facts: Pick<CurrentExecutionIdentity,
    "currentShippingStockQuantity" | "currentShippingStockStatus" |
    "currentShippingWarehouseQuantity" | "currentShippingWarehouseStatus" |
    "currentShippingSignedQuantity" | "currentShippingReservedQuantity" |
    "currentShippingStockReason" | "currentShippingStockCheckedAt">;
};

export function currentShippingStockSummary(current?: CurrentExecutionIdentity) {
  const known = Boolean(current && ["available", "unavailable"].includes(current.currentShippingWarehouseStatus || "") &&
    quantity(current.currentShippingWarehouseQuantity));
  const dispatchKnown = Boolean(current && ["available", "unavailable"].includes(current.currentShippingStockStatus || "") &&
    quantity(current.currentShippingStockQuantity));
  const reserved = quantity(current?.currentShippingReservedQuantity) ? current.currentShippingReservedQuantity : null;
  const sourceReason = current?.currentShippingStockReason?.trim();
  const limitLabel = dispatchKnown ? `新计划可发上限 ${executionNumber(current!.currentShippingStockQuantity)} 件`
    : `新计划可发上限待核${sourceReason ? `：${sourceReason}` : "：库存或计划占用量不完整，请核对原单"}`;
  return {
    quantity: known ? current!.currentShippingWarehouseQuantity! : null,
    label: known ? `库存可用 ${executionNumber(current!.currentShippingWarehouseQuantity)} 件` : "库存待核",
    dispatchQuantity: dispatchKnown ? current!.currentShippingStockQuantity! : null,
    limitLabel,
    reason: [!known ? sourceReason || "仓库库存来源未返回完整可用量，请刷新或核查原库存" : "", limitLabel,
      quantity(current?.currentShippingSignedQuantity) && current.currentShippingSignedQuantity > 0
        ? `另有已核签收未入库 ${executionNumber(current.currentShippingSignedQuantity)} 件，装箱前核实实物` : "",
      reserved != null && reserved > 0 ? `已考虑计划占用 ${executionNumber(reserved)} 件` : ""].filter(Boolean).join("；"),
    checkedAt: current?.currentShippingStockCheckedAt || null
  };
}

function matchesCurrentExecutionAdvice(
  advice?: RestockExecutionAdvice | null,
  current?: CurrentExecutionIdentity
) {
  const identity = advice?.identity;
  const source = advice?.source;
  const normalized = (value: unknown) => typeof value === "string" ? value.trim().toLocaleLowerCase("en-US") : "";
  const table = source?.scope === "puhuo" ? "restock_suggestion_daily_snapshot"
    : source?.scope === "jingpu" ? "restock_jingpu_suggestion_daily_snapshot" : null;
  if (!advice || advice.version !== "restock-execution-v1" || advice.mode !== "execution_read_model" ||
    advice.formalQuantitiesChanged !== false || source?.realtimeVerified !== false ||
    typeof identity?.snapshotId !== "number" || !Number.isSafeInteger(identity.snapshotId) || identity.snapshotId <= 0 ||
    !/^\d{4}-\d{2}-\d{2}$/.test(identity.snapshotDate) || !Number.isFinite(Date.parse(`${identity.snapshotDate}T00:00:00Z`)) ||
    new Date(`${identity.snapshotDate}T00:00:00Z`).toISOString().slice(0, 10) !== identity.snapshotDate ||
    !source.generatedAt || !Number.isFinite(Date.parse(source.generatedAt)) ||
    !table || source.table !== table ||
    ![identity.shop, identity.asin, identity.sellerSku, identity.localSku].every(normalized) ||
    advice.shipping?.pendingRoutingIsDispatchable !== false || !Array.isArray(advice.actions)) return false;
  if (current && ((current.executionAdviceStatus && current.executionAdviceStatus !== "available") ||
    [[identity.shop, current.shop], [identity.asin, current.asin], [identity.sellerSku, current.sku], [identity.localSku, current.localSku]]
      .some(([expected, actual]) => normalized(expected) !== normalized(actual)))) return false;
  return true;
}

export function pendingPurchaseDispatchSummary(
  advice?: RestockExecutionAdvice | null,
  current?: CurrentExecutionIdentity
) {
  const matched = matchesCurrentExecutionAdvice(advice, current);
  const channels = matched ? advice!.shipping.pendingPurchaseChannels : null;
  // A current PO check supersedes old snapshot actions, including a confirmed zero.
  if (current && "currentShippingPendingQuantity" in current) {
    const qty = current.currentShippingPendingQuantity;
    if (!quantity(qty)) return unknownPurchaseReceiptLabel;
    if (qty === 0) return "";
    if (validExecutionChannels(channels) && channels!.total! > 0 && channels!.total! <= qty)
      return `${purchaseReceiptLabel} · ${positiveChannelText(channels!)}`;
    return `${purchaseReceiptLabel} ${executionNumber(qty)} 件`;
  }
  // buying聚合采购中与已签收，只能提示核查，不能解释为未签收件数。
  const fallback = current && [current.sid, current.shop, current.asin, current.sku, current.localSku]
    .every(value => typeof value === "string" && value.trim()) &&
    typeof current.buying === "number" && Number.isFinite(current.buying) && current.buying > 0 ? unknownPurchaseReceiptLabel : "";
  if (!matched) return fallback;
  if (validExecutionChannels(channels) && channels!.total! > 0)
    return `${purchaseReceiptLabel} · ${positiveChannelText(channels!)}`;
  // 采购跟进是未到仓余额；未转单、已签收及多条动作不自行相加。
  const followups = advice!.actions.filter(action => action?.kind === "purchase_followup");
  const qty = followups.length === 1 ? followups[0].qty : null;
  return quantity(qty) && qty > 0 ? `${purchaseReceiptLabel} ${executionNumber(qty)} 件` : "";
}

export function shippingPlanningSummary(advice?: RestockExecutionAdvice | null, current?: CurrentExecutionIdentity) {
  const matched = matchesCurrentExecutionAdvice(advice, current);
  const parsed = matched ? parseDispatchAllocation(advice) : null;
  const pending = pendingPurchaseDispatchSummary(advice, current);
  const stock = currentShippingStockSummary(current);
  const currentText = current ? stock.label : "";
  let routing = "";
  if (matched && priceObservationSummary(advice)) routing = "调价观察，暂缓自动发货建议";
  if (parsed?.valid) {
    const local = parsed.allocation!.channels;
    const unsigned = parsed.allocation!.unsignedChannels;
    const combined: ExecutionChannels = {
      air: local.air! + unsigned.air!, kahang: local.kahang! + unsigned.kahang!,
      sea: local.sea! + unsigned.sea!, total: local.total! + unsigned.total!
    };
    if (validExecutionChannels(combined) && combined.total! > 0) routing = `预排 ${positiveChannelText(combined)}`;
  }
  if (!routing && (pending || currentText)) routing = "渠道待更新";
  return { current: currentText, pending, routing };
}

export function shippingStockDisplay(advice?: RestockExecutionAdvice | null, current?: CurrentExecutionIdentity) {
  const stock = currentShippingStockSummary(current);
  const planning = shippingPlanningSummary(advice, current);
  const observation = matchesCurrentExecutionAdvice(advice, current) && priceObservationSummary(advice);
  const note = stock.quantity == null ? ""
    : stock.dispatchQuantity == null ? "发货量待核"
    : stock.dispatchQuantity !== stock.quantity ? `新计划上限 ${executionNumber(stock.dispatchQuantity)} 件`
    : observation ? "调价观察"
    : planning.pending ? purchaseReceiptLabel : "";
  return {
    label: stock.quantity == null
      ? current?.currentShippingStockReason?.includes("失败") ? "库存读取失败" : "库存未取得"
      : stock.label,
    note,
    details: [...new Set([
      stock.reason,
      stock.checkedAt ? `本次库存读取 ${stock.checkedAt.replace("T", " ").slice(0, 19)}` : "",
      planning.pending,
      planning.routing
    ].filter(Boolean))]
  };
}

export function executionDispatchSummary(advice: RestockExecutionAdvice, current?: CurrentExecutionIdentity) {
  const pending = pendingPurchaseDispatchSummary(advice, current);
  if (pending === unknownPurchaseReceiptLabel) return [pending];
  const parsed = parseDispatchAllocation(advice);
  const arrived = !parsed.valid || priceObservationSummary(advice) ? [parsed.note] : parsed.allocation!.channels.total! > 0
    ? [positiveChannelText(parsed.allocation!.channels)] : [];
  return pending ? [...arrived, pending] : arrived;
}
export function executionSummary(advice?: RestockExecutionAdvice | null) {
  if (!advice) return [];
  const followups = advice.actions.filter(
    item => !["new_purchase", "local_dispatch"].includes(item.kind)
  );
  const purchaseStatus = {
    no_new_purchase: "",
    wait_consolidation: " · 待凑单",
    verify_supply_before_purchase: " · 先核供应",
    review_purchase: " · 待确认",
    recommendation_unknown: ""
  }[advice.procurement.status];
  return [
    priceObservationSummary(advice)?.label || `采购 ${advice.procurement.status === "recommendation_unknown" ? "待核" : executionNumber(advice.procurement.formalChannels.total)} 件${purchaseStatus}`,
    executionDispatchSummary(advice).join(" · ") || "暂无发货建议",
    ...(followups.length
      ? [
          `${executionActionLabels[followups[0].kind] || "动作待核"}${followups.length > 1 ? ` · 另${followups.length - 1}项` : ""}`
        ]
      : [])
  ];
}

export function executionListSummary(advice?: RestockExecutionAdvice | null, current?: CurrentExecutionIdentity) {
  if (!advice) {
    const pending = pendingPurchaseDispatchSummary(advice, current);
    return pending ? ["执行建议未就绪", pending] : ["执行建议未就绪"];
  }
  return [executionPurchaseSummary(advice), ...executionDispatchSummary(advice, current)];
}

export function executionRisk(advice: RestockExecutionAdvice) {
  if (priceObservationSummary(advice)) return { coverage: "覆盖天数待核", check: "复核调价后需求" };
  const days = advice.inventory.immediateCoverageDays;
  return {
    coverage:
      days == null
        ? "FBA可售待核"
        : days === 0
          ? "FBA可售不足1天"
          : `FBA可售约 ${executionNumber(days, 2)} 天`,
    check: days == null ? "先核库存与销速" : "核对到货衔接"
  };
}

export function executionTasks(advice: RestockExecutionAdvice) {
  const purchase = advice.procurement;
  const observation = priceObservationSummary(advice);
  const steps: Record<string, { title: string; check: string; done: string }> =
    {
      observation_review: {
        title: "复核调价后的补货需求",
        check: observation ? [observation.evidence, observation.review].filter(Boolean).join("；") : "核对新价完整销售日和利润证据。",
        done: "确认新价销量与利润依据，再复核采购及发货安排。"
      },
      local_dispatch: {
        title: "核对并安排现货发货",
        check: `本地可分配 ${executionNumber(advice.inventory.freeLocal)} 件；核对库存占用、发货渠道及预计可售时间。`,
        done: "核对发货计划的数量和渠道；审批完成后继续确认实际交运。"
      },
      new_purchase: {
        title:
          purchase.status === "wait_consolidation"
            ? "确认凑单或复查安排"
            : "核对新增采购",
        check: `先查已有采购和在途的剩余量、预计可售日，再核对本次采购 ${executionNumber(purchase.formalChannels.total)} 件及交期。`,
        done: "核对采购计划与采购单；调整、暂不补或延后时记录原因和复查日。"
      },
      purchase_plan_followup: {
        title: "核对计划是否转采购单",
        check: "按计划行核对已转单数量、未转余额和预计交期。",
        done: "采购单及剩余计划可对账；未转部分有下一处理时间。"
      },
      purchase_followup: {
        title: "跟进采购到仓",
        check: "查询采购物流，核对该商品未到仓余额和预计签收时间。",
        done: "对应采购明细有签收证据；随后继续核对质检和入库。"
      },
      signed_receipt_followup: {
        title: "安排已签收货发货",
        check: "系统读取已签收可用量并扣除已有计划占用，自动分配发货方式。",
        done: "按系统带入的数量生成发货计划；装箱前核对实物。"
      },
      shipment_followup: {
        title: "跟进发货与物流",
        check: "按货件核对实际交运、运输、FBA接收和预计可售日。",
        done: "确认每票的当前节点；延误有跟进人，首次可售后再复查风险。"
      },
      stockout_review: {
        title: "核对断货与补救安排",
        check: "核对当前FBA可售和最快可衔接的有效供应，必要时协调渠道。",
        done: "记录补救安排和复查日，后续用真实可售库存验证。"
      }
    };
  return advice.actions.map((action, index) => ({
    key: `${action.kind}-${index}`,
    kind: action.kind,
    title: `${steps[action.kind]?.title || "核对待处理事项"}${action.qty == null ? "" : ` ${executionNumber(action.qty)} 件`}`,
    why:
      action.kind === "local_dispatch"
        ? "本次有本地发货建议，需核对到货能否赶上销售需求。"
        : action.kind === "new_purchase"
          ? purchase.status === "wait_consolidation"
            ? "本次小单或未达起订要求，需确定凑单安排；库存风险仍需跟进。"
            : "正式快照有新增采购建议；已有供应和交期仍需核对，防止重复采购。"
          : action.kind === "observation_review" && observation ? observation.reasons.join("；") : action.reason,
    check: steps[action.kind]?.check || "核对原始单据和对应数量、时间。",
    done: steps[action.kind]?.done || "用业务单据状态确认进度。",
    ownerRole: action.ownerRole
  }));
}
