import { http } from "@/utils/http";

export interface EmployeeAccount {
  id: number;
  owner_user_id: number;
  owner_name: string;
  name: string;
  login_url?: string | null;
  username: string;
  notes?: string | null;
  sort: number;
  created_at: string;
  updated_at: string;
}

export interface EmployeeAccountCreate {
  owner_user_id: number;
  name: string;
  login_url?: string | null;
  username: string;
  password: string;
  notes?: string | null;
  sort?: number;
}

export type EmployeeAccountUpdate = Partial<
  Omit<EmployeeAccountCreate, "owner_user_id">
>;

// 账号分发页专用的「候选归属人」最小列表 — 走 account_admin 权限,
// 不去借通用 /api/users(那个要 admin_center,会让只有 account_admin
// 权限的同事 403,详见 TECH_DEBT §6.5 ACL 分散)。
export interface OwnerCandidate {
  id: number;
  username: string;
  full_name: string;
  is_active: boolean;
  department: { id: number; name: string } | null;
}

export const adminListOwnerCandidates = () =>
  http.request<OwnerCandidate[]>("get", "/api/admin/employee-accounts/owners");

// 员工自助
export const fetchMyAccounts = () =>
  http.request<EmployeeAccount[]>("get", "/api/my-accounts");

export const revealMyAccountPassword = (id: number) =>
  http.request<{ password: string }>("post", `/api/my-accounts/${id}/reveal`);

export const adminRevealAccountPassword = (id: number) =>
  http.request<{ password: string }>(
    "post",
    `/api/admin/employee-accounts/${id}/reveal`
  );

// 管理员侧
export interface AdminAccountQuery {
  owner_user_id?: number;
  keyword?: string;
}

export const adminListAccounts = (params: AdminAccountQuery = {}) =>
  http.request<EmployeeAccount[]>("get", "/api/admin/employee-accounts", {
    params
  });

export const adminCreateAccount = (data: EmployeeAccountCreate) =>
  http.request<EmployeeAccount>("post", "/api/admin/employee-accounts", {
    data
  });

export const adminUpdateAccount = (id: number, data: EmployeeAccountUpdate) =>
  http.request<EmployeeAccount>("put", `/api/admin/employee-accounts/${id}`, {
    data
  });

export const adminDeleteAccount = (id: number) =>
  http.request<{ success: boolean }>(
    "delete",
    `/api/admin/employee-accounts/${id}`
  );

// 批量分发(同一份账号 → N 个员工)
export interface EmployeeAccountBulkCreate {
  owner_user_ids: number[];
  name: string;
  login_url?: string | null;
  username: string;
  password: string;
  notes?: string | null;
  sort?: number;
}

export const adminBulkCreateAccounts = (data: EmployeeAccountBulkCreate) =>
  http.request<{ created: number; ids: number[] }>(
    "post",
    "/api/admin/employee-accounts/bulk",
    { data }
  );

// 批量删除
export const adminBulkDeleteAccounts = (ids: number[]) =>
  http.request<{ deleted: number }>(
    "post",
    "/api/admin/employee-accounts/bulk-delete",
    { data: { ids } }
  );
