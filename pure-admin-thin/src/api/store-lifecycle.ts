import { http } from "@/utils/http";

const base = "/api/store-lifecycle";
export type PortalFormFlow = "SHOP_APPLICATION" | "SHOP_DISABLE" | "PAYMENT";
export interface PortalApprovalField {
  id: string;
  name: string;
  type: string;
  required: boolean;
  description?: string;
  options?: { value: string; text: string }[];
  children?: PortalApprovalField[];
  currency?: string;
  scale?: number;
  source_field?: string;
  amount_field?: string;
  multiple?: boolean;
  max_length?: number;
}
export interface ApprovalPerson {
  id: number;
  name: string;
}
export interface PortalApprovalSchema {
  fields: PortalApprovalField[];
  departments: { id: string; name: string }[];
  actor: ApprovalPerson;
  enabled: boolean;
  reason?: string;
  definition_hash: string;
  approver_nodes?: {
    id: string;
    name: string;
    multiple: boolean;
    required: boolean;
  }[];
}
export interface PortalApprovalReceipt {
  status: string;
  request_id: string;
  instance_code?: string;
  message?: string;
}
export const getPortalApprovalSchema = (type: PortalFormFlow) =>
  http.request<PortalApprovalSchema>(
    "get",
    `${base}/approval-forms/${type}/schema`
  );
export const getPortalPaymentEntry = () =>
  http.request<PortalApprovalSchema>(
    "get",
    `${base}/approval-forms/PAYMENT/entry`
  );
export const previewPortalPayment = (payload: object) =>
  http.request<{
    approver_nodes: PortalApprovalSchema["approver_nodes"];
    total_amount: string;
    currency: string;
  }>("post", `${base}/approval-forms/PAYMENT/preview`, { data: payload });
export const getApprovalPeople = (q: string) =>
  http.request<{ items: ApprovalPerson[] }>(
    "get",
    `${base}/approval-form-people`,
    { params: { q } }
  );
export const sendPortalApproval = (
  type: PortalFormFlow,
  payload: object,
  files: File[]
) => {
  const body = new FormData();
  body.append("payload", JSON.stringify(payload));
  files.forEach(file => body.append("files", file, file.name));
  return http.request<PortalApprovalReceipt>(
    "post",
    `${base}/approval-forms/${type}/submit`,
    { data: body, headers: { "Content-Type": undefined }, timeout: 120000 }
  );
};
export const getPortalApprovalReceipt = (id: string) =>
  http.request<PortalApprovalReceipt>(
    "get",
    `${base}/approval-form-submissions/${encodeURIComponent(id)}`
  );
export type ApprovalFlow =
  | "SHOP_APPLICATION"
  | "SHOP_DISABLE"
  | "EXPENSE"
  | "PAYMENT";
export interface StoreApprovalForm {
  type: ApprovalFlow;
  name: string;
  definition_id: string;
}
export interface MyStoreApproval {
  instance_code: string;
  serial: string;
  status: string;
  started_at?: string | null;
  approval_name?: string;
}
export interface ApprovalDetailTarget {
  flow: ApprovalFlow;
  code: string;
  shopId?: string;
}
export interface StoreApprovalDetail {
  flow_type: ApprovalFlow;
  approval_name?: string;
  archive_id?: string | null;
  instance_code: string;
  status: string;
  source_started_at?: string | null;
  source_finished_at?: string | null;
  synced_at?: string | null;
  source_quality?: string | null;
  sync_error_message?: string | null;
  attachment_sync_status?: string | null;
  attachment_error?: string | null;
  attachments?: Pick<Attachment, "id" | "name" | "mime" | "size">[];
  fields: { label: string; value: string }[];
  nodes: { name: string; status: string }[];
  payment_rows?: PaymentApprovalRow[];
}
export const getStoreApprovalForms = () =>
  http.request<{ items: StoreApprovalForm[] }>("get", `${base}/approval-forms`);
