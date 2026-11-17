import { http } from "@/utils/http";

// ========== 类型 ==========
export interface Tool {
  id: number;
  name: string;
  /** newtab 模式的外部 URL */
  url?: string;
  /** iframe 模式关联的嵌入应用 id */
  iframe_app_id?: number | null;
  /** internal 模式的内部 Vue 路由,如 /prompt-gen/index */
  route?: string | null;
  icon?: string;
  category?: string;
  description?: string;
  sort: number;
  pinned_to_menu: boolean;
  /** 三种打开方式:iframe 内嵌 / newtab 新标签外链 / internal 项目内 Vue 页面 */
  open_mode: "iframe" | "newtab" | "internal";
  /** 部门级 ACL — 允许这些部门的所有员工可见 */
  department_ids: number[];
  /** 用户级 ACL — 精确到个人,部门级 ACL 的补充。两表都空 → 仅 admin 可见 */
  user_ids: number[];
}

export interface IframeApp {
  id: number;
  name: string;
  url: string;
  description?: string;
  verified: boolean;
}

export interface MenuItem {
  key: string;
  label: string;
  default_label: string;
  display_label: string;
  /** 管理员自选图标;留空 = 跟随后端路由定义里的默认图标 */
  icon: string;
  sort: number;
  default_sort: number;
  acl_managed: boolean;
  department_ids: number[];
  user_ids: number[];
  parent_key: string | null;
  /** 动态路由 path,用于在侧栏菜单树里反查当前实际生效的图标 */
  route: string | null;
  visibility_mode: "public" | "module" | "inherit" | "restricted";
  surface: "navigation" | "capability";
  grantable: boolean;
  system_condition: string | null;
  permission_notes: string;
  /** 授了父级 key 就自动带上这个子页（兼容期真实行为，权限后台据此分组） */
  covered_by_parent_grant: boolean;
  /** 侧栏实际渲染组（与授权树不同时才有值，例如授权挂 amz、菜单在「运营工作台」） */
  render_group?: string | null;
}

export interface UserLink {
  id: number;
  user_id: number;
  name: string;
  url: string;
  icon?: string;
  sort: number;
}

export type LayoutItemType = "tool" | "user_link" | "menu";

export interface LayoutItem {
  type: LayoutItemType;
  id: number;
  /** type=menu 专用:菜单没有数字 id,用动态路由 path 标识 */
  path?: string;
}

export interface HeroConfig {
  type: "metrics" | "none";
  id?: number | null;
}

export interface HomepageLayout {
  hero: HeroConfig;
  shortcuts: LayoutItem[];
  show_frequent: boolean;
}

export interface PortalBundle {
  tools: Tool[];
  links: UserLink[];
  homepage: HomepageLayout;
}

export type DailyTaskRole = "artwork" | "opening";
interface DailyTaskSection {
  status: "available" | "unavailable";
  message: string;
  route: string;
  has_more: boolean;
}
export interface DailyArtworkTask {
  sku: string;
  title: string;
  image_url: string;
  assigned_at: string | null;
  state: string;
  state_label: string;
  estimated_sets: number | null;
  business_line: string;
  route: string;
}
export interface DailyOpeningProduct {
  sku: string;
  title: string;
  image_url: string;
  created_at: string | null;
  route: string;
}
export interface DailyTasks {
  date: string;
  timezone: "Asia/Shanghai";
  roles: DailyTaskRole[];
  artwork:
    | (DailyTaskSection & {
        total: number | null;
        today_assigned: number | null;
        pending: number | null;
        items: DailyArtworkTask[];
      })
    | null;
  opening:
    | (DailyTaskSection & {
        target: number | null;
        target_status?: "assigned" | "unassigned" | "unavailable";
        source_count: number | null;
        remaining: number | null;
        source_status: string;
        items: DailyOpeningProduct[];
      })
    | null;
}

export const getMyDailyTasks = () =>
  http.request<DailyTasks>(
    "get",
    "/api/portal/me/daily-tasks",
    { timeout: 30000 },
    { skipMenuPermissionStaleRedirect: true }
  );

export interface OpsHomeSummaryTrendItem {
  date: string;
  label: string;
  sales_usd: number;
  profit_cny: number;
  units: number;
}

