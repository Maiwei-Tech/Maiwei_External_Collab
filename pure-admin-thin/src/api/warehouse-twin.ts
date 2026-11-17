/**
 * 入库全流程数字孪生看板(/warehouse-admin/digital-twin)的契约。
 *
 * 🔴 **独立一个文件,不往 warehouse-bi.ts / warehouse-bi-staff.ts 里塞**:
 *    前者是发货计划看板的契约(2026-08-20 被人拿 staff 版覆盖过一次,把那个页面
 *    打挂了),后者是到货作业看板的。三个页面三份契约,互不牵连。
 *
 * 后端 backend/purchase_warehouse/bi/twin.py —— 口径(哪些反直觉、为什么这么算)
 * 全在那个文件的模块注释里,改这里之前先读那边。
 */
import { http } from "@/utils/http";

/** 节点分桶。`value` 为 null 表示这一格查挂了,不是 0。 */
export interface TwinBucket {
  key: string;
  label: string;
  value: number | null;
  tone: "default" | "brand" | "success" | "warning" | "danger";
}

export interface TwinAlert {
  level: "info" | "warn" | "danger";
  text: string;
  value: number | null;
}

/** 与后端 timing._stat 同形。**没有 avg** —— 一票卡三天就能把平均拉到没法看。 */
export interface TwinTiming {
  key: string;
  name: string;
  count: number;
  median: number | null;
  p90: number | null;
  max: number | null;
  slow: number;
  slow_h: number | null;
}

export interface TwinPerson {
  name: string;
  count: number;
}

/**
 * 下钻里的一格 —— 一条拉线 / 一个暂存位 / 一个在制单元 / 一个货架。
 *
 * 四个环节的「格子」物理含义不同,但回答的是同一件事:**这一格有没有东西、
 * 有多少、谁在弄、多久了**。所以形状统一,前端一个场景构建器画四种。
 */
export interface TwinCell {
  name: string;
  /** 有没有东西在上面。🔴 空格子**也要画出来** —— 「哪条线闲着」也是要看的。 */
  busy: boolean;
  value: number | null;
  /** 几行小字:哪块板 / 谁在做 / 开工多久。 */
  lines: string[];
  tone: "default" | "brand" | "success" | "warning" | "danger";
}

/** 一个环节点进去看到的东西。`note` 是必须写在界面上的口径。 */
export interface TwinDetail {
  title: string;
  unit: string;
  cells: TwinCell[];
  note: string;
}

export interface TwinNode {
  key: "receiving" | "qc" | "assembly" | "inbound";
  name: string;
  /** 🔴 四个节点单位互不相同(箱/单元/板/笔),摆在一起是为了看流向,**不能相加**。 */
  unit: string;
  /** 🔴 null = 这个工位查挂了,要画成「取不到」;0 才是「真的没积压」。 */
  wip: number | null;
  wip_label: string;
  buckets: TwinBucket[];
  today_in: number | null;
  today_out: number | null;
  timing: TwinTiming | null;
  people: TwinPerson[];
  alerts: TwinAlert[];
  error: string | null;
  /** 点进去看到的那一层:各拉线 / 各暂存位 / 在制单元 / 各货架。 */
  detail: TwinDetail | null;
  /** 收货专有:等最久的那一箱等了几小时。 */
  oldest_h?: number | null;
  /** 组装专有:每条拉线/桌号上在制几块板(含名录外的桌号)。 */
  lines?: { table_no: string; count: number }[];
  /** 入库专有:今日良品件数(笔数看进度、件数看体量)。 */
  today_quantity?: number;
}

/** 节点间今日交接量 —— 场景里传送带的流速。 */
export interface TwinHandoff {
  key: string;
  label: string;
  unit: string;
  today: number | null;
  error: string | null;
}

export interface TwinZones {
  /** 暂存位当前占用。`off_book` = 名录外的落位(如质检工作台补登记写死的「质检台」)。 */
  staging: { name: string; count: number; off_book?: boolean }[] | null;
  staging_error?: string;
  lines: string[] | null;
  lines_error?: string;
  /** ⚠️ 是**今日入库落到了哪些货架**,不是货架总占用(后者要扣出库,是无上界聚合)。 */
  shelves_today: { code: string; quantity: number }[] | null;
  shelf_total?: number;
  shelves_error?: string;
}

export interface TwinEvent {
  at: string;
  node: TwinNode["key"];
  kind: "in" | "out" | "handoff";
  label: string;
  ref: string;
}

export interface TwinBoard {
  day: string;
  generated_at: string;
  timing_days: number;
  urgent_after_hours: number;
  nodes: TwinNode[];
  handoffs: TwinHandoff[];
  zones: TwinZones;
  flow: TwinEvent[];
  /**
   * 最近一次作业的时刻(null = 库里一条记录都没有)。
   * 🔴 **空闲是这块看板的常态**:现场不是 24 小时在动,今天没开工时四个节点流量
   *    全是 0。要用它把「今天还没开工」和「接口挂了」区分开,否则一屏的 0 会被
   *    当成故障。
   */
  last_activity: string | null;
  /** 必须显示在界面上的口径说明 —— 不写出来这些数一定会被误读。 */
  notes: string[];
}

/**
 * 拉一次整条入库线的状态。
 *
 * ⚠️ 这个页面会轮询,而拦截器对「403 且 detail 以『无访问』开头」会清菜单缓存 +
 *    1.1 秒后跳回首页。权限边缘态下轮询会把人整页弹走,所以显式关掉那个跳转。
 */
export const getTwinBoard = (date?: string) =>
  http.request<TwinBoard>(
    "get",
    "/api/purchase-warehouse/bi/twin",
    { params: date ? { date } : {} },
    { skipMenuPermissionStaleRedirect: true }
  );