export const getMyStoreApprovals = (flow: ApprovalFlow, page_token?: string) =>
  http.request<{ items: MyStoreApproval[]; next: string | null }>(
    "get",
    `${base}/approval-forms/${flow}/mine`,
    { params: { page_token } }
  );
export const getStoreApprovalDetail = ({
  flow,
  code,
  shopId
}: ApprovalDetailTarget) =>
  http.request<StoreApprovalDetail>(
    "get",
    `${base}/approval-forms/${flow}/instances/${encodeURIComponent(code)}`,
    { params: { shop_id: shopId } }
  );
export interface TopupRule {
  portal_id: number;
  native_id: string;
  name: string;
}
export interface TopupPolicy {
  version: number;
  director_user_id: number | null;
  departments: TopupRule[];
  teams: {
    id: number;
    parent_id: number | null;
    name: string;
    heads: string[];
  }[];
  people: { id: number; name: string }[];
}
export interface FeishuDeptOption {
  native_id: string;
  parent_id: string | null;
  name: string;
}
export const getTopupPolicy = () =>
  http.request<TopupPolicy>("get", `${base}/topup-policy`);
export const saveTopupPolicy = (data: {
  version: number;
  director_user_id: number | null;
  departments: { portal_id: number; native_id: string }[];
}) => http.request<TopupPolicy>("put", `${base}/topup-policy`, { data });
export const getTopupDepartments = (page_token?: string) =>
  http.request<{ items: FeishuDeptOption[]; next: string | null }>(
    "get",
    `${base}/topup-policy/directory`,
    {
      params: page_token ? { page_token } : {}
    }
  );
export interface SourceRefreshJob {
  id: string;
  status: string;
  first?: string;
  last?: string;
  finished_at?: string | null;
  result?: Record<string, unknown>;
}
export const requestSourceRefresh = (
  id: string,
  data: {
    source:
      | "summary"
      | "sales"
      | "sp_ads"
      | "sb_ads"
      | "sd_ads"
      | "events"
      | "details"
      | "operating_expenses"
      | "listing_catalog"
      | "inventory_history"
      | "listing_history";
    first?: string;
    last?: string;
  }
) =>
  http.request<SourceRefreshJob>("post", `${base}/shops/${id}/refresh`, {
    data
  });
export const getSourceRefresh = (id: string) =>
  http.request<SourceRefreshJob>("get", `${base}/refresh-jobs/${id}`);
export type DetailDomain =
  | "listing_catalog"
  | "listing_history"
  | "inventory_history"
  | "fba_inventory"
  | "local_inventory"
  | "balance"
  | "operating_expenses";
export interface StoreDetails {
  domain: DetailDomain;
  snapshot: {
    source: string;
    scope: string;
    quality: string;
    error_code?: string;
    summary: Record<
      string,
      DataValue & {
        amounts?: {
          currency: string | null;
          components: Record<string, string | null>;
        }[];
        component_labels?: Record<string, string>;
        missing_days?: string[];
        coverage_periods?: {
          from: string;
          to: string;
          status: "OBSERVED" | "NO_DATA" | "ERROR";
          synced_at?: string | null;
          attempted_at?: string;
          error_code?: string | null;
        }[];
      }
    >;
    record_count: number;
    source_as_of?: string;
    synced_at?: string;
    period_from?: string;
    period_to?: string;
  } | null;
  items: Record<string, unknown>[];
  trend?: {
    date: string;
    available: number | null;
    in_transit: number | null;
    unsellable: number | null;
  }[];
  total: number;
  page: number;
  size: number;
}
export const getStoreDetails = (
  id: string,
  domain: DetailDomain,
  page = 1,
  period?: { from: string; to: string },
  q?: string
) =>
  http.request<StoreDetails>("get", `${base}/shops/${id}/details/${domain}`, {
    params: { page, size: 30, ...period, ...(q ? { q } : {}) }
  });