export interface OpsHomeSummaryAction {
  tone: "danger" | "warning" | "success" | "info";
  tag: string;
  title: string;
  subtitle: string;
  action: string;
}

export interface OpsHomeSummaryActionGroup extends OpsHomeSummaryAction {
  key: "ads" | "restock" | "store" | "opening" | string;
  count: number | null;
  route?: string;
}

export interface OpsHomeSummary {
  enabled: boolean;
  restock?: import("./restock-snapshot").RestockSnapshotMetrics | null;
  reason?: string;
  updated_at?: string;
  scope?: {
    role: "operator" | "leader" | "admin";
    name: string;
    members: string[];
  };
  range?: {
    yesterday: string;
    trend_start: string;
    trend_end: string;
    month_start: string;
  };
  kpis?: {
    yesterday_sales_usd: number;
    yesterday_sales_growth: number | string;
    yesterday_units: number;
    yesterday_units_delta: number;
    month_profit_cny: number;
    month_profit_growth: number | string;
    year_sales_usd: number | null;
    year_sales_yoy: number | string | null;
    year_profit_cny: number | null;
    year_profit_yoy: number | string | null;
    ads_pending_count: number | null;
    high_acos_count: number | null;
    inventory_risk_sku: number;
    restock_snapshot_date?: string;
    restock_pending_sku?: number;
    restock_stockout_risk_sku?: number;
    restock_suggested_total_qty?: number;
    restock_suggested_air_qty?: number;
    restock_suggested_kahang_qty?: number;
    restock_suggested_sea_qty?: number;
    opening_pending_count?: number;
    opening_target_gap?: number;
    opening_diagnostic_count?: number;
  };
  trend?: OpsHomeSummaryTrendItem[];
  action_groups?: OpsHomeSummaryActionGroup[];
  actions?: OpsHomeSummaryAction[];
}

// ========== 聚合 ==========
export const getMyPortal = () =>
  http.request<PortalBundle>("get", "/api/portal/me/portal");

export const getOpsHomeSummary = () =>
  http.request<OpsHomeSummary>(
    "get",
    "/api/portal/ops-home-summary",
    { timeout: 60000 },
    { skipMenuPermissionStaleRedirect: true }
  );

// ========== 工具管理 (管理员) ==========
export const listTools = () => http.request<Tool[]>("get", "/api/portal/tools");
export const createTool = (data: Partial<Tool>) =>
  http.request<Tool>("post", "/api/portal/tools", { data });
export const updateTool = (id: number, data: Partial<Tool>) =>
  http.request<Tool>("put", `/api/portal/tools/${id}`, { data });
export const deleteTool = (id: number) =>
  http.request<{ success: boolean }>("delete", `/api/portal/tools/${id}`);
export const moveTool = (id: number, neighborId: number) =>
  http.request<Tool>("post", `/api/portal/tools/${id}/move`, {
    data: { neighbor_id: neighborId }
  });

// ========== 首页布局 ==========
export const getMyHomepage = () =>
  http.request<HomepageLayout>("get", "/api/portal/me/homepage");

export const saveMyHomepage = (data: HomepageLayout) =>
  http.request<HomepageLayout>("put", "/api/portal/me/homepage", { data });

// ========== 用户自定义链接 ==========
export const listMyLinks = () =>
  http.request<UserLink[]>("get", "/api/portal/me/links");

export const createMyLink = (data: Partial<UserLink>) =>
  http.request<UserLink>("post", "/api/portal/me/links", { data });

export const updateMyLink = (id: number, data: Partial<UserLink>) =>
  http.request<UserLink>("put", `/api/portal/me/links/${id}`, { data });

export const deleteMyLink = (id: number) =>
  http.request<{ success: boolean }>("delete", `/api/portal/me/links/${id}`);

// ========== 嵌入应用 (管理员) ==========
export const listIframeApps = () =>
  http.request<IframeApp[]>("get", "/api/portal/iframe-apps");
export const createIframeApp = (data: Partial<IframeApp>) =>
  http.request<IframeApp>("post", "/api/portal/iframe-apps", { data });
