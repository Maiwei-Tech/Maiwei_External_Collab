import type {
  Candidate,
  ImportRow,
  Meta,
  ProfitEstimate,
  Requirements,
  Scope,
  Task,
  TaskDetail,
  TaskStatus
} from "@/api/supply-chain";

export const skuKey = (value: string) => value.trim().toUpperCase();

export function uploadTime(value?: string | null): string {
  if (!value) return "未记录";
  const normalized = value.replace(" ", "T");
  const date = new Date(
    /(?:Z|[+-]\d{2}:\d{2})$/i.test(normalized)
      ? normalized
      : `${normalized}+08:00`
  );
  if (!Number.isFinite(date.getTime())) return "未记录";
  return new Intl.DateTimeFormat("sv-SE", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false
  }).format(date);
}

export const statusLabels: Record<TaskStatus, string> = {
  pending_assignment: "待分配",
  assigned: "已分配",
  sourcing: "寻源中",
  pending_review: "待审核",
  approved: "已通过",
  rejected: "已否决",
  failed: "已确认失败",
  returned: "待采购修改",
  needs_info: "待开发补充",
  cancelled: "已取消"
};
export function taskStatusLabel(
  task: Pick<Task, "status" | "workflow_version">
): string {
  if (task.workflow_version === 3 && task.status === "approved")
    return "已确认直录";
  return task.status === "pending_review" && task.workflow_version === 2
    ? "待运营审核"
    : statusLabels[task.status] || task.status;
}

/**
 * 队列顶部那一排快捷状态标签。
 *
 * 2026-09-20 用户:「能不能新增可以看到已否决，已取消的产品」。这两个都是终态,
 * 原来只能从「全部状态」下拉里翻出来,没有一键入口,看着就像这些品凭空消失了。
 * 后端本来就返回它们 —— scope=all/created 不按状态过滤,counts 覆盖 svc.STATES
 * 全部十种 —— 缺的只是这一排里的位置。
 *
 * 各视角只放这个视角里真会出现、且值得一键切的状态:
 * - review「待我审核」按定义只有 pending_review 一种,不给别的标签
 * - revision「待我修改」是待办队列,把终态放进去等于把处理完的又塞回待办里
 */
export function quickStatusesFor(scope: Scope): (TaskStatus | "")[] {
  if (scope === "references") return ["approved"];
  if (scope === "registration") return [""];
  if (scope === "review") return ["pending_review"];
  if (scope === "revision") return ["", "needs_info", "returned"];
  if (scope === "mine")
    return [
      "",
      "assigned",
      "sourcing",
      "returned",
      "pending_review",
      "approved",
      "rejected",
      "cancelled"
    ];
  return [
    "",
    "pending_assignment",
    "assigned",
    "sourcing",
    "pending_review",
    "needs_info",
    "returned",
    "rejected",
    "approved",
    "cancelled"
  ];
}
export function reviewLinkTask(
  path: string,
  query: Record<string, unknown>,
  meta: Pick<Meta, "can_import"> | null
): number | null {
  if (
    path !== "/listing/sourcing" ||
    !meta?.can_import ||
    (query.view !== "review" && query.view !== "registration") ||
    typeof query.task !== "string" ||
    !/^[1-9]\d*$/.test(query.task)
  )
    return null;
  const id = Number(query.task);
  return Number.isSafeInteger(id) ? id : null;
}
export type RequirementMode = "sourcing" | "direct";
export function requirementMode(
  workflowVersion?: number,
  entryMode?: RequirementMode
): RequirementMode {
  return workflowVersion === 3 || entryMode === "direct"
    ? "direct"
    : "sourcing";
}
export const requirementNoteLabel = (mode: RequirementMode) =>
  mode === "direct" ? "采购注意事项" : "寻源要求";