export interface CoveragePreview {
  domain: "sales" | "sp_ads" | "sb_ads" | "sd_ads";
  from: string;
  to: string;
  fingerprint: string;
  expected_days: number;
  cached_days: number;
  timezone: string | null;
  currency: string | null;
  can_verify: boolean;
  notice: string;
  days: {
    date: string;
    metrics: Record<string, string | number | null>;
    currency: string | null;
    quality: string;
    coverage_status: string;
    synced_at: string | null;
    source: string;
  }[];
  reviews: {
    id: string;
    first: string;
    last: string;
    batch_reference: string;
    reason: string;
    created_at: string;
    evidence: string[];
  }[];
}
export const getCoverage = (id: string, params: object) =>
  http.request<CoveragePreview>("get", `${base}/shops/${id}/coverage`, {
    params
  });
export const verifyCoverage = (id: string, data: object) =>
  http.request<object>("post", `${base}/shops/${id}/coverage/verify`, { data });
export const refreshApprovalLink = (id: string, linkId: string) =>
  http.request<object>(
    "post",
    `${base}/shops/${id}/approval-links/${linkId}/refresh`
  );
export interface PageResult<T> {
  items: T[];
  total: number;
  page: number;
  size: number;
  capabilities?: Capabilities;
}
export interface Capabilities {
  manage?: boolean;
  finance?: boolean;
  ads?: boolean;
  configure?: boolean;
  record?: boolean;
  can_view_authorized?: boolean;
  can_edit?: boolean;
  can_verify?: boolean;
  can_submit?: boolean;
  can_recover?: boolean;
  can_resubmit?: boolean;
  can_manage?: boolean;
  can_register?: boolean;
  reason?: string | null;
}
export interface DataValue {
  value: number | string | null;
  quality: string;
  source?: string | null;
  source_as_of?: string | null;
  synced_at?: string | null;
  reason?: string | null;
  error_code?: string | null;
  unit?: string | null;
}
export interface Shop {
  id: string;
  name: string;
  monitored?: boolean;
  marketplace: string | null;
  marketplace_label?: string;
  currency?: string | null;
  owner_name?: string | null;
  owner_id?: number | null;
  stage: string;
  owner_user_id?: number | null;
  account_status: string;
  sync_status: string;
  erp_authorization?: DataValue;
  portal_store_status?: string | null;
  version: number;
  portal_store_id?: number | null;
  sid?: string | null;
  seller_id?: string | null;
  marketplace_id?: string | null;
  new_shop_confirmed?: boolean;
  site_timezone?: string | null;
  timezone?: string | null;
  region?: string;
  nurture_start_date?: string | null;
  first_shipment_date?: string | null;
  updated_at?: string | null;
  summary?: Record<string, DataValue>;
  snapshot?: Record<string, DataValue>;
  identity?: {
    portal_store_id?: number | null;
    business_row_id?: number | null;
    seller_id?: string | null;
    marketplace_id?: string | null;
  };
  nurture?: {
    new_shop_confirmed: boolean;
    start_date: string | null;
    first_shipment_date: string | null;
    rules_enabled: boolean;
    rule_version?: string | null;
  };
  events?: LifecycleEvent[];
  benefits?: Benefit[];
  stop_items?: {
    id: string;
    kind: string;
    title?: string;
    name?: string;
    status: string;
    owner_user_id?: number;
    due_date?: string;
    note?: string;
  }[];
  todos?: {
    key?: string;
    id?: string;
    type?: string;
    kind?: string;
    title?: string;
    name?: string;
    reason?: string;
    action?: string;
    due_date?: string;
  }[];
  capabilities?: Capabilities;
}
export interface ShopList extends PageResult<Shop> {
  summary?: Record<string, number>;
  capabilities?: Capabilities;
  quality?: { status?: string; reason?: string };
}
export interface LifecycleEvent {
  id: string;
  profile_id?: string;
  type: string;
  occurred_at?: string | null;
  occurred_date?: string | null;
  recorded_at?: string | null;
  observed_at?: string | null;
  date_precision?: string;
  source_date?: string | null;
  date_aligned?: boolean;
  source_timezone?: string | null;
  evidence_status?: string;
  quantity?: number | string | null;
  unit?: string | null;
  source?: string | null;
  source_event_id?: string | null;
  payload?: Record<string, unknown>;
  evidence?: string[];
  corrects_id?: string | null;
  corrections?: LifecycleEvent[];
  actor_name?: string | null;
}
export interface EventInput {
  action: string;
  version: number;
  client_request_id: string;
  occurred_at?: string | null;
  occurred_date?: string | null;
  payload: Record<string, unknown>;
  evidence: unknown[];
  preview_token?: string;
}
export interface EventPreview {
  preview_token: string;
  affected_dates?: string[];
  target_stage?: string;
  reason?: string;
  expires_at?: string;
}
export const listShops = (params: object = {}) =>
  http.request<ShopList>("get", `${base}/shops`, { params });
