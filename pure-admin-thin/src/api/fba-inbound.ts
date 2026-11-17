import { http } from "@/utils/http";
import type { InvoiceRun } from "./fba-invoice";

const BASE = "/api/fba-inbound";

export type FbaPlanItem = {
  sku: string;
  name: string;
  msku: string;
  fnsku: string;
  plannedQuantity: number;
  actualQuantity: number;
};

export type FbaPlanBox = {
  number: number;
  lengthCm: number;
  widthCm: number;
  heightCm: number;
  weightKg: number;
  contents: { msku: string; quantity: number }[];
};

export type FbaPlanPreview = {
  shopName: string;
  serviceOrder: string;
  shipDate: string;
  sourceShipDate: string | null;
  logisticsChannel: string;
  transportKind: "AIR" | "TRUCK" | "SEA";
  totalActualQuantity: number;
  boxCount: number;
  totalWeightKg: number;
  fingerprint: string;
  warnings: string[];
  items: FbaPlanItem[];
  boxes: FbaPlanBox[];
};

export type FbaAddress = {
  id: number;
  source: "amazon" | "lingxing" | "manual";
  aliasName: string;
  senderName: string;
  countryCode: string;
  province: string;
  city: string;
  region: string;
  streetDetail1: string;
  streetDetail2: string;
  zipCode: string;
  phone: string;
  isDefault: boolean;
  display: string;
  /** 提交前就能看出来的毛病(如国家代码和省市对不上);空数组 = 没看出问题 */
  issues?: string[];
};

/** 一个待确认的 Amazon 方案(规划阶段的产物,确认前完全免费可放弃) */
export type FbaProposal = {
  inbound_plan_id: string;
  packing_option_id: string;
  placement_option_id: string;
  placement_fee_total: string;
  expected_arrival_date: string;
  shipments: {
    shipment_id: string;
    destination_warehouse: string | null;
    transportation_option_id: string;
    carrier_name: string | null;
    delivery_window_option_id: string | null;
    delivery_window_start: string | null;
    delivery_window_end: string | null;
  }[];
};

export type FbaRunStatus =
  | "PLANNING"
  | "AWAITING_CONFIRMATION"
  | "CONFIRMING"
  | "COMPLETED"
  | "FAILED";

/** 服务端持久化的一条运行日志(mwkj `fba_shipment_run_event`,2026-09-14) */
export type FbaRunEvent = {
  id: number;
  kind: "info" | "done" | "warn" | "error";
  text: string;
  /** "YYYY-MM-DD HH:mm:ss",老行可能为 null */
  at: string | null;
};

export type FbaRun = {
  id: number;
  automationJob?: {
    jobId: string;
    status: string;
    locked: boolean;
    canTakeover?: boolean;
    step?: string | null;
    errorMessage?: string | null;
  };
  shopName: string;
  serviceOrder: string;
  status: FbaRunStatus;
  step: string | null;
  /** FAILED 里区分「操作人自己放弃」和「真的失败了」 */
  isAbandoned: boolean;
  /** 管理员拿运营的审批代建时是管理员的门户账号(记录仍归运营);运营自己建的为 null */
  createdByAdmin?: string | null;
  errorMessage: string | null;
  attemptCount: number;
  inboundPlanId: string | null;
  supersededInboundPlanIds: string[];
  shipmentConfirmationIds: string[];
  destinationWarehouseIds: string[];
  expectedArrivalDate: string | null;
  shipDate: string | null;
  transportKind: string | null;
  totalActualQuantity: number | null;
  boxCount: number | null;
  serialNumber: string | null;
  /** 服务商发票联动:建单时勾没勾「同时做发票」/ 选的哪家 / 计划表原件存没存 */
  invoiceWanted: boolean;
  invoiceVendor: string | null;
  hasPlanFile: boolean;
  /** 放弃 / 失败后能不能原样再来一次(计划表原件和上次的地址选择都还在) */
  canReplan?: boolean;
  /** 联动生成的最新一份发票;没排过是 null */
  invoice: InvoiceRun | null;
  proposal: FbaProposal | null;
  labelCount: number;
  createdAt: string | null;
  updatedAt: string | null;
  completedAt: string | null;
  /** 持久化运行日志,只有 GET /runs/{id} 详情带;列表项没有 */
  events?: FbaRunEvent[];
};

