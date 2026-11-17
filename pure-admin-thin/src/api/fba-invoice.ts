import { http } from "@/utils/http";

const BASE = "/api/fba-invoice";

export type InvoiceVendor = {
  key: string;
  display: string;
  /** 这家的模板要不要往表里嵌产品图 */
  hasImages: boolean;
  /** 模板文件在 R 盘上读不读得到 —— false 时页面上置灰,别让人点完才发现 */
  templateOk: boolean;
  note: string | null;
};

export type InvoiceStatus = "QUEUED" | "RUNNING" | "DONE" | "FAILED" | "WAITING_DATA";

export type InvoiceRun = {
  id: number;
  automationJob?: { jobId: string; status: string; locked: boolean; canTakeover?: boolean; errorMessage?: string | null };
  /** 由 FBA 补货入库联动生成时挂着那一票的 run id;独立页生成的是 null */
  runId: number | null;
  /** 没填审批号时是 null —— 这条记录只出文件、不贴飞书 */
  serialNumber: string | null;
  /** 页面靠它把「重发到审批」置灰 */
  hasApproval: boolean;
  vendor: string;
  vendorDisplay: string;
  shopName: string;
  fbaCode: string | null;
  department: string;
  country: string;
  status: InvoiceStatus;
  step: string | null;
  attemptCount: number;
  fileName: string | null;
  fileBytes: number | null;
  /** 生成完还得人工补的格子数 —— 0 才是真的做完了 */
  missingImages: number | null;
  missingHs: number | null;
  errorMessage: string | null;
  /** 生成好了但没贴回审批(状态仍是 DONE,errorMessage 里是原因)。页面上要单独标出来 */
  commentFailed: boolean;
  triggeredBy: string | null;
  /** 管理员替运营做的时是管理员的门户账号(记录仍归运营);运营自己做的为 null */
  createdByAdmin?: string | null;
  createdAt: string | null;
  updatedAt: string | null;
  completedAt: string | null;
};

export type InvoicePreview = {
  plan: {
    shopName: string;
    serviceOrder: string;
    logisticsChannel: string;
    boxCount: number;
    totalActualQuantity: number;
    skuCount: number;
    fingerprint: string;
    warnings: string[];
  };
  /** 没填审批号时整块是 null:只出文件,不贴飞书 */
  approval: {
    serialNumber: string;
    instanceCode: string | null;
    isLive: boolean;
    deliveryCountry: string | null;
  } | null;
  /** 认不出来时是 null,做发票前要人工指定 */
  department: string | null;
  /** 没审批时按店铺名后缀推(DEMO-E795-UK → 英国);推不出来是 null,要人工指定 */
  country: string | null;
  /** 海关编码汇总表里能对上多少行;两个列表是具体缺的 SKU */
  customs: {
    /** 这次真的查了海关表。部门 / 国家没定下来时是 false —— 那时 0 是「没查」不是「对不上」 */
    checked: boolean;
    source?: "nas" | "feishu";
    total: number;
    withHs: number;
    withImage: number;
    /** 海关表里查不到的 SKU —— 发票上 HS 那格会留空 */
    missingHs: string[];
    /** 查到了但没图的 SKU(查不到的不重复列在这里) */
    missingImage: string[];
  };
  /** 按表内渠道 → 文件名 → 审批评论识别的默认服务商，未识别是 null */
  guessedVendor: string | null;
  /** 审批能对上的 FBA 货件号,新的在前;一张审批拆成两票时有两个。没审批就是空 */
  fbaCodes: string[];
  /** 计划表 N3 的渠道名。八稳模板的 D1 是下拉,`listed=false` 表示生成后要手选;null = 没法查 */
  channel: { raw: string; bawen: { value: string; listed: boolean | null } };
  note: string | null;
};

/** 填了审批编号就带出它的 FBA 货件号,不用等「读取并检查」。查不到是空列表。 */
export const lookupFbaCodes = (serialNumber: string) =>
  http.request<{ serialNumber: string; fbaCodes: string[] }>(
    "get",
    `${BASE}/approvals/${encodeURIComponent(serialNumber)}/fba-codes`
  );

export const listVendors = () =>
  http.request<{ items: InvoiceVendor[] }>("get", `${BASE}/vendors`);

/** 先看这票能不能做出完整的发票:缺多少 HS 编码、缺多少图。**不建记录、不生成文件**。
 *
 * `serialNumber` 选填:不填就是「只出文件」,这时部门必填、国家按店铺名后缀推。 */
