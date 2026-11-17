import { http } from "@/utils/http";
import { getToken, formatToken } from "@/utils/auth";

const BASE = "/api/purchase-warehouse/locations";

/**
 * 云仓设置页(2026-08-19 起,原名「云仓位置管理」,2026-09-23 改名)—— 暂存位 / 周转板 /
 * 货架起步的桌面管理面,后来陆续加了拉线、各名录和加急推送名单。
 *
 * 整个 router 挂 `require_menu("warehouse_admin")`(云仓管理),与收货 / 质检 /
 * 入库三个 key 互不影响 —— 收货记录页的暂存位弹层、入库记录页的货架档案弹层
 * 照旧,这里是**新开的一道门**,不是把旧门放宽。
 *
 * 后端不新建表、不复制逻辑:读是三家聚合,写一律委托各自模块的 service。
 */

/** 三段各自带 `ok` —— **空**和**没查成**是两件事,页面必须分开显示 */
export interface Section<T> {
  ok: boolean;
  rows: T[];
  error?: string;
}

/** 收货暂存位:表里只有 id/name,**名字就是标识本身**,没有码 */
export interface StagingLocation {
  id: number;
  name: string;
  /** 现在压着几个包裹。⚠️ 按**名字**数的(包裹上存的是名字快照、无外键) */
  in_use?: number;
}

/** 质检周转板 */
export interface Board {
  id: number;
  board_no: string;
  /** 装载中 / 待组装 / 组装中 / 组装完成 —— 由质检与组装两个模块分割共写 */
  status: string;
  /** 当前这一轮的质检记录条数，不是商品件数或历史累计；全部入库后自动腾空。 */
  unit_count: number;
  closed_by_name?: string | null;
  closed_at?: string | null;
  reopened_by_name?: string | null;
  reopened_at?: string | null;
  sheet_printed_at?: string | null;
  created_at?: string | null;
}

export interface BoardUnit {
  id: number;
  kind: string;
  target_sku: string;
  target_product_name: string | null;
  status: string;
  plan_sn: string | null;
  ptp_sn: string | null;
  qc_started_by_name: string | null;
  submitted_by_name: string | null;
  board_loaded_at: string | null;
  board_loaded_by_name: string | null;
  sets_expected: number | null;
}

export interface BoardDetail {
  board: Pick<
    Board,
    "id" | "board_no" | "status" | "closed_at" | "closed_by_name"
  >;
  units: BoardUnit[];
}

/** 库存货架:`code` 是系统发的 10 位纯数字条码(永不改),`name` 只是别名 */
export interface Shelf {
  id: number;
  code: string;
  name: string;
  /** 有几笔入库记录引用它。> 0 就删不掉(后端 400 拦下) */
  in_use?: number;
}

/**
 * 组装拉线(2026-08-25)—— 组装人员扫开组装单二维码后,**开工时必选**的那条线。
 *
 * 表归 048(组装),不归位置管理 —— 后者的契约是不建表、不写业务,只聚合和委托。
 * 组装事件上存的是**名字快照**(没有外键),所以改名 / 删线都不动历史记录。
 */
export interface AssemblyLine {
  id: number;
  name: string;
  /** 现在有几块板正挂在这条线上组装。> 0 就删不掉(后端 400 拦下) */
  in_use?: number;
}

/**
 * 退货员名录(2026-08-28)—— 云仓管理页第五张卡。谁是退货员,退货结论落定/
 * 填码时全员收飞书卡,后面发卡就按这张名单发。
 */
export interface ReturnHandler {
  id: number;
  user_id: number;
  name: string;
}

/** 选人搜索候选 —— 只回 id + 姓名。 */
export interface ReturnHandlerCandidate {
  user_id: number;
  name: string;
}

/** 加人成功后的回执。`feishu_ok` 三态:true 可用 / false 不可用要提醒 / null 没查成。
 * (2026-08-28 ~ 09-17 还有个 `portal_ok`——这个人有没有 warehouse_exception 菜单;
 *  退货任务路由 2026-09-17 起对所有登录用户下发,深链不会再 404,那项体检连字段一起删了。) */
export interface AddReturnHandlerResult extends ReturnHandler {
  feishu_ok: boolean | null;
}

export interface LocationOverview {
  staging: Section<StagingLocation>;
  boards: Section<Board>;
  shelves: Section<Shelf>;
  lines: Section<AssemblyLine>;
  return_handlers: Section<ReturnHandler>;
}

export const getLocationOverview = () =>
  http.request<LocationOverview>("get", `${BASE}/overview`);

// ------------------------------------------------------------------ 暂存位
export const createStaging = (name: string) =>
  http.request<StagingLocation>("post", `${BASE}/staging`, { data: { name } });

export const renameStaging = (id: number, name: string) =>
  http.request<StagingLocation>("put", `${BASE}/staging/${id}`, {
    data: { name }
  });

