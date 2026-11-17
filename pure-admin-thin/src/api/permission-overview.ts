import { http } from "@/utils/http";

// ========== 类型 ==========

export interface UserOverviewRow {
  id: number;
  username: string;
  full_name: string;
  role_code: string | null;
  dept_names: string[];
  store_count: number;
  alias_count: number;
  is_dept_head: boolean;
  is_active: boolean;
}

export interface DeptInfo {
  id: number;
  name: string;
  is_head_here: boolean;
}

export interface StoreInfo {
  id: number;
  name: string;
  platform: string | null;
  region: string | null;
}

export interface HeadExtension {
  extra_member_count: number;
  extra_store_count: number;
}

export interface VisibleResourceRef {
  id: number;
  name: string;
  /** "admin" / "dept_acl" / "user_acl" */
  via: string;
}

export interface UserBasic {
  id: number;
  username: string;
  full_name: string;
  role_code: string | null;
  is_active: boolean;
}

export interface UserOverviewDetail {
  user: UserBasic;
  departments: DeptInfo[];
  stores: StoreInfo[];
  aliases: string[];
  head_of_depts: DeptInfo[];
  head_extension: HeadExtension;
  visible_menus: string[];
  visible_tools: VisibleResourceRef[];
}

// ========== API ==========

export const listUserOverview = () =>
  http.request<UserOverviewRow[]>(
    "get",
    "/api/admin/permission-overview/users"
  );

export const getUserOverview = (id: number) =>
  http.request<UserOverviewDetail>(
    "get",
    `/api/admin/permission-overview/users/${id}`
  );