export const previewInvoice = (params: {
  file: File;
  serialNumber?: string;
  department?: string;
  country?: string;
}) => {
  const data = new FormData();
  data.append("file", params.file, params.file.name);
  data.append("serialNumber", params.serialNumber ?? "");
  if (params.department) data.append("department", params.department);
  if (params.country) data.append("country", params.country);
  return http.request<InvoicePreview>("post", `${BASE}/preview`, {
    data,
    headers: { "Content-Type": "multipart/form-data" },
    timeout: 120000
  });
};

/** 排一份发票并在后台生成。同一张审批 + 同一服务商 + 同一份计划表 = 同一条记录。 */
export const createInvoice = (params: {
  file: File;
  /** 选填:不填就只出文件、不贴飞书 */
  serialNumber?: string;
  vendor: string;
  fbaCode?: string;
  department?: string;
  country?: string;
}) => {
  const data = new FormData();
  data.append("file", params.file, params.file.name);
  data.append("serialNumber", params.serialNumber ?? "");
  data.append("vendor", params.vendor);
  if (params.fbaCode) data.append("fbaCode", params.fbaCode);
  if (params.department) data.append("department", params.department);
  if (params.country) data.append("country", params.country);
  return http.request<{ invoice: InvoiceRun; note: string }>(
    "post",
    `${BASE}/runs`,
    {
      data,
      headers: { "Content-Type": "multipart/form-data" },
      timeout: 120000
    }
  );
};

export const listInvoices = (limit = 20) =>
  http.request<{ items: InvoiceRun[] }>("get", `${BASE}/runs`, {
    params: { limit }
  });

export const getInvoice = (invoiceId: number) =>
  http.request<InvoiceRun>("get", `${BASE}/runs/${invoiceId}`);

/** 重做。DONE 和 FAILED 都能重做 —— 发票没有「花过钱不可逆」这回事。 */
export const retryInvoice = (invoiceId: number) =>
  http.request<{ invoice: InvoiceRun; note: string }>(
    "post",
    `${BASE}/runs/${invoiceId}/retry`
  );

/** 下载走带鉴权的端点(不是公开的 /static),所以要拿 blob 再存。 */
export const downloadInvoice = (invoiceId: number) =>
  http.request<Blob>("get", `${BASE}/runs/${invoiceId}/file`, {
    responseType: "blob"
  } as any);

/** 手动(重)发到飞书审批。同一份内容贴过就不重复发,posted=false 即「这次没真发」。 */
export const sendInvoiceComment = (invoiceId: number, allowFinished = false) =>
  http.request<{ posted: boolean; commentId: string | null; note: string }>(
    "post",
    `${BASE}/runs/${invoiceId}/comment`,
    { data: { allowFinished }, timeout: 120000 }
  );

export const listInvoiceHistory = (params: { page: number; pageSize: number; keyword: string }) =>
  http.request<{ items: InvoiceRun[]; total: number; page: number; pageSize: number }>("get", `${BASE}/history`, { params });

export type MaterialIssue = { sku: string; field: string; label: string; reason: string; cell?: string; url?: string };
export type MaterialRequest = {
  id: string;
  status: string;
  attempt: number;
  issues: MaterialIssue[];
  source: { kind?: string; revision?: number; sheet_title?: string; settings_version?: number };
  sourceError?: string;
  notificationState: string;
  notificationError?: string;
  updatedAt: string;
};
export const getInvoiceMaterials = (id: number) =>
  http.request<{ request: MaterialRequest | null }>("get", `${BASE}/runs/${id}/materials`);
export const resumeInvoiceMaterials = (id: number) =>
  http.request<{ invoice: InvoiceRun; note: string }>("post", `${BASE}/runs/${id}/materials/resume`);

export type SheetBinding = { spreadsheet_token: string; sheet_id: string; url: string };
export type SourceData = {
  departments: Record<string, { source: "nas" | "feishu"; countries: Record<string, SheetBinding> }>;
  vat: SheetBinding | null;
  warehouse: SheetBinding | null;
};
export type SourceSettings = { version: number; enabled: boolean; data: SourceData };
export const getInvoiceSources = () => http.request<SourceSettings>("get", `${BASE}/sources`);
export const saveInvoiceSources = (data: SourceData, version: number) =>
  http.request<SourceSettings>("put", `${BASE}/sources`, { data: { data, version } });
export const discoverInvoiceSources = (folderUrl: string) =>
  http.request<{ data: SourceData }>("post", `${BASE}/sources/discover`, { data: { folderUrl }, timeout: 120000 });