export const getShop = (id: string) =>
  http.request<Shop>("get", `${base}/shops/${id}`);
export const setShopMonitoring = (
  id: string,
  version: number,
  monitored: boolean
) =>
  http.request<{ id: string; version: number; monitored: boolean }>(
    "post",
    `${base}/shops/${id}/monitoring`,
    { data: { version, monitored } }
  );
export const createShop = (data: object) =>
  http.request<Shop>("post", `${base}/shops`, { data });
export const previewBulkConnect = () =>
  http.request<{
    stores: { id: number; name: string }[];
    needs_review: string[];
    preview: string;
  }>("get", `${base}/bulk-connect`);
export interface IdentityReconciliation {
  matched: number;
  deferred: number;
  needs_review: { id: string; name: string; reason: string }[];
}
export const reconcileStoreIdentities = () =>
  http.request<IdentityReconciliation>(
    "post",
    `${base}/identity-reconciliation`
  );
export const connectExistingStores = (preview: string, store_ids: number[]) =>
  http.request<{ created: number } & Partial<IdentityReconciliation>>(
    "post",
    `${base}/bulk-connect`,
    { data: { preview, store_ids } }
  );
export const getLifecycleCapabilities = () =>
  http.request<{ capabilities: Capabilities }>("get", `${base}/capabilities`);
export const getStoreCandidates = (q = "") =>
  http.request<{
    items: {
      id: number;
      name: string;
      region: string;
      marketplace_label?: string;
      owner_user_id?: number;
      status: string;
    }[];
  }>("get", `${base}/store-candidates`, { params: { q, size: 50 } });
export const getOwnerCandidates = (shop?: string) =>
  http.request<{ items: { id: number; name: string }[] }>(
    "get",
    shop ? `${base}/shops/${shop}/owner-candidates` : `${base}/owner-candidates`
  );
export const getShopEvents = (id: string, params: object = {}) =>
  http.request<{
    items: LifecycleEvent[];
    next_cursor?: string | null;
    total?: number;
  }>(
    "get",
    `${base}/shops/${id}/events`,
    { params }
  );
export const previewShopEvent = (id: string, data: EventInput) =>
  http.request<EventPreview>("post", `${base}/shops/${id}/events/preview`, {
    data
  });
export const saveShopEvent = (id: string, data: EventInput) =>
  http.request<{ event: LifecycleEvent; profile: Shop }>(
    "post",
    `${base}/shops/${id}/events`,
    { data }
  );
export interface StopApprovalRows {
  instance_code: string;
  platform: string;
  rows: { row_number: number; site_text: string; selection_token: string }[];
  expires_in: number;
}
export interface PaymentApprovalRow {
  row_number: number;
  site_text: string;
  purpose: string;
  amount: string;
  currency: string;
}
export interface PaymentApprovalPreview {
  instance_code: string;
  rows: PaymentApprovalRow[];
  selection_token: string;
  expires_in: number;
}
export const previewPaymentApproval = (id: string, instanceCode: string) =>
  http.request<PaymentApprovalPreview>(
    "post",
    `${base}/shops/${id}/approval-links/payment-rows`,
    { data: { instance_code: instanceCode } }
  );