export type FbaPreviewResponse = {
  plan: FbaPlanPreview;
  /** 这票货之前建过没有 —— 有值就说明指纹撞上了自己的一条记录 */
  existingRun: FbaRun | null;
  /** 按发货计划表文件名猜的发票服务商,只给下拉填默认值 */
  guessedInvoiceVendor: string | null;
};

export type FbaApproval = {
  serialNumber: string;
  approvalName: string | null;
  status: string | null;
  deliveryStore: string | null;
  deliveryCountry: string | null;
  deliveryDate: string | null;
  transportMode: string | null;
};

/** 上传发货计划表；服务商缺失时按审批编号读取评论。**不碰 Amazon** —— 发货地址另外调 listAddresses,
 * 否则解析结果会被 Amazon 那个几秒的历史计划查询拖着一起等(原实现也是分开的)。 */
export const previewPlan = (file: File, serialNumber = "") => {
  const data = new FormData();
  data.append("file", file, file.name);
  data.append("serialNumber", serialNumber);
  return http.request<FbaPreviewResponse>("post", `${BASE}/preview`, {
    data,
    headers: { "Content-Type": "multipart/form-data" },
    timeout: 120000
  });
};

/** 建单并在后台开始规划。规划不产生费用,可以放弃。 */
export const createRun = (params: {
  file: File;
  addressSource: string;
  addressId: number;
  serialNumber?: string;
  /** 同时生成服务商发票(箱标发到审批后自动做,做完贴回同一张审批) */
  generateInvoice: boolean;
  invoiceVendor?: string;
}) => {
  const data = new FormData();
  data.append("file", params.file, params.file.name);
  data.append("addressSource", params.addressSource);
  data.append("addressId", String(params.addressId));
  if (params.serialNumber) data.append("serialNumber", params.serialNumber);
  data.append("generateInvoice", params.generateInvoice ? "true" : "false");
  if (params.invoiceVendor) data.append("invoiceVendor", params.invoiceVendor);
  return http.request<{
    runId: number;
    status: FbaRunStatus;
    abandonedInboundPlanId: string | null;
    note: string;
  }>("post", `${BASE}/runs`, {
    data,
    headers: { "Content-Type": "multipart/form-data" },
    timeout: 120000
  });
};

/** 建货件前先替 Amazon 检一遍商品资料:哪些 SKU 没填包装后的尺寸 / 重量 */
export type FbaCatalogIssue = {
  msku: string;
  asin: string;
  name: string;
  missingDimensions: boolean;
  missingWeight: boolean;
  /** 「包装尺寸 / 包装重量」这样的短语,直接显示 */
  what: string;
};

export type FbaCatalogCheck = {
  shopName: string;
  skuCount: number;
  /** false = 这次没查成(接口报错),别显示成「都没问题」 */
  checked: boolean;
  issues: FbaCatalogIssue[];
  skipped: number;
  note: string;
};

/** 只读,不建任何东西;要几秒,所以和 previewPlan 分开调。 */
export const checkCatalog = (file: File, serialNumber = "") => {
  const data = new FormData();
  data.append("file", file);
  data.append("serialNumber", serialNumber);
  return http.request<FbaCatalogCheck>("post", `${BASE}/catalog-check`, {
    data,
    headers: { "Content-Type": "multipart/form-data" },
    timeout: 120000
  });
};

export const listRuns = (limit = 20) =>
  http.request<{ items: FbaRun[] }>("get", `${BASE}/runs`, {
    params: { limit }
  });

export const getRun = (runId: number) =>
  http.request<FbaRun>("get", `${BASE}/runs/${runId}`);

/** ⚠️ 真的花钱、不可逆。调用方必须先让人看过 proposal。 */
export const confirmRun = (runId: number, expectedAttempt: number) =>
  http.request<{
    ok: boolean;
    runId: number;
    status: FbaRunStatus;
    note: string;
  }>("post", `${BASE}/runs/${runId}/confirm`, { params: { expectedAttempt } });