/** ⚠️ 与货架不同:**不拦**「还有包裹在用」。名字是快照、无外键,删了不留断链 */
export const deleteStaging = (id: number) =>
  http.request<StagingLocation>("delete", `${BASE}/staging/${id}`);

// -------------------------------------------------------------------- 货架
/** 只填别名 —— 条形码由系统发 */
export const createShelf = (name: string) =>
  http.request<Shelf>("post", `${BASE}/shelves`, { data: { name } });

/** 只改别名:条形码不动、入库记录一行不改、**标签不用重印** */
export const renameShelf = (id: number, name: string) =>
  http.request<Shelf>("put", `${BASE}/shelves/${id}`, { data: { name } });

export const deleteShelf = (id: number) =>
  http.request<Shelf>("delete", `${BASE}/shelves/${id}`);

// ------------------------------------------------------------------ 周转板
/** 管理页只读入口；无需额外授予现场质检的写权限。 */
export const getBoardDetail = (id: number) =>
  http.request<BoardDetail>("get", `${BASE}/boards/${id}/detail`);

/** ⚠️ **幂等**:板号已存在就原样返回,不报错(走 047 的 upsert_board) */
export const createBoard = (board_no: string) =>
  http.request<Board>("post", `${BASE}/boards`, { data: { board_no } });

export const renameBoard = (id: number, board_no: string) =>
  http.request<Board>("put", `${BASE}/boards/${id}`, { data: { board_no } });

export const deleteBoard = (id: number) =>
  http.request<{ id: number; board_no: string }>(
    "delete",
    `${BASE}/boards/${id}`
  );

// ------------------------------------------------------------------ 打印
/**
 * 货架标签 PDF。`ids` 为空 = 全部;`w`/`h` 是**实际热敏纸**的毫米数。
 *
 * 🔴 **必须 fetch + blob,不能 `window.open(url)`。** 新标签页不带 Authorization
 *    头(token 在 localStorage、靠 JS 拼进请求头),而端点挂着登录态依赖 ——
 *    直接开就是 `{"detail":"Not authenticated"}`。2026-08-18 / 08-19 已经踩过两次。
 *
 * ⚠️ 这里原来写着「下载完必须提示用系统 PDF 阅读器打开再打印」,理由是
 *    「热敏机 203dpi vs Chrome 600dpi 光栅化」。**2026-08-25 已推翻** ——
 *    真因是打印机驱动没装对,装对之后浏览器打印就正常。详见模块文档 §4.8.1。
 */
export async function fetchShelfLabelsPdf(
  ids: number[],
  w: number,
  h: number
): Promise<Blob> {
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token?.accessToken)
    headers.Authorization = formatToken(token.accessToken);
  const qs = new URLSearchParams({ w: String(w), h: String(h) });
  if (ids.length) qs.set("ids", ids.join(","));
  const resp = await fetch(`${BASE}/shelves/labels.pdf?${qs}`, { headers });
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return resp.blob();
}

/**
 * 周转板标签 PDF。与货架那个**同构**,两条注意事项一字不差地适用:
 * 必须 fetch + blob(不能 `window.open` —— 新标签页不带 Authorization 头)。
 * ⚠️ 「用系统 PDF 阅读器打印」那条已于 2026-08-25 推翻,见上。
 *
 * ⚠️ 板的条码走 **Code128-B**(板号带字母),货架走 C(10 位纯数字)。
 *    两条路各自实扫验证,不要合并成一个「通用」编码器。
 */
export async function fetchBoardLabelsPdf(
  ids: number[],
  w: number,
  h: number
): Promise<Blob> {
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token?.accessToken)
    headers.Authorization = formatToken(token.accessToken);
  const qs = new URLSearchParams({ w: String(w), h: String(h) });
  if (ids.length) qs.set("ids", ids.join(","));
  const resp = await fetch(`${BASE}/boards/labels.pdf?${qs}`, { headers });
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return resp.blob();
}

// ------------------------------------------------------------------ 组装拉线
/** ⚠️ **同名幂等**:已存在就原样返回,不报错(管理面上重复建一条是手滑,不是错误) */
export const createLine = (name: string) =>
  http.request<AssemblyLine>("post", `${BASE}/lines`, { data: { name } });

/**
 * 改名**只影响之后的新记录**。
 *
 * 组装事件上的线名是快照,老记录一个字都不动 —— 与暂存位改名、货架改别名同口径。
 * 所以「改完名之后按新名统计、老数据算在旧名下」是**预期行为**,不是漏改。
 */
export const renameLine = (id: number, name: string) =>
  http.request<AssemblyLine>("put", `${BASE}/lines/${id}`, { data: { name } });