const requirementNoteKeys = [
  "寻源要求",
  "采购需求",
  "采购要求",
  "采购注意事项",
  "purchase_requirements",
  "purchase_priority"
];
export function requirementNote(values: Requirements): string {
  const lines = new Set<string>();
  for (const key of requirementNoteKeys) {
    if (values[key] == null) continue;
    for (const line of String(values[key])
      .replace(/\r\n?/g, "\n")
      .split("\n")) {
      const text = line.trim();
      if (text) lines.add(text);
    }
  }
  return [...lines].join("\n");
}
export const requirementLabels = [
  "预计首批采购量",
  "尺寸范围",
  "重量范围",
  "产品成本范围（含物流费）",
  "利润控制"
];
export const freightForwarders = [
  { name: "八稳", divisor: 6000 },
  { name: "袋数", divisor: 6000 },
  { name: "壹壹", divisor: 7000 },
  { name: "鼎宸", divisor: 6000 },
  { name: "易达", divisor: 6000 },
  { name: "美邦", divisor: 6000 }
];
export function freightForwarderName(value: unknown): string {
  const name = String(value ?? "").trim();
  return name === "袋你飞" ? "袋数" : name;
}
export function freightBasisText(
  requirements: Requirements,
  profit: ProfitEstimate
): string {
  const name = freightForwarderName(requirements["头程货代"]);
  const basis = profit.first_leg_basis;
  const rate =
    basis?.unit_price == null
      ? "头程单价未获取"
      : `头程单价 ${basis.unit_price} 元/kg（${basis.source}）`;
  const period =
    basis?.start && basis?.end
      ? `；${basis.start}—${basis.end}，${basis.samples}票`
      : "";
  return `头程货代：${name || "未选择（默认）"}；体积重除数：${profit.rates?.["体积重除数"] ?? "待确认"}；${rate}${period}${basis?.message ? `；${basis.message}` : ""}`;
}
export function commissionBasisText(profit: ProfitEstimate): string {
  return `佣金比例：${profit.rates?.["佣金%"] ?? "待确认"}%（${profit.commission_source || "站点默认"}）`;
}
export function editableRequirements(
  values: Requirements,
  mode: RequirementMode = "sourcing"
): Requirements {
  const aliases: Record<string, string> = {
    dimension_limit: "尺寸范围",
    weight_limit: "重量范围",
    cost_range: "产品成本范围（含物流费）",
    profit_requirement: "利润控制",
    目标国家: "country",
    建议售价: "sale_price"
  };
  const excluded = new Set([
    ...Object.keys(aliases),
    ...requirementNoteKeys,
    "first_quantity",
    "产品sku",
    "产品SKU",
    "主SKU图片",
    "子SKU图片",
    "产品图片",
    "产品名称"
  ]);
  const result: Requirements = {
    [requirementNoteLabel(mode)]: requirementNote(values),
    ...Object.fromEntries(
      Object.entries(values).filter(([key]) => !excluded.has(key))
    )
  };
  for (const [alias, label] of Object.entries(aliases)) {
    if (!(label in result) && alias in values) result[label] = values[alias];
  }
  if (!("预计首批采购量" in result) && values.first_quantity != null)
    result["预计首批采购量"] = String(values.first_quantity);
  return result;
}
export const requirementName = (key: string) =>
  ({
    country: "目标国家",
    sale_price: "站点售价",
    shipping_mode: "运输方式",
    "头程单价（元/kg）": "头程单价（元/kg，选填）",
    "佣金比例%": "佣金比例（%，选填，填15代表15%）",
    selection_date: "选品时间"
  })[key] || key;