export const previewStopApprovalRows = (id: string, instanceCode: string) =>
  http.request<StopApprovalRows>(
    "post",
    `${base}/shops/${id}/approval-links/stop-rows`,
    {
      data: { instance_code: instanceCode }
    }
  );
export const linkShopApproval = (
  id: string,
  data: {
    instance_code: string;
    flow_type: string;
    allocation_note: string;
    selection_token?: string;
  }
) =>
  http.request<object>("post", `${base}/shops/${id}/approval-links`, { data });
export const getApprovalLinks = (id: string) =>
  http.request<{
    items: {
      id: string;
      instance_code: string;
      flow_type: ApprovalFlow;
      status: string;
      allocation_note: string;
      payment_rows?: PaymentApprovalRow[];
      selected_row?: {
        row_number: number;
        site_text: string;
        platform: string;
        source_fingerprint: string;
      } | null;
      synced_at: string;
      source_quality?: string;
      source_started_at?: string;
      source_finished_at?: string;
      source_updated_at?: string;
      last_polled_at?: string;
      sync_error_message?: string;
      approval_url?: string;
    }[];
  }>("get", `${base}/shops/${id}/approval-links`);
export interface PaymentHistoryRow {
  expense_id?: string | null;
  instance_code: string;
  row_number: number;
  link_id: string | null;
  can_refresh: boolean;
  sync_warning: string | null;
  shop_id: string | null;
  shop_name: string;
  group_name: string | null;
  purpose: string;
  amount: string | null;
  currency: string | null;
  status: string;
  reverted: boolean | null;
  included: boolean;
  exclusion_reason: string | null;
  serial: string;
  source: string;
  started_ms: number | null;
  synced_at: string | null;
}
export interface PaymentHistoryItem {
  instance_code: string;
  serial: string;
  status: string;
  reverted: boolean | null;
  started_ms: number | null;
  synced_at: string | null;
  source: string;
  rows: PaymentHistoryRow[];
}
export interface PaymentHistoryList extends PageResult<PaymentHistoryItem> {
  totals: {
    currency: string | null;
    status: string;
    reverted: boolean | null;
    amount: string | null;
    row_count: number;
  }[];
  scope: "authorized" | "own_verified" | "own_or_managed_history";
  history_ready: boolean;
  own_archive_linked?: boolean | null;
  coverage_note: string;
  sync_state?: {
    approval_code: string;
    last_attempt_ms: number | null;
    last_success_ms: number | null;
    cooldown_until_ms: number | null;
    error_code: string | null;
    pending_count: number;
    retry_count: number;
  }[];
  coverage?: {
    approval_code: string;
    requested_from_ms: number;
    cutoff_ms: number;
    listed_count: number;
    fetched_count: number;
    finished_at: string | null;
  }[];
}
export const getPaymentHistory = (params: object) =>
  http.request<PaymentHistoryList>("get", `${base}/payment-history`, {
    params
  });
export const getPaymentHistoryDetail = (code: string, shop?: string) =>
  http.request<{ instance_code: string; rows: PaymentHistoryRow[] }>(
    "get",
    `${base}/payment-history/${encodeURIComponent(code)}`,
    { params: { shop } }
  );
export const getTopupHistory = (params: object) =>
  http.request<PaymentHistoryList>("get", `${base}/topup-history`, { params });
export const getTopupHistoryDetail = (code: string, shop?: string) =>
  http.request<{ instance_code: string; rows: PaymentHistoryRow[] }>(
    "get",
    `${base}/topup-history/${encodeURIComponent(code)}`,
    { params: { shop } }
  );
