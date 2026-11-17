import { http } from "@/utils/http";

export type ApprovalSource =
  | "tracking"
  | "merchandising"
  | "restock"
  | "stock_check";

export interface ApprovalOperator {
  user_id: number;
  department_id: string;
  department_name: string;
  direct_allowed: boolean;
}
export interface ApprovalSettings {
  version: number;
  enabled: boolean;
  enabled_sources: ApprovalSource[];
  direct_exports_enabled: boolean;
  approval_name: string;
  approval_code: string;
  operators: ApprovalOperator[];
  users: {
    id: number;
    name: string;
    active: boolean;
    department: string;
    departments: { id: number; name: string }[];
  }[];
  updated_at: string | null;
  updated_by: string | null;
}
export interface ApprovalSettingsInput {
  version: number;
  enabled: boolean;
  enabled_sources: ApprovalSource[];
  direct_exports_enabled: boolean;
  operators: Omit<ApprovalOperator, "department_name">[];
}
const base = "/api/shipping-approval/admin";
export const getApprovalSettings = () =>
  http.request<ApprovalSettings>("get", `${base}/settings`);
export const saveApprovalSettings = (data: ApprovalSettingsInput) =>
  http.request<ApprovalSettings>("put", `${base}/settings`, {
    data,
    timeout: 180000
  });
export const getApprovalDepartments = (userId: number) =>
  http.request<{ id: string; name: string }[]>(
    "get",
    `${base}/operators/${userId}/departments`,
    { timeout: 90000 }
  );
