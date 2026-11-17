import { http } from "@/utils/http";

/** 每日单量库存表 —— 后端 `backend/amz_daily_sheet/router.py` 的契约。 */

/** 目录从哪来:填了固定目录 / 查 nas_account 查到 / 查不到 / 同名多条不敢猜 */
export type FolderSource = "override" | "nas_account" | "missing" | "ambiguous";

export interface DailySheetShop {
  id: number;
  /** 完整店铺码,如 DEMO-2E96-UK */
  shop_name: string;
  /** 运营姓名,用来查 nas_account 的个人目录 */
  operator_name: string;
  /** 填了就不查 nas_account。UNC 原样存 */
  folder_override: string | null;
  /** 领星本地仓 wid:澳洲仓 13964,其余 15287 */
  local_wid: string;
  /** 当天最早几点可跑,"HH:MM" 北京时间;null = 随时。CA 站点是 16:30 */
  earliest_run_at: string | null;
  enabled: boolean;
  sort_order: number;
  remark: string | null;
  /** 跑批最终会用的目录;为 null 说明解析不出来,原因见 folder_source */
  resolved_folder: string | null;
  folder_source: FolderSource;
  /** 运营小组。门户不存,每次从业务库 amz_shop_list.Marketing_Team 现查,只读 */
  team: string | null;
  /** local_wid 对应的仓库名,从 cangku 现查,只读 */
  warehouse_name: string | null;
  /** 业务线:"精铺" / "铺货"。按仓库名判定,认不出来是 null。只读 */
  business_line: string | null;
  /** 允许回填哪几列(逗号分隔)。留空 = 全部,即铺货组行为;精铺组只写 FBA 那几列。
   *  🔴 编辑时必须原样带回去 —— 丢了就等于开放全部回填,会把运营的活公式写死 */
  backfill_cols: string | null;
  sheet_name: string | null;
  file_pattern: string | null;
  /** self = 只查本店;pan_eu = 同前缀汇总、排除 -UK(欧盟泛欧仓) */
  sales_scope: string;
  /** 这一天没订单时:true = 整列填 0(铺货组);false = 整个店铺跳过(精铺组) */
  zero_fill: boolean;
}

export type DailySheetShopPayload = Omit<
  DailySheetShop,
  | "id"
  | "resolved_folder"
  | "folder_source"
  | "team"
  | "warehouse_name"
  | "business_line"
>;

export interface DailySheetShopList {
  items: DailySheetShop[];
  /** nas_account 里有个人目录的运营名,给下拉用 */
  operators: string[];
  /** wid → 仓库名。本地仓下拉用,不在前端写死 */
  warehouses: Record<string, string>;
}

export const getDailySheetShops = () =>
  http.request<DailySheetShopList>("get", "/api/amz-daily-sheet/shops");

export const createDailySheetShop = (data: DailySheetShopPayload) =>
  http.request<DailySheetShop>("post", "/api/amz-daily-sheet/shops", { data });

export const updateDailySheetShop = (
  id: number,
  data: DailySheetShopPayload
) =>
  http.request<DailySheetShop>("put", `/api/amz-daily-sheet/shops/${id}`, {
    data
  });

export const deleteDailySheetShop = (id: number) =>
  http.request<void>("delete", `/api/amz-daily-sheet/shops/${id}`);

/** 取数结果概要。一个店铺几百个 ASIN,列表只回条数不回完整 JSON */
export interface DailySheetSnapshot {
  shop_name: string;
  stat_date: string;
  /** ok = 查成了(哪怕 0 单);failed = 没查成。两者绝不能混 */
  status: string;
  error: string | null;
  sales_count: number | null;
  fba_count: number | null;
  grade_count: number | null;
  /** 档位实际用的快照日期;与 stat_date 不同说明当天没数据、回退了 */
  grade_snapshot_date: string | null;
  collected_at: string | null;
}