export interface NurtureEvidence {
  source_event_ref?: string | null;
  is_parent?: boolean | null;
  first_creation?: boolean | null;
  id?: string;
  sku?: string;
  seller_sku?: string;
  source?: string;
  occurred_at?: string;
  occurred_date?: string;
  reason?: string;
  status?: string;
  verified_by?: string;
}
export interface NurtureDay {
  id: string;
  date: string;
  status: string;
  target: number | null;
  verified_count: number | null;
  version: number;
  evidence: NurtureEvidence[];
  owner_name?: string;
  rule_version?: string;
  verified_by?: string;
  verified_at?: string;
  capabilities?: Capabilities;
}
export interface NurtureResult {
  source_candidates?: {
    items: (LifecycleEvent & {
      business_date: string | null;
      date_assignment: "BEIJING_DATE" | "DATE_NEEDS_CONFIRMATION";
      next_action:
        | "REGISTER_LISTING_EVIDENCE"
        | "VERIFY_DISPATCH"
        | "CONFIRM_FIRST_SHIPMENT";
    })[];
    next_cursor: string | null;
  };
  items: NurtureDay[];
  rules_enabled: boolean;
  rule_version?: string;
  reason?: string;
  timezone?: string;
  today?: string;
  summary?: { completed: number; denominator: number; pending: number };
  capabilities?: Capabilities;
}
export const getNurtureDays = (params: object) =>
  http.request<NurtureResult>("get", `${base}/nurture-days`, { params });
export const addNurtureEvidence = (id: string, data: object) =>
  http.request<NurtureDay>("post", `${base}/nurture-days/${id}/evidence`, {
    data
  });
export const verifyNurtureDay = (id: string, data: object) =>
  http.request<NurtureDay>("post", `${base}/nurture-days/${id}/verify`, {
    data
  });
export const previewNurtureVerification = (id: string, data: object) =>
  http.request<EventPreview>(
    "post",
    `${base}/nurture-days/${id}/verify/preview`,
    { data }
  );
export interface Benefit {
  id: string;
  name: string;
  scope: string;
  qualification: string;
  usage_status?: string;
  policy_key?: string;
  policy_source?: string;
  policy_version?: string;
  value_kind?: string;
  currency?: string;
  amount?: string | null;
  used?: string | null;
  remaining?: string | null;
  starts_on?: string | null;
  start_basis?: string | null;
  claim_deadline?: string | null;
  use_deadline?: string | null;
  verified_at?: string | null;
  verified_by?: string | number | null;
  version: number;
  evidence?: string[];
  capabilities?: Capabilities;
  shared_details_available?: boolean;
  profile_ids?: string[];
  seller_id?: string;
}
export const getBenefits = (shop: string, page = 1) =>
  http.request<PageResult<Benefit>>("get", `${base}/benefits`, {
    params: { shop, page, size: 20 }
  });
export const saveBenefit = (data: object) =>
  http.request<Benefit>("post", `${base}/benefits`, { data });
export const verifyBenefit = (id: string, data: object) =>
  http.request<Benefit>("post", `${base}/benefits/${id}/verify`, { data });

