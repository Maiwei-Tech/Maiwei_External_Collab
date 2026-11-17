/**
 * 数字孪生看板的场景数学与三态判定 —— 纯函数,不碰 DOM、不碰 Vue。
 *
 * 抽出来是为了**能被单测钉住**:这一页最容易出错的不是排版,是
 * ①等距投影自不自洽、②垛高到底由什么决定、③null / 0 / 无样本三种状态有没有混。
 * 三件事都是纯计算,放在 .vue 里就只能靠肉眼看。(同目录 instantSearch.ts 是同样的做法。)
 */

/** 等距投影系数。屏幕 x = (wx − wy)·AX,屏幕 y = (wx + wy)·AY − wz·AZ。 */
export const AX = 1.0;
export const AY = 0.45;
export const AZ = 0.78;

/** 工位间距(世界单位)与台面半径。 */
export const STEP = 4.0;
export const PLAT = 1.15;

/** 地面的进深:台面后方(来料)与前方(人、储位)。 */
export const BACK = 4.2;
export const FRONT = 3.2;

/**
 * 地面沿产线方向在两端多铺出去的余量。
 *
 * 🔴 **余量必须把「进深」算进去**,不能只按台面半径给。等距投影下屏幕 x = wx − wy,
 *    所以一个图元往后挪(wy 变小)会让它**往右跑**、往前挪会让它往左跑。
 *    于是最后一个工位的来料区会探出地面右缘、第一个工位的人会探出左缘
 *    (实测场景比舞台宽 7%,两侧各被切掉一截)。
 *    取两个方向的较大者:后方要 (PLAT+BACK)/2,前方要 (PLAT+FRONT)/2。
 */
export const MARGIN =
  Math.max(PLAT + 0.5, (PLAT + BACK) / 2, (PLAT + FRONT) / 2) + 0.15;

/**
 * 场景实际占掉的世界宽高(投影后的屏幕单位,还没乘 U)。
 *
 * 🔴 **必须按「真正画出来的东西」算,不能按理论上限留空间** —— 留多了场景会缩在
 *    画面中间一小块,四周空掉一大片(实测过:预留没画的进深时只填满 35%)。
 */
export function sceneExtent(maxStackBoxes: number) {
  const w = 6 * STEP + 4 * MARGIN; // 地面两端之间的屏幕 x 跨度
  const up = Math.max(2 * BACK * AY, signZ(maxStackBoxes) * AZ); // 基线往上
  const down = 2 * FRONT * AY; // 基线往下
  return { w, h: up + down, up, down };
}

export type NodeKey = "receiving" | "qc" | "assembly" | "inbound";
export type Tone = "idle" | "ok" | "warn" | "danger" | "void";

/**
 * 第 i 个工位的世界中心。
 *
 * 🔴 **y = −x 是这一页的结构关键**:世界里沿 (+x, −y) 的那条对角线,
 *    投影后 (wx + wy) 恒为 0,也就是四个工位落在**同一条水平屏幕基线**上,
 *    四张 HUD 卡因此天然共基线、可以横着扫着比大小。
 *    若改成沿 +x 排开,屏幕上会斜着往下掉,四个数字落在四个高度上,没法比。
 */
export function stationAt(i: number) {
  return { wx: i * STEP, wy: -i * STEP };
}

export interface ProjOpts {
  u: number;
  ox: number;
  oy: number;
}

export function project(
  x: number,
  y: number,
  z: number,
  { u, ox, oy }: ProjOpts
): [number, number] {
  return [(x - y) * AX * u + ox, ((x + y) * AY - z * AZ) * u + oy];
}

/** 一个箱子代表多少件。四个工位量纲不同(箱/单元/板/笔),各给各的刻度。 */
export const PER_BOX: Record<NodeKey, number> = {
  receiving: 4,
  qc: 2,
  assembly: 1,
  inbound: 1
};