export interface DailySheetSnapshotList {
  stat_date: string;
  items: DailySheetSnapshot[];
  /** 启用但这天没有任何快照行的店铺 —— 「没跑」,与「跑了但没订单」是两回事 */
  missing: string[];
}

/** 卡在哪一步。只说「失败」没用:取数挂了和表结构变了是两种处理 */
export type RunStage = "collect" | "locate" | "write" | null;

export interface DailySheetRun {
  shop_name: string;
  stat_date: string;
  /** queued / running / paused / ok / failed / skipped */
  status: string;
  stage: RunStage;
  message: string | null;
  source_path: string | null;
  output_path: string | null;
  /** false = 产出只在本地目录,运营的表没动 */
  wrote_back: boolean;
  trigger: string | null;
  duration_ms: number | null;
  timings_ms?: Record<string, number> | null;
  finished_at: string | null;
  /** null = 未发送；pending / sending / sent / failed = 飞书投递状态 */
  feishu_status: "pending" | "sending" | "sent" | "failed" | "unknown" | "skipped" | null;
  feishu_error: string | null;
  feishu_duration_ms: number | null;
}

export interface DailySheetSendSetting {
  enabled: boolean;
  rest_days_enabled: boolean;
  drive_ready: boolean;
}

export const getDailySheetSendSetting = () =>
  http.request<DailySheetSendSetting>("get", "/api/amz-daily-sheet/send-setting");

export const setDailySheetSendSetting = (
  changes: Partial<Pick<DailySheetSendSetting, "enabled" | "rest_days_enabled">>
) =>
  http.request<DailySheetSendSetting>(
    "put",
    "/api/amz-daily-sheet/send-setting",
    { data: changes }
  );

export interface DailySheetRunList {
  stat_date: string;
  /** 回写总闸。false 时页面必须常驻说明产出落在哪 */
  nas_write_enabled: boolean;
  output_dir: string | null;
  /** 所选统计日全部批次和投递的累计耗时，不受重跑或页面筛选覆盖。 */
  daily_timing?: {
    batch_count: number;
    write_elapsed_ms: number | null;
    scheduled_elapsed_ms: number | null;
    manual_elapsed_ms: number | null;
    send_duration_ms: number | null;
    send_pending: number;
    send_running: number;
    send_failed: number;
  } | null;
  latest_batch?: {
    id: string;
    status: string;
    shop_count: number;
    elapsed_ms: number;
    write_elapsed_ms: number | null;
    send_duration_ms: number | null;
    send_pending: number;
    send_running: number;
    send_failed: number;
  } | null;
  items: DailySheetRun[];
  missing: string[];
}

export const getDailySheetSnapshots = (statDate?: string) =>
  http.request<DailySheetSnapshotList>("get", "/api/amz-daily-sheet/snapshots", {
    params: statDate ? { stat_date: statDate } : {}
  });

export const getDailySheetRuns = (statDate?: string) =>
  http.request<DailySheetRunList>("get", "/api/amz-daily-sheet/runs", {
    params: statDate ? { stat_date: statDate } : {}
  });

/** 手动跑。只填 shop_name = 单店;只填 operator_name = 该运营全部;都不填 = 全量 */
export const triggerDailySheetRun = (data: {
  shop_name?: string;
  operator_name?: string;
  stat_date?: string;
}) =>
  http.request<{ accepted: boolean; scope: string; run_id: string }>(
    "post",
    "/api/amz-daily-sheet/run",
    { data }
  );

/** 批量启停。**只改 enabled 一列** —— 不要用整行 PUT 循环替代,那会把别人刚改的配置覆盖回去 */
export const bulkSetDailySheetEnabled = (data: {
  ids: number[];
  enabled: boolean;
}) =>
  http.request<{ changed: number; missing: number[] }>(
    "post",
    "/api/amz-daily-sheet/shops/bulk-enabled",
    { data }
  );
