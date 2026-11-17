/**
 * 单个环节的下钻孪生场景 —— 点「组装」看到的是一条条拉线,点「收货」看到的是
 * 一个个暂存位,点「质检」看到的是一个个在制单元,点「入库」看到的是一排排货架。
 *
 * 纯函数、纯数据,和 twinFacility 一样返回世界坐标的盒子/地块,由页面统一投影。
 *
 * ## 为什么四个环节共用一个构建器
 *
 * 四种「格子」物理含义不同(拉线 / 暂存位 / 单元 / 货架),但要回答的是同一件事:
 * **这一格有没有东西、有多少、谁在弄、多久了**。所以几何共用一套,只按 `shape`
 * 换三种外形(地面位 / 工作台 / 货架),不写四遍。
 *
 * ## 🔴 空格子必须画出来
 *
 * 「哪条线闲着」和「哪条线在做」同样是现场要看的 —— 只画忙的格子,看板就回答不了
 * 「还有没有余力」。所以空格画成空的地面位 / 空工作台,不是不画。
 *
 * 尺寸沿用 twinFacility 的真实米数(1 世界单位 = 1 米),以人 1.7m 为尺子。
 */
import type { Box, Facility, Slab } from "./twinFacility";

/**
 * 实物尺寸(米)。
 *
 * 🔴 **和 twinFacility 里那几个常量必须一致**,由 twinNodeScene.test.ts 的
 *    「两边常量必须相等」那条钉着 —— 改一边不改另一边会当场红。
 * ⚠️ 这里刻意**只 import type、不 import 值**:Node 的测试 runner 解析 ESM 时
 *    要显式 `.ts` 扩展名,而 Vite 要不带,两个模块一互相引用就没法同时满足。
 *    类型导入在运行时会被擦掉,所以不受影响。
 */
const PERSON_H = 1.7;
const PALLET = { w: 1.2, d: 1.0, h: 0.14 };
const CARTON = { w: 0.5, d: 0.4, h: 0.34 };

export type CellShape = "floor" | "bench" | "rack";

export interface NodeCell {
  name: string;
  busy: boolean;
  value: number | null;
  lines: string[];
  tone: string;
}

/**
 * 一格在世界里占多大(米)。沿产线方向的间距 / 前后排间距。
 *
 * ⚠️ `ROW_GAP` 不只是布景 —— 它决定了**两排标签在屏幕上隔多远**。
 *    4.2m 时实测行距只有 74px,而一个带「板号 / 谁 / 开工多久」的标签高 87px,
 *    后排标签直接压在前排身上。拉开到 6.2m(工作台 1.8m + 一条能过车的通道)
 *    后行距 ~109px。纵向本来就有大量余量(实测场景只占舞台高度的 1/5),
 *    所以加大它**不会**把整体缩小。行数一多仍可能挤,那时由 `visibleLines` 兜底。
 */
export const CELL_PITCH = 3.6;
export const ROW_GAP = 6.2;

/**
 * 等距投影 y 方向的压缩比。🔴 必须和 twinScene 的 `AY` 一致(单测钉着)。
 * 这里抄一份而不是 import,理由同上面那段:Node 要 `.ts` 后缀、Vite 不要。
 */
const AY = 0.45;

/**
 * 一行摆几格 —— **按格子数和舞台形状挑**,不是写死的。
 *
 * 🔴 写死 5 列时实测:组装 8 条拉线铺成 5+3,格子阵在屏幕上是 688×169,
 *    而舞台有 749×637 —— 横向顶满、纵向只用了四分之一,格子被压得很小,
 *    底下一大片空黑。挑一个让「格子阵长宽比 ≈ 舞台长宽比」的列数,
 *    同样的格子能画大将近一倍。
 *
 * 上限 6 列:再宽每格就细得放不下「板号 / 谁 / 开工多久」那三行字了。
 */