/** 垛高上限。封顶了要在界面上说出来,不能悄悄饱和。 */
export const MAX_BOX = 11;

export interface StackPlan {
  /** 画几个箱子。🔴 wip === 0 时是 0,**不画占位箱**。 */
  n: number;
  /** 取不到 —— 画虚线幽灵垛,而不是 0 个箱子。 */
  ghost: boolean;
  /** 超过上限的部分。> 0 时界面必须写出「垛已封顶 +N」。 */
  over: number;
}

export function stackPlan(key: NodeKey, wip: number | null): StackPlan {
  if (wip === null) return { n: 0, ghost: true, over: 0 };
  const raw = Math.ceil(wip / PER_BOX[key]);
  return {
    n: Math.min(raw, MAX_BOX),
    ghost: false,
    over: Math.max(0, raw - MAX_BOX)
  };
}

/**
 * 工位严重度。
 *
 * 🔴 **三种「没有数」必须分开**:
 *    - `error` / `wip === null` → `void`(取不到,查挂了)
 *    - `wip === 0`              → `idle`(队列真的空)
 *    - `oldest_h === null` 但有货 → `ok`(有货但算不出等待,不该报警也不该说取不到)
 *
 * 🔴 **今日流出 0 绝不参与判定** —— 它是真的 0,而且可能正是「堵死了一件没出」,
 *    拿它当分母或当「取不到」都会把结论说反。
 */
export function toneOf(
  node: { error?: string | null; wip: number | null; oldest_h?: number | null },
  urgentAfterHours: number
): Tone {
  if (node.error || node.wip === null) return "void";
  if (node.wip === 0) return "idle";
  const h = node.oldest_h;
  if (h === null || h === undefined) return "ok";
  if (h >= urgentAfterHours * 2) return "danger";
  if (h >= urgentAfterHours) return "warn";
  return "ok";
}

export interface BeltMotion {
  /** 跑几个箱子。🔴 今日交接量为 0 或取不到 → 0,空带就是空带。 */
  count: number;
  /** 一趟跑多少秒。count 为 0 时没有意义,给 0。 */
  dur: number;
}

/**
 * 传送带的运动全部由**今日交接量**推出来。
 *
 * 🔴 这里不许出现任何写死的常量。一旦速度或箱数被写死,这块屏上最活跃的东西
 *    载的就是常量 —— 而时钟还在走、右上角还写着「更新于 N 秒前」,那正是
 *    「看着在实时更新、其实几何永远冻结」的屏保观感。
 */
export function beltMotion(today: number | null): BeltMotion {
  if (today === null || today <= 0) return { count: 0, dur: 0 };
  return {
    count: Math.min(6, Math.ceil(today / 20)),
    dur: Math.max(2.6, Math.min(14, 26 / Math.sqrt(today)))
  };
}

export type VerdictKind = "loading" | "void" | "idle" | Tone;

export interface VerdictNodeLike {
  name: string;
  unit: string;
  wip: number | null;
  oldest_h?: number | null;
  error?: string | null;
}

/**
 * 顶栏那一句结论 —— 「现在到底什么情况」。
 *
 * 🔴 **四种情况必须说四句不同的话**,这是本页最容易被做错的地方:
 *    - `board === null`    还没取到 → 「读取中」。**绝不能说成「取不到」**,
 *                          首屏那一两秒本来就在路上,说成取不到会被当成接口挂了。
 *    - 四个工位全 error    真的取不到 → 「取不到」
 *    - 有数但都没在制的货  空闲 → 「空着」。现场不是 24 小时在动,空闲是常态不是故障。
 *    - 有积压              指出**等最久**的那个工位。不硬编瓶颈。
 */