export interface ExpenseCategory {
  id: string;
  label: string;
  enabled: boolean;
  draft_allowed: boolean;
  reason?: string;
  currencies: string[];
  required_attachments: boolean | number;
  version: number;
  fields: {
    key: string;
    label: string;
    type?: string;
    required?: boolean;
    options?: { label: string; value: string }[];
    max_length?: number;
  }[];
}
export interface Attachment {
  id: string;
  name: string;
  size: number;
  mime: string;
}
export interface Expense {
  approver_name?: string | null;
  id: string;
  shop_id: string;
  shop_name: string;
  category: string;
  category_label: string;
  amount: string;
  currency: string;
  reason: string;
  extended_fields: Record<string, unknown>;
  applicant_id: number;
  applicant_name: string;
  version: number;
  submit_status: string;
  approval_status: string;
  instance_code?: string | null;
  approval_url?: string | null;
  attachments: Attachment[];
  next_action?: string;
  capabilities: Capabilities;
  created_at: string;
  updated_at: string;
  previous_id?: string | null;
  last_error?: string | null;
  request_uuid?: string;
  source_updated_at?: string | null;
  synced_at?: string | null;
}
export interface ExpenseInput {
  client_request_id?: string;
  shop: string;
  category: string;
  amount: string;
  currency: string;
  reason: string;
  extended_fields: Record<string, unknown>;
  version?: number;
}
export interface ExpensePreview {
  approver_name?: string | null;
  expense: Expense;
  preview_token: string;
  expires_at: string;
  flow_name: string;
  applicant_name: string;
  department_name: string;
}
export const getExpenseCategories = (shop: string) =>
  http.request<{ items: ExpenseCategory[]; capabilities: Capabilities }>(
    "get",
    `${base}/expense-categories`,
    { params: { shop } }
  );
export interface ExpenseTotal {
  currency: string;
  request_count: number;
  requested_amount: string;
  approved_amount: string;
  pending_amount: string;
  unconfirmed_amount: string;
}
export interface ExpenseList extends PageResult<Expense> {
  totals: ExpenseTotal[];
}
export const listExpenses = (params: object) =>
  http.request<ExpenseList>("get", `${base}/expenses`, { params });
export const getExpense = (id: string) =>
  http.request<Expense>("get", `${base}/expenses/${id}`);
export const createExpense = (data: ExpenseInput) =>
  http.request<Expense>("post", `${base}/expenses`, { data });
export const editExpense = (id: string, data: ExpenseInput) =>
  http.request<Expense>("patch", `${base}/expenses/${id}`, { data });
export const deleteExpense = (id: string, version: number) =>
  http.request<void>("delete", `${base}/expenses/${id}`, {
    params: { version }
  });
export const previewExpense = (id: string, version: number) =>
  http.request<ExpensePreview>("post", `${base}/expenses/${id}/preview`, {
    data: { version }
  });
export const submitExpense = (
  id: string,
  version: number,
  preview_token: string
) =>
  http.request<Expense>("post", `${base}/expenses/${id}/submit`, {
    data: { version, preview_token, confirmed: true },
    timeout: 35000
  });
export const recoverExpense = (id: string) =>
  http.request<Expense>("post", `${base}/expenses/${id}/recover`, {
    data: {},
    timeout: 35000
  });
export const resubmitExpense = (id: string, reason: string) =>
  http.request<Expense>("post", `${base}/expenses/${id}/resubmit-draft`, {
    data: { reason }
  });
export const uploadExpenseAttachment = (
  id: string,
  version: number,
  file: File
) => {
  const data = new FormData();
  data.append("file", file);
  data.append("version", String(version));
  return http.request<Expense>("post", `${base}/expenses/${id}/attachments`, {
    data,
    headers: { "Content-Type": undefined },
    timeout: 60000
  });
};
export const removeExpenseAttachment = (
  id: string,
  attachment: string,
  version: number
) =>
  http.request<Expense>(
    "delete",
    `${base}/expenses/${id}/attachments/${attachment}`,
    { params: { version } }
  );
export const downloadAttachment = (id: string) =>
  http.request<Blob>("get", `${base}/attachments/${id}/download`, {
    responseType: "blob"
  });
export const uploadRecordAttachment = (
  object_type: string,
  object_id: string,
  version: number,
  file: File
) => {
  const data = new FormData();
  for (const [key, value] of Object.entries({
    object_type,
    object_id,
    version
  }))
    data.append(key, String(value));
  data.append("file", file);
  return http.request<Attachment>("post", `${base}/attachments`, {
    data,
    headers: { "Content-Type": undefined },
    timeout: 60000
  });
};