export const updateIframeApp = (id: number, data: Partial<IframeApp>) =>
  http.request<IframeApp>("put", `/api/portal/iframe-apps/${id}`, { data });
export const deleteIframeApp = (id: number) =>
  http.request<{ success: boolean }>("delete", `/api/portal/iframe-apps/${id}`);

// ========== 菜单权限 (管理员) ==========
export const listMenuAcl = () =>
  http.request<MenuItem[]>("get", "/api/portal/menu-acl");
/** 按路由 path 配的菜单图标覆盖(侧栏里没有 menu key 的子页靠它配图标) */
export const listMenuRouteIcons = () =>
  http.request<Record<string, string>>("get", "/api/portal/menu-route-icons");

/** 增量保存;值为空串表示清掉覆盖、回落到默认图标 */
export const saveMenuRouteIcons = (icons: Record<string, string>) =>
  http.request<{ success: boolean }>("put", "/api/portal/menu-route-icons", {
    data: { icons }
  });

export const updateMenuAcl = (
  key: string,
  payload: {
    display_label?: string;
    icon?: string;
    sort?: number;
    department_ids: number[];
    user_ids: number[];
  }
) =>
  http.request<MenuItem>("put", `/api/portal/menu-acl/${key}`, {
    data: payload
  });

// ========== 发布更新公告 (Announcement) ==========
export interface Announcement {
  id: number;
  title: string;
  content: string;
  version?: string | null;
  is_active: boolean;
  publish_at?: string | null; // 定时发布:为空=立即;未来=到点前用户不可见
  created_at?: string | null;
}

// 公告已读/未读详情(管理员侧)
export interface AnnouncementReadUser {
  user_id: number;
  username: string;
  full_name?: string | null;
  read_at?: string | null; // 已读才有
}
export interface AnnouncementReads {
  announcement_id: number;
  total: number;
  read_count: number;
  unread_count: number;
  read: AnnouncementReadUser[];
  unread: AnnouncementReadUser[];
}

// 管理员:增删改查
export const listAnnouncements = () =>
  http.request<Announcement[]>("get", "/api/portal/announcements");
export const createAnnouncement = (data: Partial<Announcement>) =>
  http.request<Announcement>("post", "/api/portal/announcements", { data });
export const uploadAnnouncementImage = (file: File) => {
  const data = new FormData();
  data.append("file", file);
  return http.request<{ name: string; url: string; size: number }>(
    "post",
    "/api/portal/announcements/upload-image",
    { data, headers: { "Content-Type": "multipart/form-data" } }
  );
};
export const updateAnnouncement = (id: number, data: Partial<Announcement>) =>
  http.request<Announcement>("put", `/api/portal/announcements/${id}`, {
    data
  });
export const deleteAnnouncement = (id: number) =>
  http.request<{ success: boolean }>(
    "delete",
    `/api/portal/announcements/${id}`
  );
export const getAnnouncementReads = (id: number) =>
  http.request<AnnouncementReads>(
    "get",
    `/api/portal/announcements/${id}/reads`
  );

// 用户侧:最新一条未读公告(无则返回 null);关闭时标记已读
export const getMyLatestAnnouncement = () =>
  http.request<Announcement | null>("get", "/api/portal/me/announcement");
export const markAnnouncementRead = (id: number) =>
  http.request<{ success: boolean }>(
    "post",
    `/api/portal/me/announcement/${id}/read`
  );

/** 通用 per-user 配置 KV(后端把 value 当不透明 JSON,不解释结构)。
 *  namespace 需匹配 ^[a-z0-9._-]{1,64}$;单条上限 40KB。 */
export const getMySetting = <T = unknown>(namespace: string) =>
  http.request<{ value: T | null }>(
    "get",
    `/api/portal/me/settings/${namespace}`
  );
export const saveMySetting = <T = unknown>(namespace: string, value: T) =>
  http.request<{ value: T }>("put", `/api/portal/me/settings/${namespace}`, {
    data: { value }
  });

/** 手机端底部导航的用户自定义配置(namespace: mobile.nav)。
 *  tabs 存路由 path;渲染时再与当前 ACL 可见菜单取交集,
 *  所以权限被收回后不会残留死入口。 */
export interface MobileNavConfig {
  tabs: string[];
}