export function colsFor(n: number, stageW: number, stageH: number): number {
  if (n <= 2) return Math.max(1, n);
  const want = stageW / Math.max(1, stageH);
  let best = 2;
  let bestErr = Infinity;
  for (let c = 2; c <= Math.min(6, n); c++) {
    const rows = Math.ceil(n / c);
    // 一格自身约 3m 见方,所以两个方向都要加上它
    const gw = (c - 1) * CELL_PITCH * 2 + 3;
    const gh = (rows - 1) * ROW_GAP * 2 * AY + 3;
    // 比长宽比用对数:横着差一倍和竖着差一倍该同样难受
    const err = Math.abs(Math.log(gw / gh) - Math.log(want));
    if (err < bestErr) {
      bestErr = err;
      best = c;
    }
  }
  return best;
}

export interface CellAnchor {
  cell: NodeCell;
  /** 这一格标签的锚点(世界坐标),页面投影后挂 HTML。 */
  x: number;
  y: number;
  z: number;
}

export interface NodeScene extends Facility {
  anchors: CellAnchor[];
}

/**
 * 第 k 格的世界位置。
 *
 * 沿**产线方向** (+x, −y) 排开 —— 那个方向投影后是水平的,所以一行格子在屏幕上
 * 是整齐的一排,不会斜着往下掉。换行则沿进深方向 (+x, +y) 往后退。
 */
export function cellAt(k: number, cols: number) {
  const c = k % cols;
  const r = Math.floor(k / cols);
  const t = c * CELL_PITCH; // 沿产线
  const d = r * ROW_GAP; // 往后
  return { x: t + d, y: -t + d, row: r, col: c };
}

/** 货垛:按 value 码箱,封顶 12 个,3 个一层。 */
function cartonStack(
  x: number,
  y: number,
  z: number,
  n: number,
  tone: string
): Box[] {
  const out: Box[] = [];
  const capped = Math.min(n, 12);
  for (let i = 0; i < capped; i++) {
    const layer = Math.floor(i / 3);
    const idx = i % 3;
    out.push({
      x: x + (idx % 2) * (CARTON.w + 0.04),
      y: y + Math.floor(idx / 2) * (CARTON.d + 0.04),
      z: z + layer * CARTON.h,
      w: CARTON.w,
      d: CARTON.d,
      h: CARTON.h - 0.02,
      tone
    });
  }
  return out;
}

function palletOf(x: number, y: number, z: number): Box {
  return { x, y, z, w: PALLET.w, d: PALLET.d, h: PALLET.h, tone: "pallet" };
}

/**
 * 建一个环节的下钻场景。
 *
 * @param cells 后端给的格子(拉线 / 暂存位 / 单元 / 货架)
 * @param shape 外形:floor=地面货位、bench=工作台、rack=货架
 */