export const abandonRun = (runId: number, expectedAttempt: number) =>
  http.request<{ ok: boolean; runId: number; note: string }>(
    "post",
    `${BASE}/runs/${runId}/abandon`,
    { params: { expectedAttempt } }
  );

/** 用上次那份计划表和上次选的地址,原样再向 Amazon 要一次方案。不花钱。 */
export const replanRun = (runId: number) =>
  http.request<{
    ok: boolean;
    runId: number;
    status: string;
    abandonedInboundPlanId: string | null;
    note: string;
  }>("post", `${BASE}/runs/${runId}/replan`);

export const listApprovals = (params?: {
  limit?: number;
  onlyLive?: boolean;
  keyword?: string;
}) =>
  http.request<{ items: FbaApproval[] }>("get", `${BASE}/approvals`, {
    params
  });

/** 某店铺的可选发货地址。
 * 展示走 24h 缓存(键是 seller_id);`refresh: true` 跳过缓存直接重拉。
 * source: live / cache / stale-cache —— stale-cache 表示 Amazon 拉失败、用的是旧快照。 */
export const listAddresses = (shopName: string, refresh = false) =>
  http.request<{
    items: FbaAddress[];
    warnings: string[];
    source: "live" | "cache" | "stale-cache";
    refreshedAt: string | null;
  }>("get", `${BASE}/addresses`, {
    params: { shopName, refresh },
    timeout: 90000
  });

export type ManualAddressInput = {
  shopName: string;
  aliasName: string;
  senderName: string;
  countryCode: string;
  province: string;
  city: string;
  region: string;
  streetDetail1: string;
  streetDetail2: string;
  zipCode: string;
  phone: string;
  isDefault: boolean;
};

/** 新增手工发货地址。手工地址簿是按店铺共享的,不按人隔离。 */
export const createManualAddress = (body: ManualAddressInput) =>
  http.request<FbaAddress>("post", `${BASE}/addresses`, { data: body });

export type FbaCommentInfo = {
  serialNumber: string;
  approvalStatus: string | null;
  approvalIsLive: boolean;
  deliveryStore: string | null;
  /** 审批上的店铺和发货计划对不对得上 —— 只提示,不拦 */
  storeMatches: boolean;
  text: string;
  attachmentName: string;
  pdfBytes: number;
  /** 同一份箱标已经贴过了,不会重复发 */
  alreadyPosted: boolean;
  postedAt: string | null;
  commentId: string | null;
  posted: boolean;
  note: string | null;
  /** 箱标评论发出后联动排进去的发票;没勾 / 排不上是 null */
  invoice: InvoiceRun | null;
  invoiceNote?: string;
};

/** 看看会往审批里发什么,不真发。归属、状态、附件都在这一步校验。 */
export const previewFeishuComment = (
  runId: number,
  serialNumber: string,
  allowFinished = false
) =>
  http.request<FbaCommentInfo>(
    "post",
    `${BASE}/runs/${runId}/feishu-comment/preview`,
    {
      data: { serialNumber, allowFinished }
    }
  );

/** 把箱标贴到飞书发货审批(只能贴自己发起的)。 */
export const sendFeishuComment = (
  runId: number,
  serialNumber: string,
  allowFinished: boolean,
  expectedAttempt: number,
  invoiceOnly = false
) =>
  http.request<FbaCommentInfo>("post", `${BASE}/runs/${runId}/feishu-comment`, {
    data: { serialNumber, allowFinished, expectedAttempt, invoiceOnly },
    timeout: 120000
  });

export const listFeishuComments = (runId: number) =>
  http.request<{
    items: { serialNumber: string; commentId: string; postedAt: string }[];
  }>("get", `${BASE}/runs/${runId}/feishu-comment`, { params: { currentOnly: true } });

/** 箱标下载走带鉴权的端点(不是公开的 /static),所以要拿 blob 再存。 */
export const downloadLabel = (runId: number, index: number) =>
  http.request<Blob>("get", `${BASE}/runs/${runId}/labels/${index}`, {
    responseType: "blob"
  } as any);

export const listRunHistory = (params: { page: number; pageSize: number; keyword: string }) =>
  http.request<{ items: FbaRun[]; total: number; page: number; pageSize: number }>("get", `${BASE}/history`, { params });