export function importRowAvailable(
  row: Pick<ImportRow, "errors" | "duplicate" | "result" | "reference">
) {
  return !row.errors.length && !row.duplicate && !row.result && !row.reference;
}
export const dimensionFields = [
  { key: "product_length_cm", label: "产品长 (cm)", group: "product" },
  { key: "product_width_cm", label: "产品宽 (cm)", group: "product" },
  { key: "product_height_cm", label: "产品高 (cm)", group: "product" },
  { key: "net_weight_g", label: "产品净重 (g)", group: "product" },
  { key: "package_length_cm", label: "包装长 (cm)", group: "package" },
  { key: "package_width_cm", label: "包装宽 (cm)", group: "package" },
  { key: "package_height_cm", label: "包装高 (cm)", group: "package" },
  { key: "gross_weight_g", label: "包装毛重 (g)", group: "package" }
] as const;
export const failureReasons = [
  { value: "cost", label: "成本不符合要求" },
  { value: "size", label: "尺寸不符合要求" },
  { value: "weight", label: "重量不符合要求" },
  { value: "moq", label: "起订量不符合要求" },
  { value: "material", label: "材质不符合要求" },
  { value: "quality", label: "质量不符合要求" },
  { value: "unavailable", label: "无货或无可用供应商" },
  { value: "other", label: "其他原因" }
];
export const writebackLabels: Record<string, string> = {
  not_ready: "待审核后回写",
  running: "回填中",
  pending: "待回写",
  success: "已回写",
  failed: "回写失败",
  conflict: "源数据冲突",
  unmatched: "未匹配源产品",
  not_requested: "未回写",
  skipped: "未回写",
  needs_review: "已撤销，待重新审核"
};
export function statusTone(
  status: string
): "info" | "success" | "warning" | "danger" {
  if (status === "approved") return "success";
  if (["pending_review", "returned", "needs_info"].includes(status))
    return "warning";
  if (status === "rejected" || status === "failed") return "danger";
  return "info";
}
export function displayValue(value: unknown): string {
  if (value == null || value === "") return "未提供";
  return typeof value === "object" ? JSON.stringify(value) : String(value);
}
export interface QueueViewState {
  q: string;
  status: string;
  assignee_id?: number;
  page: number;
  page_size: number;
  display: string;
}
export function candidateMeasurements(candidate: Candidate) {
  return (
    [
      {
        label: "商品",
        prefix: "product",
        weight: "net_weight_g",
        weightLabel: "净重"
      },
      {
        label: "销售包装",
        prefix: "package",
        weight: "gross_weight_g",
        weightLabel: "毛重"
      }
    ] as const
  ).map(row => {
    const values = (["length", "width", "height"] as const).map(
      axis => candidate[`${row.prefix}_${axis}_cm`]
    );
    const weight = candidate[row.weight];
    return {
      label: row.label,
      dimensions: values.every(value => value == null)
        ? "未提供"
        : `${values.map(displayValue).join(" × ")} cm`,
      weight: weight == null ? "未提供" : `${weight} g`,
      weightLabel: row.weightLabel
    };
  });
}
export function returnNotice(task: Pick<TaskDetail, "status" | "events">) {
  const actions =
    task.status === "returned"
      ? ["return", "revoke", "revoke_reject", "withdraw_submission", "resubmit"]
      : task.status === "needs_info"
        ? ["return_to_operator", "withdraw_requirements"]
        : task.status === "rejected"
          ? ["reject"]
          : [];
  return task.events.reduce<TaskDetail["events"][number] | null>(
    (latest, event) =>
      actions.includes(event.action) && (!latest || event.id > latest.id)
        ? event
        : latest,
    null
  );
}
export function cancellationNotice(task: Partial<TaskDetail>) {
  if (task.status !== "cancelled") return null;
  if (task.cancellation) return task.cancellation;
  const event = (task.events || []).reduce<TaskDetail["events"][number] | null>(
    (latest, item) =>
      item.action === "cancel" && (!latest || item.id > latest.id)
        ? item
        : latest,
    null
  );
  return {
    reason: event?.note || "未记录取消原因",
    actor_id: null,
    actor_name: event?.actor_name || null,
    created_at: event?.created_at || ""
  };
}
export function canAssignTask(
  task: Pick<Task, "status" | "can_assign">,
  meta: Pick<Meta, "can_manage">,
  scope: Scope
): boolean {
  return (
    scope === "all" &&
    meta.can_manage &&
    task.can_assign === true &&
    ["pending_assignment", "assigned", "sourcing", "returned"].includes(
      task.status
    )
  );
}
export function requirementSummary(requirements: Requirements): string {
  return requirementNote(requirements) || "未填写采购说明";
}
export function localToday(): string {
  const today = new Date();
  return `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
}
type WorkspaceCapabilities = Pick<
  Meta,
  | "can_import"
  | "can_manage"
  | "can_source"
  | "can_preview_staff"
  | "preview_staff"
>;
export function canUploadInWorkspace(
  path: string,
  meta: Pick<Meta, "can_import"> | null
): boolean {
  return path === "/listing/sourcing" && meta?.can_import === true;
}
export function workspaceViews(
  path: string,
  meta: WorkspaceCapabilities | null
): string[] {
  if (!meta) return [];
  if (path === "/listing/sourcing") {
    return [
      ...(meta.can_import
        ? ["operator", "review", "revision", "registration", "import"]
        : []),
      "reference"
    ];
  }
  return [
    ...(meta.can_manage ? ["manager"] : []),
    ...(meta.can_source ? ["employee", "revision", "references"] : []),
    ...(meta.can_preview_staff === true
      ? (meta.preview_staff || []).map(person => `staff:${person.id}`)
      : []),
    "reference"
  ];
}
export function previewStaff(
  path: string,
  view: string,
  meta: Pick<Meta, "can_preview_staff" | "preview_staff"> | null
) {
  if (path !== "/supply-chain/index" || meta?.can_preview_staff !== true)
    return null;
  return (
    meta.preview_staff?.find(person => view === `staff:${person.id}`) || null
  );
}
// 录入卡在这几个状态就是「等人处理」,列表上必须一眼看得见 ——
// 原来只有点进详情才知道,于是没人点就一直躺着。
const STALLED_REGISTRATION: Record<string, string> = {
  failed: "录入已停 · 待处理",
  blocked: "录入被拦 · 待改资料",
  conflict: "录入冲突 · 待核对",
  verification_required: "录入待核验"
};
export function registrationAlert(status?: string): string {
  return (status && STALLED_REGISTRATION[status]) || "";
}
export function profitText(
  estimate?: {
    country?: string;
    supported: boolean;
    profit: number | null;
    margin: number | null;
    missing: string[];
  } | null
): string {
  // 算不出就直说缺什么 —— 显示成 0 会让运营打回一个其实赚钱的品。
  if (!estimate) return "无数据";
  if (!estimate.supported)
    return estimate.country?.trim()
      ? "暂不支持该目标国家的利润计算"
      : "目标国家未填，无法计算";
  if (estimate.profit === null)
    return `算不出（缺 ${estimate.missing.join("、") || "资料"}）`;
  const margin =
    estimate.margin === null ? "--" : `${(estimate.margin * 100).toFixed(1)}%`;
  return `${estimate.profit} 元/件 · 毛利率 ${margin}`;
}
export function lingxingLabel(status?: string): string {
  return (
    { uploaded: "已上传领星", not_uploaded: "未上传领星" }[status] ||
    "领星状态待核验"
  );
}
export function approvalTrendDays(month: string, today: string): string[] {
  if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(month) || month > today.slice(0, 7))
    return [];
  const [year, number] = month.split("-").map(Number);
  const last =
    month === today.slice(0, 7)
      ? Number(today.slice(8, 10))
      : new Date(year, number, 0).getDate();
  return Array.from(
    { length: Math.min(7, last) },
    (_, i) => `${month}-${String(Math.max(1, last - 6) + i).padStart(2, "0")}`
  );
}
export function filterPerformanceDetails<
  T extends { user_id: number; approved_at: string; revoked_at: string | null }
>(rows: T[], userId: number | null, day: string, includeRevoked: boolean): T[] {
  return rows.filter(
    row =>
      (userId === null || row.user_id === userId) &&
      (!day || row.approved_at.slice(0, 10) === day) &&
      (includeRevoked || !row.revoked_at)
  );
}
export function sourceLabel(state?: string): string {
  return (
    {
      matched: "已匹配",
      unmatched: "未匹配本地商品资料",
      unavailable: "源数据暂不可用"
    }[state] || "未确认匹配状态"
  );
}
export function safeExternalUrl(value?: string): string {
  if (!value) return "";
  try {
    const url = new URL(value);
    return ["https:", "http:"].includes(url.protocol) &&
      !url.username &&
      !url.password
      ? url.href
      : "";
  } catch {
    return "";
  }
}
const present = (value: unknown) =>
  value !== undefined && value !== null && value !== "";
export function validateCandidate(
  candidate: Candidate,
  complete: boolean,
  operatorWorkflow = false,
  procurementComponent = false
): Record<string, string> {
  const errors: Record<string, string> = {};
  const bundle = Boolean(candidate.components?.length);
  for (const key of ["product_price", "purchase_freight"] as const) {
    const value = candidate[key];
    if ((operatorWorkflow && complete) || present(value)) {
      if (
        typeof value !== "number" ||
        !Number.isFinite(value) ||
        value > 10000000 ||
        (key === "product_price" ? value <= 0 : value < 0)
      )
        errors[key] =
          key === "product_price"
            ? "请填写大于0的商品单价"
            : "请填写每件物流费，无物流费填0";
    }
  }
  for (const field of [
    "supplier_name",
    "platform",
    "url",
    "sku_spec",
    "currency",
    "measure_source"
  ] as const) {
    if (
      complete &&
      !(bundle && ["supplier_name", "platform", "url"].includes(field)) &&
      !(operatorWorkflow && ["currency", "measure_source"].includes(field)) &&
      !candidate[field]?.trim()
    )
      errors[field] = "请填写此项";
  }
  if (candidate.url && !safeExternalUrl(candidate.url))
    errors.url = "请输入完整的 HTTP / HTTPS 链接";
  if (
    candidate.currency &&
    !["CNY", "GBP", "EUR", "USD", "CAD", "AUD"].includes(candidate.currency)
  )
    errors.currency = "请选择受支持的币种";
  const measures = dimensionFields.filter(
    field =>
      !procurementComponent && (!operatorWorkflow || field.group === "product")
  );
  for (const field of [
    "price",
    "moq",
    ...measures.map(item => item.key)
  ] as const) {
    const value = candidate[field];
    if (
      !(bundle && field === "moq") &&
      (complete || present(value)) &&
      !(typeof value === "number" && Number.isFinite(value) && value > 0)
    )
      errors[field] = "请输入大于 0 的有限数值";
  }
  if (present(candidate.moq) && !Number.isInteger(candidate.moq))
    errors.moq = "起订量必须为正整数";
  if (
    ((complete && !operatorWorkflow) || present(candidate.lead_days)) &&
    !(Number.isInteger(candidate.lead_days) && candidate.lead_days >= 0)
  )
    errors.lead_days = "交期必须为不小于 0 的整数";
  if (
    !operatorWorkflow &&
    candidate.net_weight_g > 0 &&
    candidate.gross_weight_g > 0 &&
    candidate.gross_weight_g < candidate.net_weight_g
  )
    errors.gross_weight_g = "包装毛重不能小于产品净重";
  if (complete && !operatorWorkflow && !candidate.evidence_asset_ids?.length)
    errors.evidence_asset_ids = "请至少关联一份报价或测量凭证";
  for (const [key, max] of Object.entries({
    price: 10000000,
    moq: 10000000,
    lead_days: 3650,
    ...Object.fromEntries(
      measures.map(field => [
        field.key,
        field.key.endsWith("_g") ? 100000000 : 10000
      ])
    )
  })) {
    if (candidate[key] > max) errors[key] = `不能超过 ${max}`;
  }
  for (const [key, max] of Object.entries({
    supplier_name: 200,
    platform: 60,
    url: 2000,
    sku_spec: 1000,
    measure_source: 200,
    notes: 5000
  })) {
    if (candidate[key]?.length > max) errors[key] = `不能超过 ${max} 字`;
  }
  if (candidate.evidence_asset_ids?.length > 10)
    errors.evidence_asset_ids = "每个候选最多关联10份凭证";
  if (candidate.photo_asset_ids?.length > 6)
    errors.photo_asset_ids = "每个候选最多关联6张实拍图";
  if (bundle) {
    if (!operatorWorkflow || candidate.currency !== "CNY")
      errors.components = "组合采购仅支持寻源流程及人民币CNY";
    if (
      candidate.components.length > 50 ||
      (complete && candidate.components.length < 2)
    )
      errors.components = "请填写2—50个采购子品";
    candidate.components.forEach((part, index) => {
      const prefix = `components.${index}.`;
      for (const [key, max] of Object.entries({
        product_name: 300,
        supplier_name: 200,
        platform: 60,
        url: 2000,
        sku_spec: 1000
      })) {
        if ((complete && !part[key]?.trim()) || part[key]?.length > max)
          errors[prefix + key] = `请填写完整资料，最多${max}字`;
      }
      if (part.url && !safeExternalUrl(part.url))
        errors[prefix + "url"] = "请输入完整的HTTP/HTTPS链接";
      for (const [key, max] of Object.entries({
        quantity: 999999,
        product_price: 10000000,
        moq: 10000000
      })) {
        const value = part[key];
        if (
          (complete || present(value)) &&
          !(
            typeof value === "number" &&
            Number.isFinite(value) &&
            value > 0 &&
            value <= max
          )
        )
          errors[prefix + key] = "请输入有效的正数";
        if (
          ["quantity", "moq"].includes(key) &&
          present(value) &&
          !Number.isInteger(value)
        )
          errors[prefix + key] = "请输入正整数";
      }
      if (
        present(part.lead_days) &&
        !(
          Number.isInteger(part.lead_days) &&
          part.lead_days >= 0 &&
          part.lead_days <= 3650
        )
      )
        errors[prefix + "lead_days"] = "交期须为0—3650的整数";
    });
  }
  return errors;
}
export function componentTotals(candidate: Candidate): Candidate {
  if (!candidate.components?.length) return candidate;
  const known = candidate.components.every(
    p =>
      Number.isFinite(p.product_price) &&
      p.product_price > 0 &&
      Number.isInteger(p.quantity) &&
      p.quantity > 0
  );
  const product_price = known
    ? Math.round(
        candidate.components.reduce(
          (sum, p) => sum + p.product_price * p.quantity,
          0
        ) * 10000
      ) / 10000
    : null;
  return {
    ...candidate,
    product_price,
    price:
      product_price == null || candidate.purchase_freight == null
        ? null
        : Math.round((product_price + candidate.purchase_freight) * 10000) /
          10000
  };
}
export function candidateInput(candidate: Candidate): Candidate {
  const keys = [
    "id",
    "supplier_name",
    "platform",
    "url",
    "sku_spec",
    "price",
    "currency",
    "product_price",
    "purchase_freight",
    "moq",
    "lead_days",
    ...dimensionFields.map(field => field.key),
    "measure_source",
    "notes"
  ];
  return {
    ...Object.fromEntries(
      keys
        .filter(key => candidate[key] !== undefined)
        .map(key => [key, candidate[key]])
    ),
    evidence_asset_ids: [...(candidate.evidence_asset_ids || [])],
    photo_asset_ids: [...(candidate.photo_asset_ids || [])],
    ...(candidate.components?.length
      ? { components: candidate.components.map(p => ({ ...p })) }
      : {})
  };
}
export function validateSubmission(
  outcome: string,
  candidate: Candidate | null,
  code: string,
  reason: string,
  operatorWorkflow = false
): string {
  if (outcome === "not_found")
    return !failureReasons.some(item => item.value === code) || !reason.trim()
      ? "请选择失败分类并填写寻源经过与原因"
      : "";
  if (outcome !== "found" || !candidate?.id) return "请选择已保存的候选供应商";
  return Object.keys(validateCandidate(candidate, true, operatorWorkflow))
    .length
    ? operatorWorkflow
      ? "候选资料不完整，请补齐供应商名称、平台、采购链接、采购商品规格、商品单价、采购物流费、起订量、产品长宽高及产品净重"
      : "候选资料不完整，请补齐报价、产品与包装尺寸重量及凭证"
    : "";
}
export function selectedImportRows(
  rows: Pick<ImportRow, "row_number" | "errors" | "duplicate" | "result">[],
  selection: number[]
): number[] {
  const valid = new Set(
    rows.filter(importRowAvailable).map(row => row.row_number)
  );
  return [...new Set(selection)].filter(id => valid.has(id));
}
export function jingpuSelectedRows(
  rows: ImportRow[],
  selection: number[]
): number[] {
  const selected = new Set(selectedImportRows(rows, selection));
  for (const row of rows.filter(r => selected.has(r.row_number))) {
    for (const part of String(row.requirements["组合明细"] || "").split(";")) {
      const sku = part.split("*")[0];
      const child = rows.find(
        r => skuKey(r.sku) === skuKey(sku) && importRowAvailable(r)
      );
      if (child) selected.add(child.row_number);
    }
  }
  return [...selected];
}
export function taskActions(
  task: Partial<TaskDetail>,
  meta: Partial<Meta>,
  readOnly = false
) {
  const active = [
    "pending_assignment",
    "assigned",
    "sourcing",
    "pending_review",
    "returned",
    "needs_info"
  ].includes(task.status);
  const owner = task.requester_id === meta.user_id;
  const actions = {
    edit: !!task.can_edit_requirements && owner,
    resubmit:
      !!task.can_edit_requirements && owner && task.status === "needs_info",
    withdrawRequirements: task.can_withdraw_requirements === true,
    withdrawSubmission: task.can_withdraw_submission === true,
    assign: !!meta.can_manage && !!task.can_assign,
    start: !!meta.can_source && !!task.can_source && task.status === "assigned",
    source:
      !!meta.can_source &&
      !!task.can_source &&
      ["assigned", "sourcing", "returned"].includes(task.status),
    review:
      (task.workflow_version === 2
        ? owner && !!meta.can_import
        : !!meta.can_manage) &&
      !!task.can_review &&
      task.status === "pending_review",
    returnToOperator:
      !!meta.can_manage && active && task.status !== "needs_info",
    cancel: active && task.can_cancel === true,
    revoke:
      (task.workflow_version === 3
        ? owner && !!meta.can_import
        : !!meta.can_manage) &&
      !!task.can_revoke &&
      ["approved", "rejected"].includes(task.status),
    writeback:
      !!meta.can_manage &&
      task.status === "approved" &&
      (task.can_retry_writeback !== undefined
        ? task.can_retry_writeback === true
        : !["success", "running"].includes(task.writeback_status))
  };
  if (readOnly || task.read_only) {
    for (const key of Object.keys(actions) as (keyof typeof actions)[])
      actions[key] = false;
  }
  return actions;
}
export function validateWorkbook(file: { name: string; size: number }): string {
  if (!/\.xlsx$/i.test(file.name)) return "仅支持 .xlsx 工作簿";
  if (!file.size) return "文件为空";
  return file.size > 20 * 1024 * 1024 ? "工作簿不能超过 20MB" : "";
}
export function isWorkbookDrag(transfer: Pick<DataTransfer, "types"> | null) {
  return !!transfer && Array.from(transfer.types).includes("Files");
}
export function validateWorkbookSelection(
  files: readonly { name: string; size: number }[]
): string {
  if (!files.length) return "请拖入单个 .xlsx 文件，不支持文件夹";
  if (files.length !== 1) return "一次只能上传一个工作簿";
  return validateWorkbook(files[0]);
}
export function validateEvidence(file: {
  name: string;
  size: number;
  type: string;
}): string {
  if (
    !/\.(png|jpe?g|webp|pdf)$/i.test(file.name) ||
    !["image/png", "image/jpeg", "image/webp", "application/pdf"].includes(
      file.type
    )
  )
    return "仅支持 PNG、JPG、WEBP 图片或 PDF";
  if (!file.size) return "文件为空";
  return file.size > 5 * 1024 * 1024 ? "单份凭证不能超过 5MB" : "";
}
export function validateEvidenceQuota(
  files: { size: number }[],
  assets: { size: number; is_historical?: boolean }[]
): string {
  const drafts = assets.filter(asset => !asset.is_historical);
  return files.length + drafts.length > 10 ||
    [...files, ...drafts].reduce((sum, file) => sum + file.size, 0) >
      30 * 1024 * 1024
    ? "当前轮次最多10份新增凭证，合计不超过30MB"
    : "";
}
export function errorMessage(error: unknown): string {
  const e = error as {
    response?: { status?: number; data?: { detail?: unknown } };
    code?: string;
  };
  const status = e?.response?.status;
  if (status === 409)
    return "记录已发生变更或操作冲突，请刷新后核对再提交。未自动重试。";
  if (status === 401) return "登录已过期，请重新登录";
  if (status === 403) return "没有此操作权限，或该任务已不在你的处理范围";
  if (status === 404) return "记录或服务暂不可用，请刷新确认";
  if (status === 413) return "文件超过服务端允许的大小";
  const detail = e?.response?.data?.detail;
  if (
    status === 503 &&
    detail &&
    typeof detail === "object" &&
    "code" in detail &&
    detail.code === "supply_chain_schema_pending"
  )
    return "供应链数据库尚未完成初始化或升级，请联系管理员核对088、098号迁移后刷新";
  if (status >= 400 && status < 500) {
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail))
      return detail
        .map(
          item =>
            `${item.loc?.slice(1).join(".") || "输入"}: ${item.msg || "格式错误"}`
        )
        .join("；");
    if (
      detail &&
      typeof detail === "object" &&
      "message" in detail &&
      typeof detail.message === "string"
    )
      return detail.message;
  }
  return "请求未完成，请检查网络或稍后刷新。提交结果未知时，请先核对记录，不要重复提交。";
}
export class RequestGate {
  private controller: AbortController | null = null;
  begin() {
    this.cancel();
    const controller = new AbortController();
    this.controller = controller;
    return {
      signal: controller.signal,
      current: () =>
        this.controller === controller && !controller.signal.aborted
    };
  }
  cancel() {
    this.controller?.abort();
    this.controller = null;
  }
}
export class BlobSlot {
  private url = "";
  private api: Pick<typeof URL, "createObjectURL" | "revokeObjectURL">;
  constructor(
    api: Pick<typeof URL, "createObjectURL" | "revokeObjectURL"> = URL
  ) {
    this.api = api;
  }
  replace(blob: Blob) {
    this.clear();
    this.url = this.api.createObjectURL(blob);
    return this.url;
  }
  clear() {
    if (this.url) this.api.revokeObjectURL(this.url);
    this.url = "";
  }
}