export function buildNodeScene(
  cells: NodeCell[],
  shape: CellShape,
  cols: number
): NodeScene {
  const boxes: Box[] = [];
  const slabs: Slab[] = [];
  const anchors: CellAnchor[] = [];

  cells.forEach((cell, k) => {
    const { x, y } = cellAt(k, cols);
    const hot = cell.tone === "danger";
    const goods = hot
      ? "box-hot"
      : cell.tone === "warning"
        ? "box-warm"
        : "box";

    // 每一格的地面:空格用虚线框,有货的染色 —— 一眼数得出「几条线在动」
    slabs.push({
      x: x - 1.5,
      y: y - 1.5,
      w: 3,
      d: 3,
      z: 0.02,
      cls: cell.busy ? `cell-floor cell-${cell.tone}` : "cell-floor cell-empty"
    });

    if (shape === "bench") {
      // 工作台:1.8×0.8×0.85m(人站着干活的高度)
      boxes.push({
        x: x - 0.9,
        y: y - 0.4,
        z: 0,
        w: 1.8,
        d: 0.8,
        h: 0.85,
        tone: "bench"
      });
      if (cell.busy) {
        // 台上一块板(周转板 1.2×1.0)+ 上面的货
        boxes.push(palletOf(x - 0.6, y - 0.3, 0.85));
        boxes.push(
          ...cartonStack(
            x - 0.5,
            y - 0.22,
            0.85 + PALLET.h,
            cell.value ?? 3,
            goods
          )
        );
        // 干活的人站在台前
        boxes.push({
          x: x + 1.15,
          y: y + 0.5,
          z: 0,
          w: 0.42,
          d: 0.42,
          h: PERSON_H - 0.32,
          tone: "person"
        });
        boxes.push({
          x: x + 1.11,
          y: y + 0.46,
          z: PERSON_H - 0.32,
          w: 0.5,
          d: 0.5,
          h: 0.32,
          tone: "person-head"
        });
      }
    } else if (shape === "rack") {
      // 一组两层货架
      [0, 1].forEach(lv => {
        const z = lv * 1.6;
        boxes.push({
          x: x - 1.2,
          y: y - 0.55,
          z,
          w: 2.4,
          d: 0.12,
          h: 0.12,
          tone: "rack"
        });
        boxes.push({
          x: x - 1.2,
          y: y + 0.43,
          z,
          w: 2.4,
          d: 0.12,
          h: 0.12,
          tone: "rack"
        });
      });
      [-1.2, 1.08].forEach(ox => {
        boxes.push({
          x: x + ox,
          y: y - 0.55,
          z: 0,
          w: 0.12,
          d: 0.12,
          h: 3.2,
          tone: "rack"
        });
        boxes.push({
          x: x + ox,
          y: y + 0.43,
          z: 0,
          w: 0.12,
          d: 0.12,
          h: 3.2,
          tone: "rack"
        });
      });
      if (cell.busy) {
        boxes.push(palletOf(x - 0.6, y - 0.4, 0.12));
        boxes.push(
          ...cartonStack(
            x - 0.5,
            y - 0.32,
            0.12 + PALLET.h,
            cell.value ?? 3,
            goods
          )
        );
      }
    } else {
      // 地面货位:直接码在地上
      if (cell.busy) {
        boxes.push(palletOf(x - 0.6, y - 0.5, 0));
        boxes.push(
          ...cartonStack(x - 0.5, y - 0.42, PALLET.h, cell.value ?? 3, goods)
        );
      }
    }

    // 标签锚点:格子正上方
    anchors.push({ cell, x, y, z: shape === "rack" ? 3.6 : 2.4 });
  });

  return { boxes, slabs, labels: [], anchors };
}

/** 每个环节用哪种外形。 */
export const SHAPE_OF: Record<string, CellShape> = {
  receiving: "floor",
  qc: "bench",
  assembly: "bench",
  inbound: "rack"
};

/**
 * 标签在屏幕上的高度模型:一行名字的固定开销 + 每条小字一行。
 * 用估算而不是实测 —— 实测要等 DOM 出来,那时已经叠上了。
 */
export const TAG_HEAD_PX = 30;
export const TAG_LINE_PX = 19;

/**
 * 行距挤不下时,小字少显示几条,**而不是让两排字叠在一起**。
 *
 * 🔴 叠字比少字更坏:叠在一起时两条信息都读不出来,而且读的人不知道自己在读谁的。
 *    少显示时至少剩下的那几条是准的 —— 被截掉的部分由标签的 title 兜住。
 *
 * @param rowPitchPx 相邻两排在屏幕上的距离;只有一排时传 Infinity(后面没人,随便占)
 */
export function visibleLines<T>(rowPitchPx: number, lines: T[]): T[] {
  if (!lines.length || !Number.isFinite(rowPitchPx)) return lines;
  const room = Math.floor((rowPitchPx - TAG_HEAD_PX) / TAG_LINE_PX);
  if (room >= lines.length) return lines;
  return lines.slice(0, Math.max(0, room));
}

/** 只为单测暴露:用来和 twinFacility 的常量对账,防止两边悄悄漂移。 */
export const __sizes = { PERSON_H, PALLET, CARTON, AY };