export type AdScope = "SP_PRODUCT" | "SB_CAMPAIGN" | "SD_CAMPAIGN";
export interface OperatingSource {
  source?: string;
  covered_from?: string | null;
  covered_to?: string | null;
  latest_data_date?: string | null;
  source_as_of?: string | null;
  synced_at?: string | null;
  date_basis?: string;
  timezone?: string;
  timezone_status?: string;
  coverage_status?: string;
  maturity_status?: string;
  currency?: string | null;
  attribution_window_days?: number | null;
  ad_type?: string;
  excluded_ad_types?: string[];
  scope?: string;
}
export interface DomainQuality {
  quality: string;
  coverage_status: string;
  valid_days?: number;
  reason?: string;
}
export interface AdvertisingPoint extends DomainQuality {
  cost: string | null;
  attributed_sales: string | null;
  orders: number | null;
  units: number | null;
  impressions: number | null;
  clicks: number | null;
  acos: string | null;
  roas: string | null;
  currency?: string | null;
  scope?: AdScope;
  attribution_window_days?: number | null;
}
export interface OperatingPoint {
  date: string;
  through: string;
  expected_days: number;
  sales: DomainQuality & {
    units: number | null;
    revenue: string | null;
    currency?: string | null;
  };
  sp_ads: AdvertisingPoint | null;
  ads: AdvertisingPoint | null;
  listings: DomainQuality & {
    verified_new: number | null;
    historical_candidates: number | null;
    first_observed: number | null;
  };
  shipments: DomainQuality & {
    verified_batches: number | null;
    verified_units: number | null;
  };
}
export interface OperatingSeries {
  shop_id: string;
  site_timezone: string | null;
  closed_through: string | null;
  date_warning?: string;
  from: string;
  to: string;
  granularity: "day" | "week";
  ad_scope: AdScope;
  available_ad_scopes: AdScope[];
  permissions: { ads: boolean };
  points: OperatingPoint[];
  sources: {
    sales: OperatingSource;
    sp_ads: OperatingSource | null;
    ads: OperatingSource | null;
  };
  unavailable_domains: Record<string, string>;
}
export interface OperatingEvents {
  items: LifecycleEvent[];
  next_cursor: string | null;
  candidates: LifecycleEvent[];
  candidates_has_more?: boolean;
}
export interface ComparisonSide {
  from: string;
  to: string;
  expected_days: number;
  valid_days: number;
  missing_dates: string[];
  sum: number | string | null;
  daily_average: number | string | null;
  currency?: string | null;
}
export interface ComparisonMetric {
  before: ComparisonSide;
  after: ComparisonSide;
  delta: number | string | null;
  change_rate: string | null;
  delta_pp?: string | null;
  comparison_status: string;
  reasons: string[];
}
export interface EventComparison {
  shop_id: string;
  event: LifecycleEvent;
  event_date: string;
  window_days: number;
  ad_scope: AdScope;
  metrics: Record<string, ComparisonMetric>;
  other_events: LifecycleEvent[];
  unaccounted_factors: string[];
  permissions: { ads: boolean };
}
export const getOperatingSeries = (id: string, params: object = {}) =>
  http.request<OperatingSeries>("get", `${base}/shops/${id}/operating-series`, {
    params,
    timeout: 30000
  });
export const getOperatingEvents = (id: string, params: object = {}) =>
  http.request<OperatingEvents>("get", `${base}/shops/${id}/operating-events`, {
    params
  });
export const getOperatingEvent = (id: string, event: string) =>
  http.request<LifecycleEvent>(
    "get",
    `${base}/shops/${id}/operating-events/${event}`
  );
export const getEventComparison = (
  id: string,
  event_id: string,
  window_days: number,
  ad_scope: AdScope = "SP_PRODUCT"
) =>
  http.request<EventComparison>("get", `${base}/shops/${id}/event-comparison`, {
    params: { event_id, window_days, ad_scope },
    timeout: 30000
  });