/** ⚠️ 拦的是「现在有板挂在上面」,**不是**「历史上被用过」—— 历史是名字快照,不断链 */
export const deleteLine = (id: number) =>
  http.request<AssemblyLine>("delete", `${BASE}/lines/${id}`);

// -------------------------------------------------------------- 退货员名录
export const listReturnHandlers = () =>
  http.request<ReturnHandler[]>("get", `${BASE}/return-handlers`);

/**
 * 选人搜索。⚠️ 与异常台的 `listAssigneeOptions` 九成重合,**刻意不合并**:
 * 两者门禁不同 —— 那个挂 `warehouse_exception`(给报异常的人用),这个挂
 * `warehouse_admin`(给云仓管理页主管用)。合并会把两层权限绑死。
 */
export const searchReturnHandlerCandidates = (q: string) =>
  http.request<ReturnHandlerCandidate[]>(
    "get",
    `${BASE}/return-handlers/search`,
    {
      params: { q }
    }
  );

export const addReturnHandler = (user_id: number) =>
  http.request<AddReturnHandlerResult>("post", `${BASE}/return-handlers`, {
    data: { user_id }
  });

export const removeReturnHandler = (id: number) =>
  http.request<{ ok: boolean }>("delete", `${BASE}/return-handlers/${id}`);

// -------------------------------------------------------------- 加急推送名单
/**
 * 质检台手动「标记加急」时推给谁(拍板 27 / 29,2026-09-23)。表归质检
 * (`qc/urgent_notify.py`),这里只是维护端,门禁同本文件其余接口(warehouse_admin)。
 *
 * ⚠️ 不在 overview 里 —— 与包材名录一样单独读。选人复用 `searchReturnHandlerCandidates`。
 * `feishu_ok` 三态:true 已绑 / false 没绑、收不到飞书 / null 没查成。
 */
export interface UrgentRecipient {
  id: number;
  user_id: number;
  name: string;
  feishu_ok: boolean | null;
}

export const listUrgentRecipients = () =>
  http.request<UrgentRecipient[]>("get", `${BASE}/urgent-recipients`);

export const addUrgentRecipient = (user_id: number) =>
  http.request<UrgentRecipient>("post", `${BASE}/urgent-recipients`, {
    data: { user_id }
  });

export const removeUrgentRecipient = (id: number) =>
  http.request<{ ok: boolean }>("delete", `${BASE}/urgent-recipients/${id}`);

// ------------------------------------ 包材 / 特殊包装 / 特殊情况名录
/**
 * 质检录入屏那三个下拉的**可选项名录**(2026-09-15)。
 *
 * 表归质检(047),这里只是**维护端**:读写都挂 `warehouse_admin`。
 * 现场那一侧读的是另一条 —— `/api/purchase-warehouse/qc/pack-options`
 * (门禁 warehouse_qc | warehouse_inbound,只回启用项、包材已按大类分好组)。
 * 两条**刻意不合并**:门禁不同,而且这一条要 `include_inactive`。
 *
 * 🔴 **没有删除,只有停用。** 历史单元上存的是名字快照 —— 停用 / 改名都不动
 *    老单子,但真删了「这名字当初从哪来的」就查不回来。
 */
export interface PackOption {
  id: number;
  /** "material" 包材 / "special_packing" 特殊包装 / "special_case" 特殊情况 */
  kind: "material" | "special_packing" | "special_case";
  /** 只有包材有:大类(免包材 / opp / 拉链袋 …),两级联动的第一级 */
  category: string | null;
  /** 包材是具体规格(「OPP袋 15（开口）*36+4」),另两类就是一句说明 */
  name: string;
  /** ⚠️ **界面不显示、不参与计算**(用户明确「忽略成本」)。留着是为了将来要算时不用再导表 */
  unit_price: number | null;
  sort_order: number;
  /** 停用的现场选不到,但后台要列出来才能启用回来 */
  active: boolean;
}

/** ⚠️ **含停用项**(后端 include_inactive=True)—— 靠 `active` 分开显示 */
export const listPackOptions = () =>
  http.request<PackOption[]>("get", `${BASE}/pack-options`);

/** ⚠️ 同名项**停用过**的话不新建,而是**启用回来并原样返回**(后端既定行为) */
export const createPackOption = (
  kind: PackOption["kind"],
  name: string,
  category?: string
) =>
  http.request<PackOption>("post", `${BASE}/pack-options`, {
    data: { kind, name, category }
  });

/** 改名 / 改大类。**只影响以后** —— 与暂存位改名、货架改别名同口径 */
export const renamePackOption = (id: number, name: string, category?: string) =>
  http.request<PackOption>("put", `${BASE}/pack-options/${id}`, {
    data: { name, category }
  });

/** 停用 / 启用。这就是这块的「删除」 */
export const setPackOptionActive = (id: number, active: boolean) =>
  http.request<PackOption>("put", `${BASE}/pack-options/${id}/active`, {
    data: { active }
  });