export function verdictOf(
  board: { nodes: VerdictNodeLike[] } | null,
  urgentAfterHours: number
): { kind: VerdictKind; text: string; node?: VerdictNodeLike } {
  if (!board) return { kind: "loading", text: "正在读取四个工位…" };
  const live = board.nodes.filter(n => !n.error && n.wip !== null);
  if (!live.length) return { kind: "void", text: "四个工位都取不到数" };
  const backed = live.filter(
    n => (n.wip ?? 0) > 0 && n.oldest_h !== null && n.oldest_h !== undefined
  );
  if (!backed.length)
    return { kind: "idle", text: "四个工位都空着,没有在制的货" };
  const worst = backed.reduce((a, b) =>
    (b.oldest_h ?? 0) > (a.oldest_h ?? 0) ? b : a
  );
  return {
    kind: toneOf(worst, urgentAfterHours),
    node: worst,
    // 🔴 短一点 —— 这句话在顶栏一行里跟别的东西抢地方,长了会被省略号从**尾巴**切掉,
    //    而尾巴恰好是那个关键的小时数(实测 1440 宽下被切成「最久的一件等…」)。
    text: `${worst.name} 积压 ${worst.wip} ${worst.unit} · 最久 ${formatHours(worst.oldest_h)}`
  };
}

/**
 * 传送带上那行字。
 *
 * 🔴 **绝不能把 `null` 拼进模板字符串** —— 拼出来就是字面量 "null 箱",
 *    首屏每条带子上都会挂一个。三种「没有数」各说各的话。
 */
export function handoffText(
  h: { today: number | null; unit: string; error?: string | null } | undefined,
  hasData: boolean
): string {
  if (h?.error) return "取不到";
  if (!hasData) return "读取中";
  if (!h || h.today === null) return "取不到";
  return `${h.today} ${h.unit}`;
}

/** 一层箱子的世界高度。垛高、HUD 悬停高度都从它推。 */
export const BOX_H = 0.34;

/**
 * HUD 卡悬在多高(世界 z)。
 *
 * 🔴 **四张卡必须用同一个 z** —— 传全场最高的那个垛进来,不要各传各的。
 *    各传各的会让四张卡落在四个屏幕高度上,眼睛就没法横着扫过去比大小,
 *    而「一眼看出哪一步最堵」全靠这个横扫。
 *    (工位本身共基线只解决了一半:卡片要是再按自己的垛高浮起来,基线照样塌。)
 */
export function signZ(maxStackBoxes: number): number {
  return 0.3 + Math.max(maxStackBoxes, 1) * BOX_H + 0.5;
}

/** HUD 卡再窄也不该窄过这个 —— 到这个宽度以下内容就开始换行了。 */
export const SIGN_MIN_W = 148;

/**
 * HUD 卡该多宽(像素)。
 *
 * 入参是**这张卡分到的那一栏有多宽**(舞台宽 ÷ 4),不是工位间距。
 *
 * 🔴 **绝不允许超过栏宽** —— 这里翻过一次车:上一版按「工位间距」算宽度,
 *    又给了 148px 的可读下限,而下限是 `Math.max` 写在外层的,于是窗口一窄
 *    (1427px 下间距只剩 136px)下限直接把间距顶翻,四张卡**互相压掉 22px**,
 *    收货那张的「最久」被质检那张盖住。
 *    结论:**宁可让字小到省略,也不许两张卡叠在一起** —— 叠在一起是数据盖数据,
 *    而窄一点只是难看。所以下限只在栏宽允许时生效。
 */
export function signWidth(columnW: number, fontScale = 1): number {
  return Math.min(196 * fontScale, columnW - 10); // −10 留栏间缝
}

/** 画家算法的深度键:值越大离观察者越近,越晚画。 */
export const depthOf = (x: number, y: number) => x + y;

export function formatHours(h: number | null | undefined): string {
  if (h === null || h === undefined) return "—";
  if (h < 1) return `${Math.round(h * 60)} 分钟`;
  if (h < 48) return `${h.toFixed(1)} 小时`;
  return `${(h / 24).toFixed(1)} 天`;
}
