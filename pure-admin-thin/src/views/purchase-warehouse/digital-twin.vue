<script setup lang="ts">
/**
 * 入库全流程数字孪生看板 —— 收货 → 质检 → 组装 → 入库 一屏看完。
 *
 * 用户要的是「数字孪生仓库的感觉」并明确说了**忽略风格限制**,所以这一页不套
 * STYLE.md 的门户视觉,自带一套深色 token(收在 `.twin` 这个局部 class 上,
 * 亮/暗主题切换都打不乱它 —— 做法同 lunch-roulette)。
 *
 * ## 🔴 场景必须是数据的函数,否则就是屏保不是产线
 *
 * 三条硬规则,任何改动都不许破:
 * - **垛高由 WIP 算**,`wip===0` 就是**一个箱子都不画**(不是画一个占位的)。
 * - **传送带上跑几个箱、跑多快,由今日交接量算**;`今日 0` 就是**空传送带**。
 *   现场不是 24 小时在动,线停了屏幕上就该看出来它停了。
 * - **不许有硬编码的动画常量**。一旦某条带子的速度写死,这块屏最活跃的东西
 *   载的就是常量,而时钟还在走 —— 那正是「看着在实时更新、其实几何永远冻结」。
 *
 * ## 🔴 三种状态,视觉上必须分得开
 *
 *     null   取不到(查挂了)      虚线幽灵 + 说明原因,绝不画成 0
 *     0      真的是 0            实心、正常字号,该绿就绿、该红就红
 *     样本 0 近 7 天没有样本      时效专有,写「无样本」不写「—」
 *
 * **「今日流出 0」是真的 0,不是取不到** —— 它恰恰可能是「完全堵死一件没出」,
 * 是最该爆红的状态,画成降级灰就把结论说反了。
 *
 * ## 🔴 字号下限
 *
 * 用户要读的内容(数字、状态名、人名、告警、事件)**一律 ≥14px**;只有 mono 的
 * 时间戳 / 单位后缀这类装饰能到 11–12px。大屏模式整体再乘一档。
 *
 * ## 为什么头条数是「等了多久」而不是在制量
 *
 * 四个工位的单位是 箱 / 单元 / 板 / 笔,**大小不能比**。小时是唯一同量纲的东西,
 * 而且空闲时也有定义(队列空 → 没有「等了多久」这回事,显示「空闲」)。
 * 「按今日产出清空要几小时」不能当头条:它要除以今日产出,今天没开工时分母是 0,
 * 整屏会集体变成「算不出」,而那恰恰是最该报警的时刻。
 *
 * 口径全部来自后端 `backend/purchase_warehouse/bi/twin.py`,改之前先读那份模块注释。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { useRouter } from "vue-router";
import {
  getTwinBoard,
  type TwinBoard,
  type TwinNode
} from "@/api/warehouse-twin";
// 🔴 场景数学与三态判定全在这个模块里,**有单测钉着**(twinScene.test.ts)。
//    别在本文件里再写一份 —— 两份迟早分叉,而分叉了肉眼看不出来。
import {
  AX,
  AY,
  AZ,
  BACK,
  beltMotion,
  BOX_H,
  FRONT,
  depthOf,
  formatHours as fmtH,
  handoffText,
  MARGIN,
  PLAT,
  project,
  sceneExtent,
  signWidth,
  signZ,
  stackPlan,
  stationAt,
  STEP,
  toneOf,
  type Tone,
  verdictOf
} from "./twinScene";
// 仓库设施的真实几何(厂房/货架/月台/输送线),1 世界单位 = 1 米,有单测钉着尺度。
import {
  buildFacility,
  CARTON,
  facilityScreenExtent,
  PALLET,
  PERSON_H
} from "./twinFacility";
// 单个环节的下钻场景(各拉线 / 各暂存位 / 在制单元 / 各货架),有单测钉着
import {
  buildNodeScene,
  cellAt,
  colsFor,
  SHAPE_OF,
  TAG_HEAD_PX,
  TAG_LINE_PX,
  visibleLines,
  type NodeScene
} from "./twinNodeScene";

defineOptions({ name: "WarehouseDigitalTwin" });

const router = useRouter();

/* ── 取数 ──────────────────────────────────────────────────────────── */

const data = ref<TwinBoard | null>(null);
const loading = ref(true);
const failed = ref("");
const fetchedAt = ref<Date | null>(null);
const now = ref(Date.now());

/** 30s 一轮。后端整份响应按日期缓存 20s,所以多人开大屏也只打一次库。 */
const POLL_MS = 30_000;
let pollTimer: number | null = null;
let clockTimer: number | null = null;

async function load(quiet = false) {
  if (!quiet) loading.value = true;
  try {
    data.value = await getTwinBoard();
    fetchedAt.value = new Date();
    failed.value = "";
    // 🔴 首次拿到数据会让底部口径栏从 0 条变成 8 条,舞台被压矮近百像素。
    //    只靠 ResizeObserver 兜不住这一下(实测量到的还是压之前的高度,
    //    场景底部被切掉 93px),所以这里显式再量一次。
    await nextTick();
    measure();
  } catch (e: any) {
    failed.value = e?.response?.data?.detail || e?.message || "取数失败";
    // 轮询失败不弹 toast —— 大屏常驻时没人会去点掉它,顶栏那条红字已经说清楚了
    if (!quiet) ElMessage.error(failed.value);
  } finally {
    loading.value = false;
  }
}

function startPolling() {
  stopPolling();
  pollTimer = window.setInterval(() => {
    // 标签页在后台时不打库:大屏常驻场景下这页可能被压在别的标签后面好几个小时
    if (!document.hidden) load(true);
  }, POLL_MS);
}
function stopPolling() {
  if (pollTimer) window.clearInterval(pollTimer);
  pollTimer = null;
}

/* ── 场景:等距投影 ────────────────────────────────────────────────── */

/**
 * 🔴 **全场只有 twinScene.project 这一个投影函数**,所有图元(台面 / 箱子 /
 *    传送带 / 人 / HUD 卡的锚点)无一例外走它 —— 同一个画面里并存两套投影
 *    是最刺眼的穿帮。
 */
const stageEl = ref<HTMLElement | null>(null);
const stageW = ref(1180);
const stageH = ref(470);

/** 全场最高的那个垛(箱数)。场景高度与 HUD 悬停高度都从它推。 */
const maxStack = computed(() =>
  Math.max(0, ...nodes.value.map(n => stackPlan(n.key, n.wip).n))
);

/** 整座设施的几何(厂房/货架/月台/输送线)。与数据无关,只算一次。 */
const facility = buildFacility();

/** 场景真正占掉多大 —— 由设施的真实包围盒算,不用手填进深常量。 */
const extent = computed(() =>
  facilityScreenExtent(nodeScene.value ?? facility, {
    ay: AY,
    az: AZ,
    // 下钻场景的标签锚在格子上方 ~2.4-3.6m,全厂场景锚在 HUD 卡的高度
    topZ: signZ(maxStack.value),
    // 下钻时舞台上没有那四个工位,锚点换成这个环节自己的格子
    anchors: nodeScene.value?.anchors
  })
);

/** 大屏模式。字号整体乘一档,所以 HUD 预留带子也要跟着变宽。
    ⚠️ 声明必须在下面那个 computed **之前** —— 放在后面是 TDZ 隐患。 */
const bigScreen = ref(false);

/**
 * 🔴 HUD 卡是 HTML、按锚点**向上**展开,不在 SVG 的包围盒里 —— 算尺寸时不给它
 *    留出这条带子,四张卡就会被舞台的 overflow:hidden 从顶上切掉(实测切了 23px)。
 *    数值跟着 `.sign` 的 min-height 走,改那边记得一起改。
 */
/**
 * 大屏模式的字号倍率。
 *
 * 🔴 **不能写死 1.22** —— 浏览器拒绝全屏时这一页仍在应用布局里,窗口就那么大,
 *    硬放大会把四张 HUD 卡挤到互相重叠、把舞台压扁(实测 1440×900 下重叠 4px、
 *    场景底部被切 75px)。屏够宽才放大,不够就维持原样。
 */
const fsScale = computed(() => {
  if (!bigScreen.value) return 1;
  return Math.min(1.25, Math.max(1, stageW.value / 1180));
});

const SIGN_RESERVE = computed(() => 92 * fsScale.value);

/**
 * 下钻时每格标签向上展开的高度(px)。
 *
 * 🔴 和 SIGN_RESERVE 一样必须在**屏幕空间**预留,不能折算成世界坐标塞进包围盒:
 *    标签高度是固定像素,折算需要缩放,而缩放又是从包围盒算出来的 —— 会绕回自己。
 *    不留这一条,顶排的「板号 / 谁 / 开工多久」会直接压在四张 HUD 卡上。
 */
const TAG_RESERVE = computed(() =>
  nodeScene.value ? (TAG_HEAD_PX + 3 * TAG_LINE_PX) * fsScale.value : 0
);

/** 由容器尺寸反解出一个世界单位等于多少像素,让场景刚好铺满、不溢出。 */
const availH = computed(() =>
  Math.max(120, stageH.value - SIGN_RESERVE.value - TAG_RESERVE.value)
);
const U = computed(() =>
  Math.max(
    14,
    Math.min(stageW.value / extent.value.w, availH.value / extent.value.h)
  )
);

// 左右按实际地面宽度居中;上下先让出 HUD 那条带子,再把场景在剩下的地方居中。
const originX = computed(
  () =>
    (stageW.value - extent.value.w * U.value) / 2 + extent.value.ox * U.value
);
const originY = computed(
  () =>
    SIGN_RESERVE.value +
    TAG_RESERVE.value +
    (availH.value - extent.value.h * U.value) / 2 +
    extent.value.oy * U.value
);

const px = (x: number, y: number, z = 0) =>
  project(x, y, z, { u: U.value, ox: originX.value, oy: originY.value });

const pts = (...p: [number, number, number][]) =>
  p
    .map(([x, y, z]) =>
      px(x, y, z)
        .map(n => n.toFixed(1))
        .join(",")
    )
    .join(" ");

interface Poly {
  points: string;
  cls: string;
  depth: number;
}

/** 一个长方体只画看得见的三个面(顶 / 右前 / 左前),三档明度冒充光照。 */
function cube(
  x: number,
  y: number,
  z: number,
  w: number,
  d: number,
  h: number,
  tone: string
): Poly[] {
  const depth = depthOf(x, y); // 🔴 值越大离观察者越近,画得越晚
  return [
    {
      points: pts(
        [x, y + d, z + h],
        [x + w, y + d, z + h],
        [x + w, y + d, z],
        [x, y + d, z]
      ),
      cls: `f-${tone} face-front`,
      depth
    },
    {
      points: pts(
        [x + w, y, z + h],
        [x + w, y + d, z + h],
        [x + w, y + d, z],
        [x + w, y, z]
      ),
      cls: `f-${tone} face-side`,
      depth
    },
    {
      points: pts(
        [x, y, z + h],
        [x + w, y, z + h],
        [x + w, y + d, z + h],
        [x, y + d, z + h]
      ),
      cls: `f-${tone} face-top`,
      depth
    }
  ];
}

function slab(
  x: number,
  y: number,
  w: number,
  d: number,
  z: number,
  cls: string
): Poly {
  return {
    points: pts([x, y, z], [x + w, y, z], [x + w, y + d, z], [x, y + d, z]),
    cls,
    depth: depthOf(x, y)
  };
}

const nodes = computed(() => data.value?.nodes ?? []);

/** 加急阈值来自后端配置(`purchase_warehouse.qc_urgent`),不在前端写死 12。 */
const limitH = computed(() => data.value?.urgent_after_hours ?? 12);
const stackOf = (n: TwinNode) => stackPlan(n.key, n.wip);
const tone = (n: TwinNode): Tone => toneOf(n, limitH.value);

/** 顶栏那一句结论 —— 四种情况说四句不同的话,判定在 twinScene.verdictOf(有单测)。 */
const verdict = computed(() => verdictOf(data.value, limitH.value));

/* ── 传送带:速度与箱数由今日交接量算 ─────────────────────────────── */

const belts = computed(() => {
  const hs = data.value?.handoffs ?? [];
  return [0, 1, 2].map(i => {
    const h = hs[i];
    const a = stationAt(i);
    const b = stationAt(i + 1);
    const from = px(a.wx + PLAT + 0.15, a.wy - PLAT - 0.15, 0.3);
    const to = px(b.wx - PLAT - 0.15, b.wy + PLAT + 0.15, 0.3);
    const flow = h?.today ?? null;
    // 🔴 箱数与速度**全部由今日交接量算**(beltMotion,有单测钉着):
    //    今日 0 → 一个箱子都不跑。线停了,屏幕上就该看出来它停了。
    const { count, dur } = beltMotion(flow);
    // 跑在带上的那个箱子:在带起点按世界坐标画好,再靠 CSS translate 推过去
    const bs = 0.34;
    const boxPolys = cube(
      a.wx + PLAT + 0.15 - bs / 2,
      a.wy - PLAT - 0.15 - bs / 2,
      0.3,
      bs,
      bs,
      bs,
      "box"
    );
    return {
      boxPolys,
      key: h?.key ?? `belt-${i}`,
      label: h?.label ?? "",
      unit: h?.unit ?? "",
      today: flow,
      error: h?.error ?? null,
      todayText: handoffText(h, !!data.value),
      dx: (to[0] - from[0]).toFixed(1),
      dy: (to[1] - from[1]).toFixed(1),
      x0: from[0],
      y0: from[1],
      mid: [(from[0] + to[0]) / 2, (from[1] + to[1]) / 2],
      boxes: Array.from({ length: count }, (_, k) => ({
        k,
        delay: `-${((dur / Math.max(count, 1)) * k).toFixed(2)}s`
      })),
      dur: `${dur.toFixed(2)}s`,
      // 传送带本体:沿对角线的一条扁长方体
      slabPts: pts(
        [a.wx + PLAT, a.wy - PLAT - 0.3, 0.28],
        [b.wx - PLAT, b.wy + PLAT - 0.3, 0.28],
        [b.wx - PLAT, b.wy + PLAT + 0.3, 0.28],
        [a.wx + PLAT, a.wy - PLAT + 0.3, 0.28]
      )
    };
  });
});

/* ── 整个场景的多边形(按深度排序后一次画完)──────────────────────── */

/**
 * 整个场景的多边形。
 *
 * 分两层:
 *  - **设施**(厂房/货架/月台/输送线/地面涂装)—— 与数据无关的布景,冷灰蓝
 *  - **数据货**(各工位的在制量)—— 暖琥珀,一眼看得出谁在动
 * 🔴 两层必须分色:货架上几十板布景存货如果和数据货同色,数据会被按 3:1 淹掉。
 */
/** 设施上的文字(区名 / 巷道号),投影到屏幕坐标。 */
const facilityLabels = computed(() =>
  facility.labels.map(l => {
    const [x, y] = px(l.x, l.y, l.z);
    return { x, y, text: l.text, cls: l.cls };
  })
);

/**
 * 下钻场景 —— 点了某个工位,舞台换成**那个环节自己的孪生**:
 * 组装看到一条条拉线(有没有板 / 谁在做 / 开了多久)、收货看到一个个暂存位、
 * 质检看到在制单元、入库看到一排排货架。
 *
 * 🔴 空格子也画:「哪条线闲着」和「哪条线在做」同样是现场要看的。
 */
/** 一行摆几格 —— 跟着格子数和舞台形状走,不写死(写死会让格子阵变成一条扁带子)。 */
const nodeCols = computed(() =>
  colsFor(
    pickedNode.value?.detail?.cells.length ?? 0,
    stageW.value,
    stageH.value
  )
);

const nodeScene = computed<NodeScene | null>(() => {
  const n = pickedNode.value;
  if (!n?.detail) return null;
  return buildNodeScene(
    n.detail.cells,
    SHAPE_OF[n.key] ?? "floor",
    nodeCols.value
  );
});

/**
 * 相邻两排格子在屏幕上隔多少像素 —— 决定标签能把话说到第几行。
 * 只有一排时后面没人,返回 Infinity(不裁)。
 */
const rowPitchPx = computed(() => {
  const n = nodeScene.value?.anchors.length ?? 0;
  const cols = nodeCols.value;
  if (n <= cols) return Infinity;
  const a = cellAt(0, cols);
  const b = cellAt(cols, cols);
  return Math.abs(px(b.x, b.y, 0)[1] - px(a.x, a.y, 0)[1]);
});

/**
 * 下钻场景里每一格的标签(名字 + 几行小字),投影成屏幕坐标。
 * 🔴 行距挤不下就少显示几行,全文挂在 title 上 —— 叠字比少字更坏。
 */
const nodeLabels = computed(() =>
  (nodeScene.value?.anchors ?? []).map(a => {
    const [x, y] = px(a.x, a.y, a.z);
    const shown = visibleLines(rowPitchPx.value, a.cell.lines);
    return {
      x,
      y,
      cell: a.cell,
      lines: shown,
      full:
        shown.length < a.cell.lines.length
          ? [a.cell.name, ...a.cell.lines].join(" · ")
          : undefined
    };
  })
);

const scene = computed(() => {
  const out: Poly[] = [];

  // 下钻时整个舞台换成那个环节自己的场景,不再画全厂
  const ns = nodeScene.value;
  if (ns) {
    ns.slabs.forEach(sl =>
      out.push(slab(sl.x, sl.y, sl.w, sl.d, sl.z, sl.cls))
    );
    ns.boxes.forEach(b =>
      out.push(...cube(b.x, b.y, b.z, b.w, b.d, b.h, b.tone))
    );
    return out.sort((p, q) => p.depth - q.depth);
  }

  // ── 设施(布景)────────────────────────────────────────────────
  facility.slabs.forEach(sl =>
    out.push(slab(sl.x, sl.y, sl.w, sl.d, sl.z, sl.cls))
  );
  facility.boxes.forEach(b =>
    out.push(...cube(b.x, b.y, b.z, b.w, b.d, b.h, b.tone))
  );

  if (!nodes.value.length) return out.sort((p, q) => p.depth - q.depth);

  // ── 数据:各工位的在制量 ──────────────────────────────────────
  nodes.value.forEach((node, i) => {
    const { wx, wy } = stationAt(i);
    const t = tone(node);
    const st = stackOf(node);

    // 一「垛」= 一块托盘 + 上面码的纸箱。托盘 1.2×1.0m、纸箱 0.5×0.4×0.34m,
    // 都是真实尺寸 —— 上一版「箱子」实际有 1.29m 宽,那才是不像仓库的根因。
    const perRow = 3;
    for (let k = 0; k < st.n; k++) {
      const col = k % perRow;
      const row = Math.floor(k / perRow);
      const px0 = wx - 1.9 + col * 1.4;
      const py0 = wy + 0.6 + row * 1.2;
      out.push(
        slab(px0 + 0.1, py0 + 0.1, PALLET.w, PALLET.d, 0.02, "shadow-soft")
      );
      out.push(...cube(px0, py0, 0, PALLET.w, PALLET.d, PALLET.h, "pallet"));
      // 码三层纸箱,最上一层少一个 —— 看着像人码的,不像实心方块
      for (let layer = 0; layer < 3; layer++) {
        const n = layer === 2 ? 3 : 4;
        for (let c = 0; c < n; c++) {
          out.push(
            ...cube(
              px0 + 0.06 + (c % 2) * CARTON.w,
              py0 + 0.06 + Math.floor(c / 2) * CARTON.d,
              PALLET.h + layer * CARTON.h,
              CARTON.w - 0.04,
              CARTON.d - 0.04,
              CARTON.h - 0.02,
              t === "danger" ? "box-hot" : t === "warn" ? "box-warm" : "box"
            )
          );
        }
      }
    }

    if (st.ghost) {
      out.push({
        points: pts(
          [wx - 1.9, wy + 0.6, 0.03],
          [wx - 0.7, wy + 0.6, 0.03],
          [wx - 0.7, wy + 1.6, 0.03],
          [wx - 1.9, wy + 1.6, 0.03]
        ),
        cls: "ghost",
        depth: depthOf(wx - 1.9, wy + 0.6)
      });
    }

    // 在岗的人:1.7m 高,站在工位前
    const heads = Math.min(node.people.length, 4);
    for (let k = 0; k < heads; k++) {
      const ox = wx + 1.0 + (k % 2) * 0.9;
      const oy = wy + 1.2 + Math.floor(k / 2) * 0.9;
      out.push(slab(ox + 0.12, oy + 0.12, 0.42, 0.42, 0.01, "shadow-soft"));
      out.push(...cube(ox, oy, 0, 0.42, 0.42, PERSON_H - 0.32, "person"));
      out.push(
        ...cube(
          ox - 0.04,
          oy - 0.04,
          PERSON_H - 0.32,
          0.5,
          0.5,
          0.32,
          "person-head"
        )
      );
    }
  });

  return out.sort((a, b) => a.depth - b.depth); // 🔴 画家算法,远的先画
});

/**
 * HUD 卡的锚点。
 *
 * 🔴 **四张卡用同一个世界高度 `signZ(全场最高垛)`,不是各按各的垛高浮起来** ——
 *    各算各的会让四张卡落到四个屏幕高度上,眼睛就没法横着扫过去比大小,
 *    而「一眼看出哪一步最堵」全靠这个横扫。工位共基线只解决了一半,
 *    卡片这一半在这里解决。有单测钉着(twinScene.test.ts)。
 */
const signs = computed(() => {
  // 🔴 **固定四栏**,不再挂在工位正上方。
  //    挂在工位上方时,卡宽由工位间距决定;窗口一窄间距就小于卡片的可读下限,
  //    四张卡当场互相压掉 22px(实测 1427px 宽),数据盖数据。
  //    改成每张卡占舞台宽度的 1/4,结构上就不可能重叠;共基线也天然成立
  //    (四张卡 top 全是 0),而且把仓库正中央让了出来。
  const colW = stageW.value / 4;
  const w = signWidth(colW, fsScale.value);
  const z = signZ(maxStack.value);
  return nodes.value.map((node, i) => {
    const { wx, wy } = stationAt(i);
    const [sx, sy] = px(wx, wy, z);
    return {
      node,
      // 卡片:第 i 栏的中心
      x: colW * (i + 0.5),
      w,
      // 引线终点:这个工位在场景里的真实位置
      sx,
      sy,
      tone: tone(node),
      over: stackOf(node).over
    };
  });
});

/** 从每张卡垂下来的引线,指向它对应的工位 —— 卡片离开工位后靠它建立对应关系。 */
const leaders = computed(() =>
  signs.value.map(s => ({
    x1: s.x,
    y1: SIGN_RESERVE.value - 6,
    x2: s.sx,
    y2: s.sy
  }))
);

/* ── 格式化:三种状态绝不混 ───────────────────────────────────────── */

const NODE_ICON: Record<TwinNode["key"], string> = {
  receiving: "ph/truck",
  qc: "ph/package",
  assembly: "ph/stack",
  inbound: "ph/shipping-container"
};

const since = computed(() => {
  if (!fetchedAt.value) return "";
  const s = Math.max(
    0,
    Math.round((now.value - fetchedAt.value.getTime()) / 1000)
  );
  return s < 60 ? `${s} 秒前` : `${Math.floor(s / 60)} 分钟前`;
});

/** 「今天还没开工」和「接口挂了」是两件事,顶栏必须说得出区别。 */
const idleHint = computed(() => {
  const d = data.value;
  if (!d) return "";
  const moved = d.handoffs.some(h => (h.today ?? 0) > 0);
  if (moved) return "";
  if (!d.last_activity) return "库里还没有任何作业记录";
  const t = new Date(d.last_activity.replace(" ", "T"));
  const days = Math.floor((now.value - t.getTime()) / 86_400_000);
  const when = `${t.getMonth() + 1}-${String(t.getDate()).padStart(2, "0")} ${String(
    t.getHours()
  ).padStart(2, "0")}:${String(t.getMinutes()).padStart(2, "0")}`;
  return days >= 1
    ? `今天还没有作业 · 最近一次是 ${when}(${days} 天前)`
    : `今天还没有作业 · 最近一次是 ${when}`;
});

const flowShown = computed(() => (data.value?.flow ?? []).slice(0, 12));
const flowRest = computed(() =>
  Math.max(0, (data.value?.flow?.length ?? 0) - 12)
);
const allAlerts = computed(() =>
  nodes.value.flatMap(n =>
    n.alerts.map(a => ({ ...a, node: n.name, key: n.key }))
  )
);
const alertsShown = computed(() => allAlerts.value.slice(0, 6));
const alertsRest = computed(() => Math.max(0, allAlerts.value.length - 6));

function evTime(at: string) {
  const t = new Date(at.replace(" ", "T"));
  return `${String(t.getMonth() + 1).padStart(2, "0")}-${String(
    t.getDate()
  ).padStart(
    2,
    "0"
  )} ${String(t.getHours()).padStart(2, "0")}:${String(t.getMinutes()).padStart(2, "0")}`;
}

/* ── 下钻 ──────────────────────────────────────────────────────────── */

const notesOpen = ref(false);
const picked = ref<TwinNode["key"] | null>(null);
const pickedNode = computed(
  () => nodes.value.find(n => n.key === picked.value) ?? null
);

/**
 * 「去看明细」跳哪一页。
 *
 * 🔴 **只跳 `warehouse_admin` 这一组里的页** —— 能打开本页就一定有这个 key,
 *    跳过去必定打得开。跳到别的菜单组(收货记录在 `warehouse`、入库记录在
 *    `warehouse_inbound`)的话,没授那个 key 的人会**静默白屏**,不报错、就是空。
 * ⚠️ 这三个兄弟页都不读 query 参数,所以只能跳到页面本身,没法深链带筛选条件。
 */
const DETAIL_PAGE: Record<TwinNode["key"], { path: string; name: string }> = {
  receiving: { path: "/warehouse-admin/locations", name: "云仓设置(暂存位)" },
  qc: { path: "/warehouse-admin/trace", name: "全流程追溯" },
  assembly: { path: "/warehouse-admin/assembly-records", name: "组装记录" },
  inbound: { path: "/warehouse-admin/locations", name: "云仓设置(货架)" }
};

/** 抽屉里那几块「后端早就算好、以前没露出来」的明细。 */
const pickedZones = computed(() => {
  const z = data.value?.zones;
  const k = picked.value;
  if (!z || !k) return null;
  if (k === "receiving")
    return {
      title: "暂存位占用",
      err: z.staging_error,
      rows: (z.staging ?? [])
        .filter(c => c.count > 0)
        .sort((a, b) => b.count - a.count)
        .map(c => ({
          label: c.name + (c.off_book ? " ·名录外" : ""),
          value: c.count,
          unit: "箱"
        }))
    };
  if (k === "assembly")
    return {
      title: "拉线占用",
      err: undefined,
      rows: (pickedNode.value?.lines ?? []).map(l => ({
        label: l.table_no,
        value: l.count,
        unit: "板"
      }))
    };
  if (k === "inbound")
    return {
      title: "今日入库落到的货架",
      err: z.shelves_error,
      rows: (z.shelves_today ?? []).map(c => ({
        label: c.code,
        value: c.quantity,
        unit: "件"
      }))
    };
  return null;
});

/** 分桶条的长度。⚠️ 分母取**本节点桶内最大值**,不是 WIP —— 入库那几个桶
 *  (笔数 / 良品件 / 不良件)量纲根本不同,拿 WIP 当分母会画出满屏细线。 */
function bucketPct(n: TwinNode, b: { value: number | null }) {
  if (b.value === null) return 0;
  const top = Math.max(1, ...n.buckets.map(x => x.value ?? 0));
  return Math.round((b.value / top) * 100);
}

async function openNode(k: TwinNode["key"]) {
  picked.value = picked.value === k ? null : k;
  // 🔴 抽屉是推挤式的,一开一关舞台宽度就变。ResizeObserver 在这一下上兜不住
  //    (实测开抽屉后 svg 还是 1316 而舞台只剩 1162,场景右边被切掉 154px),
  //    所以这里显式重量;measure 自己会收敛。
  await nextTick();
  measure();
}

/* ── 大屏模式 ──────────────────────────────────────────────────────── */

const rootEl = ref<HTMLElement | null>(null);

async function toggleBig() {
  try {
    if (!document.fullscreenElement) await rootEl.value?.requestFullscreen();
    else await document.exitFullscreen();
  } catch {
    // 浏览器拒绝全屏(权限 / iframe)时只切样式,不报错打断大屏常驻
    bigScreen.value = !bigScreen.value;
    // 🔴 等 DOM 按新字号重排完再量 —— 字号一变,底部口径栏和右栏都变高,
    //    舞台跟着矮下去(实测矮 117px)。同步量到的还是旧高度,场景底部会被切。
    await nextTick();
    measure();
  }
}
async function onFsChange() {
  bigScreen.value = !!document.fullscreenElement;
  await nextTick();
  measure();
}

/* ── 尺寸 ──────────────────────────────────────────────────────────── */

let ro: ResizeObserver | null = null;
let measureTimer: number | null = null;

/**
 * 量舞台。
 *
 * 🔴 **量完要再量一次** —— 舞台高度变了,里面那张等高的 SVG 跟着变,底部口径栏的
 *    换行数可能也跟着变,于是舞台再变一次。只量一轮拿到的是「上一轮的高度」,
 *    场景底部会被切掉(实测数据到达时切 93px、切大屏时切 98px)。
 *    只在尺寸**确实变了**时才递归,所以一定收敛(通常两帧)。
 */
function measure() {
  const el = stageEl.value;
  if (!el) return;
  const w = Math.max(320, el.clientWidth);
  const h = Math.max(220, el.clientHeight);
  if (w === stageW.value && h === stageH.value) return;
  stageW.value = w;
  stageH.value = h;
  requestAnimationFrame(measure);
}

onMounted(() => {
  load();
  startPolling();
  clockTimer = window.setInterval(() => (now.value = Date.now()), 1000);
  measure();
  ro = new ResizeObserver(() => {
    if (measureTimer) window.clearTimeout(measureTimer);
    measureTimer = window.setTimeout(measure, 120);
  });
  if (stageEl.value) ro.observe(stageEl.value);
  document.addEventListener("fullscreenchange", onFsChange);
});

onBeforeUnmount(() => {
  stopPolling();
  if (clockTimer) window.clearInterval(clockTimer);
  if (measureTimer) window.clearTimeout(measureTimer);
  ro?.disconnect();
  document.removeEventListener("fullscreenchange", onFsChange);
});
</script>

<template>
  <div
    ref="rootEl"
    class="twin"
    :class="{ 'is-big': bigScreen }"
    :style="{ '--tw-fs': fsScale }"
  >
    <!-- 顶栏:先给结论,场景负责证明它 -->
    <header class="top">
      <div class="top-id">
        <IconifyIconOffline icon="ph/cube" class="top-icon" />
        <span class="top-title">入库全流程数字孪生</span>
        <span class="top-sub">收货 → 质检 → 组装 → 入库</span>
      </div>

      <div class="verdict" :class="`v-${verdict.kind}`">
        <span class="verdict-tag">{{
          verdict.kind === "loading"
            ? "读取中"
            : verdict.kind === "idle"
              ? "当前空闲"
              : verdict.kind === "void"
                ? "数据降级"
                : "当前瓶颈"
        }}</span>
        <span class="verdict-text">{{ verdict.text }}</span>
      </div>

      <div class="top-right">
        <span v-if="failed" class="top-fail" :title="failed"
          >取数失败 · 显示的是上一轮</span
        >
        <span v-else-if="idleHint" class="top-idle">{{ idleHint }}</span>
        <span class="top-since">{{
          since ? `更新于 ${since}` : "加载中"
        }}</span>
        <button class="btn" :disabled="loading" @click="load()">
          <IconifyIconOffline icon="ph/arrow-clockwise" />
          刷新
        </button>
        <button class="btn btn-big" @click="toggleBig">
          <IconifyIconOffline
            :icon="bigScreen ? 'ph/corners-in' : 'ph/corners-out'"
          />
          {{ bigScreen ? "退出大屏" : "大屏" }}
        </button>
      </div>
    </header>

    <main class="body">
      <!-- 等距场景 -->
      <div class="stage-row">
        <section ref="stageEl" class="stage">
          <svg
            class="scene"
            :width="stageW"
            :height="stageH"
            aria-hidden="true"
          >
            <!-- 传送带:箱数与速度由今日交接量算,今日 0 就是空带。
                 下钻时舞台换成单个环节,没有四个工位可连,整条收起。 -->
            <g v-for="b in nodeScene ? [] : belts" :key="b.key">
              <polygon
                :points="b.slabPts"
                :class="['belt', { 'belt-dead': !b.boxes.length }]"
              />
              <g
                v-for="bx in b.boxes"
                :key="bx.k"
                class="belt-box"
                :style="{
                  '--dx': `${b.dx}px`,
                  '--dy': `${b.dy}px`,
                  animationDuration: b.dur,
                  animationDelay: bx.delay
                }"
              >
                <polygon
                  v-for="(p, pi) in b.boxPolys"
                  :key="pi"
                  :points="p.points"
                  :class="p.cls"
                />
              </g>
            </g>

            <!-- 工位:按深度排好序后一次画完 -->
            <!-- 引线:卡片离开了工位正上方,靠它建立「这张卡说的是哪个工位」。
                 下钻时舞台是单个环节的场景,没有四个工位,自然也不需要引线。 -->
            <g v-if="!nodeScene">
              <line
                v-for="(l, i) in leaders"
                :key="`ld${i}`"
                :x1="l.x1"
                :y1="l.y1"
                :x2="l.x2"
                :y2="l.y2"
                class="leader"
              />
            </g>

            <polygon
              v-for="(p, i) in scene"
              :key="i"
              :points="p.points"
              :class="p.cls"
            />

            <!-- 设施上的文字:分区名 / 巷道号。
                 🔴 下钻时必须收起 —— 这些是全厂布景的坐标,
                 单环节场景里它们会原地压在格子和标签上。 -->
            <text
              v-for="(l, i) in nodeScene ? [] : facilityLabels"
              :key="`fl${i}`"
              :x="l.x"
              :y="l.y"
              :class="l.cls"
            >
              {{ l.text }}
            </text>

            <!-- 传送带上的量:0 也要写出来,那是真的 0 -->
            <g v-for="b in nodeScene ? [] : belts" :key="`t-${b.key}`">
              <text :x="b.mid[0]" :y="b.mid[1] + 26" class="belt-label">
                {{ b.label }}
                <tspan
                  :class="
                    b.today
                      ? 'belt-num'
                      : b.today === 0
                        ? 'belt-zero'
                        : 'belt-nil'
                  "
                >
                  {{ b.todayText }}
                </tspan>
              </text>
            </g>
          </svg>

          <!-- HUD:四张卡的锚点 y 相同,可以横着扫着比 -->
          <button
            v-for="s in signs"
            :key="s.node.key"
            type="button"
            class="sign"
            :class="[`s-${s.tone}`, { 'is-picked': picked === s.node.key }]"
            :style="{ left: `${s.x}px`, width: `${s.w}px` }"
            :aria-expanded="picked === s.node.key"
            :title="`点开看 ${s.node.name} 的明细`"
            @click="openNode(s.node.key)"
          >
            <div class="sign-head">
              <IconifyIconOffline :icon="NODE_ICON[s.node.key]" />
              <span class="sign-name">{{ s.node.name }}</span>
              <span v-if="s.tone === 'void'" class="sign-flag f-void"
                >降级</span
              >
              <span v-else-if="s.tone === 'idle'" class="sign-flag f-idle"
                >空闲</span
              >
              <span v-else-if="s.tone === 'danger'" class="sign-flag f-danger"
                >瓶颈</span
              >
            </div>

            <!-- 头条:等了多久。四个工位同量纲,这才是能比的那个数 -->
            <div class="sign-hero">
              <template v-if="s.tone === 'void'">
                <span class="hero-void">取不到</span>
              </template>
              <template v-else-if="s.node.wip === 0">
                <span class="hero-idle">队列空</span>
              </template>
              <template v-else>
                <span class="hero-num">{{ fmtH(s.node.oldest_h) }}</span>
                <span class="hero-cap">最久</span>
              </template>
            </div>

            <div class="sign-wip">
              <template v-if="s.node.wip === null">
                <span class="nil">在制量取不到</span>
              </template>
              <template v-else>
                在制 <b>{{ s.node.wip }}</b> {{ s.node.unit }}
                <span v-if="s.over" class="over">垛已封顶 +{{ s.over }}</span>
              </template>
            </div>

            <div v-if="s.node.error" class="sign-err" :title="s.node.error">
              {{ s.node.error }}
            </div>
          </button>

          <!-- 下钻:每一格的名字 + 几行小字(哪块板 / 谁在做 / 多久) -->
          <div
            v-for="(l, i) in nodeLabels"
            :key="`nl${i}`"
            class="cell-tag"
            :class="[`ct-${l.cell.tone}`, { 'is-idle': !l.cell.busy }]"
            :style="{ left: `${l.x}px`, top: `${l.y}px` }"
            :title="l.full"
          >
            <span class="ct-name">{{ l.cell.name }}</span>
            <span v-for="(t, j) in l.lines" :key="j" class="ct-line">{{
              t
            }}</span>
          </div>

          <!-- 🔴 下钻进来一格都没有:说清楚是「一格都没有」,不是给一块黑板。
               空**格**已经画了(闲着的线也要看),所以走到这里只有一种情况:
               这个环节的名录本身是空的(比如拉线还没配)。 -->
          <div v-if="nodeScene && !nodeLabels.length" class="cell-void">
            <span class="cv-t"
              >{{ pickedNode?.detail?.title }} · 一格都没有</span
            >
            <span class="cv-s">{{ pickedNode?.detail?.note }}</span>
          </div>

          <div class="legend">
            <span
              ><i class="lg lg-box" />垛高 = 在制量(收货 1 箱≈4 件 / 质检 1 箱≈2
              单元 / 组装·入库 1 箱≈1）</span
            >
            <span><i class="lg lg-ghost" />虚线空垛 = 取不到</span>
            <span><i class="lg lg-idle" />不画箱 = 真的没有货</span>
          </div>
        </section>
        <!-- 下钻抽屉:点工位滑出。放的全是后端早就算好、场景里放不下的明细 -->
        <transition name="drawer">
          <aside v-if="pickedNode" class="drawer">
            <header class="dw-head">
              <IconifyIconOffline :icon="NODE_ICON[pickedNode.key]" />
              <span class="dw-title">{{ pickedNode.name }}</span>
              <span class="dw-sub"
                >在制 {{ pickedNode.wip ?? "—" }} {{ pickedNode.unit }}</span
              >
              <button
                type="button"
                class="dw-x"
                title="关闭"
                @click="picked = null"
              >
                <IconifyIconOffline icon="ph/x" />
              </button>
            </header>

            <div class="dw-body">
              <!-- 在制量的构成 —— 「堵在哪一环」全靠它 -->
              <section v-if="pickedNode.buckets.length" class="dw-sec">
                <h4>{{ pickedNode.wip_label }}·构成</h4>
                <ul class="dw-bars">
                  <li
                    v-for="b in pickedNode.buckets"
                    :key="b.key"
                    :class="`b-${b.tone}`"
                  >
                    <span class="b-label">{{ b.label }}</span>
                    <span class="b-track">
                      <i
                        :style="{
                          width: bucketPct(pickedNode, b) + '%'
                        }"
                      />
                    </span>
                    <span class="b-val">{{
                      b.value === null ? "取不到" : b.value
                    }}</span>
                  </li>
                </ul>
              </section>

              <!-- 储位 / 拉线占用 -->
              <section v-if="pickedZones" class="dw-sec">
                <h4>{{ pickedZones.title }}</h4>
                <p v-if="pickedZones.err" class="dw-nil">
                  取不到:{{ pickedZones.err }}
                </p>
                <ul v-else-if="pickedZones.rows.length" class="dw-rows">
                  <li v-for="r in pickedZones.rows" :key="r.label">
                    <span>{{ r.label }}</span>
                    <b>{{ r.value }} {{ r.unit }}</b>
                  </li>
                </ul>
                <p v-else class="dw-nil">今天这一格是空的</p>
              </section>

              <!-- 时效 -->
              <section class="dw-sec">
                <h4>节点时效·近 {{ data?.timing_days ?? 7 }} 天</h4>
                <p
                  v-if="!pickedNode.timing || !pickedNode.timing.count"
                  class="dw-nil"
                >
                  近 {{ data?.timing_days ?? 7 }} 天没有样本
                </p>
                <ul v-else class="dw-rows">
                  <li>
                    <span>{{ pickedNode.timing.name }}·中位</span>
                    <b>{{ pickedNode.timing.median }} 小时</b>
                  </li>
                  <li>
                    <span>P90</span><b>{{ pickedNode.timing.p90 }} 小时</b>
                  </li>
                  <li>
                    <span>最长</span><b>{{ pickedNode.timing.max }} 小时</b>
                  </li>
                  <li>
                    <span>超 {{ pickedNode.timing.slow_h }} 小时的</span>
                    <b
                      >{{ pickedNode.timing.slow }} /
                      {{ pickedNode.timing.count }}</b
                    >
                  </li>
                </ul>
              </section>

              <!-- 在岗 -->
              <section class="dw-sec">
                <h4>今日在岗</h4>
                <ul v-if="pickedNode.people.length" class="dw-rows">
                  <li v-for="p in pickedNode.people" :key="p.name">
                    <span>{{ p.name }}</span
                    ><b>{{ p.count }}</b>
                  </li>
                </ul>
                <p v-else class="dw-nil">今日无人作业</p>
              </section>

              <!-- 告警 -->
              <section v-if="pickedNode.alerts.length" class="dw-sec">
                <h4>告警</h4>
                <ul class="dw-alerts">
                  <li
                    v-for="(a, i) in pickedNode.alerts"
                    :key="i"
                    :class="`a-${a.level}`"
                  >
                    {{ a.text }}
                  </li>
                </ul>
              </section>
            </div>

            <footer class="dw-foot">
              <button
                type="button"
                class="btn"
                @click="router.push(DETAIL_PAGE[pickedNode.key].path)"
              >
                去 {{ DETAIL_PAGE[pickedNode.key].name }}
                <IconifyIconOffline icon="ph/arrow-right" />
              </button>
            </footer>
          </aside>
        </transition>
      </div>

      <!-- 右栏 -->
      <aside class="rail">
        <section class="card">
          <h3>
            告警<span v-if="allAlerts.length" class="n">{{
              allAlerts.length
            }}</span>
          </h3>
          <ul v-if="alertsShown.length" class="alerts">
            <li v-for="(a, i) in alertsShown" :key="i" :class="`a-${a.level}`">
              <span class="a-node">{{ a.node }}</span>
              <span class="a-text">{{ a.text }}</span>
            </li>
          </ul>
          <p v-else class="empty">四个工位都没有告警</p>
          <p v-if="alertsRest" class="more">还有 {{ alertsRest }} 条未显示</p>
        </section>

        <section class="card">
          <h3>在岗</h3>
          <ul class="people">
            <li v-for="n in nodes" :key="n.key">
              <span class="p-node">{{ n.name }}</span>
              <span v-if="n.people.length" class="p-list">
                <span
                  v-for="p in n.people.slice(0, 4)"
                  :key="p.name"
                  class="p-one"
                >
                  {{ p.name }}<i>{{ p.count }}</i>
                </span>
                <span v-if="n.people.length > 4" class="p-rest"
                  >+{{ n.people.length - 4 }}</span
                >
              </span>
              <span v-else class="p-none">今日无人作业</span>
            </li>
          </ul>
        </section>

        <section class="card card-feed">
          <h3>实时事件</h3>
          <ul v-if="flowShown.length" class="feed">
            <li v-for="(e, i) in flowShown" :key="i" :class="`e-${e.node}`">
              <span class="e-at">{{ evTime(e.at) }}</span>
              <span class="e-label">{{ e.label }}</span>
              <span v-if="e.ref" class="e-ref">{{ e.ref }}</span>
            </li>
          </ul>
          <p v-else class="empty">还没有任何作业记录</p>
          <p v-if="flowRest" class="more">还有 {{ flowRest }} 条未显示</p>
        </section>
      </aside>
    </main>

    <!-- 口径:不写出来这些数一定会被误读,所以它跟着返回体一起来,不是可选装饰 -->
    <footer class="notes" :class="{ 'is-open': notesOpen }">
      <button
        type="button"
        class="notes-toggle"
        @click="notesOpen = !notesOpen"
      >
        <IconifyIconOffline
          :icon="notesOpen ? 'ph/caret-down' : 'ph/caret-right'"
        />
        口径说明({{ (data?.notes ?? []).length }} 条)
      </button>
      <span v-if="!notesOpen" class="notes-peek">{{
        (data?.notes ?? [])[0]
      }}</span>
      <template v-else>
        <span v-for="(n, i) in data?.notes ?? []" :key="i">{{ n }}</span>
      </template>
    </footer>
  </div>
</template>

<style scoped lang="scss">
/* 🔴 整套深色 token 收在 .twin 这个局部作用域上,亮色下天然就是深的,
   主题切换打不乱它(做法同 lunch-roulette)。不去改任何全局 :root token。 */
.twin {
  --tw-bg: #0b1018;
  --tw-panel: #121a25;
  --tw-panel-2: #161f2c;
  --tw-line: #223044;
  --tw-ink: #e6edf6;
  --tw-ink-2: #9fb0c6;
  --tw-ink-3: #6f8299;
  --tw-ok: #35d29c;
  --tw-warn: #f2b23c;
  --tw-danger: #ff5f52;
  --tw-void: #9b8ede;
  --tw-brand: #4aa8ff;
  --tw-fs: 1;

  display: flex;
  flex-direction: column;
  gap: 10px;
  height: calc(100vh - 150px);
  min-height: 520px;
  padding: 12px 14px 10px;
  overflow: hidden;
  font-size: calc(14px * var(--tw-fs));
  color: var(--tw-ink);
  background: var(--tw-bg);
  border-radius: 16px;
}

/* 暗色下页面底也近黑,机身不比页面亮一档会整块糊进背景 */
html.dark .twin {
  --tw-bg: #080c12;
  --tw-panel: #141d29;
  --tw-line: #2a3a50;
}

/* 大屏模式的字号倍率由 fsScale 内联给上去(屏够宽才放大),这里只管全屏时的尺寸。
   🔴 高度不能在这里写 100vh —— 浏览器拒绝全屏时(iframe / 权限)会走降级分支,
      那时这一页**仍然在应用布局里**(上面还有导航栏和标签栏),100vh 会把整块
      往下顶出视口(实测溢出约 90px,底部口径栏被切掉)。真全屏由下面那条负责。 */
.twin:fullscreen {
  height: 100vh;
  border-radius: 0;
}

/* ── 顶栏 ──────────────────────────────────────────────────────── */
.top {
  display: flex;
  gap: 16px;
  align-items: center;
  padding: 8px 12px;
  background: var(--tw-panel);
  border: 1px solid var(--tw-line);
  border-radius: 12px;
}

.top-id {
  display: flex;
  gap: 8px;
  align-items: center;
  white-space: nowrap;
}

.top-icon {
  font-size: calc(20px * var(--tw-fs));
  color: var(--tw-brand);
}

.top-title {
  font-size: calc(16px * var(--tw-fs));
  font-weight: 650;
}

.top-sub {
  font-size: calc(12px * var(--tw-fs));
  color: var(--tw-ink-3);
}

.verdict {
  display: flex;
  flex: 1;
  gap: 10px;
  align-items: center;
  min-width: 0;
  padding: 6px 12px;
  border: 1px solid transparent;
  border-radius: 9px;
}

.verdict-tag {
  padding: 2px 8px;
  font-size: calc(12px * var(--tw-fs));
  font-weight: 700;
  border-radius: 5px;
}

/* 🔴 这句话是整页的结论,**宁可换行也不许被省略号切掉尾巴** ——
   尾巴恰好是那个关键的小时数。窄屏下让它占两行,别吞。 */
.verdict-text {
  font-size: calc(16px * var(--tw-fs));
  font-weight: 620;
  line-height: 1.25;
}

.v-danger {
  background: rgb(255 95 82 / 12%);
  border-color: rgb(255 95 82 / 35%);
}
.v-danger .verdict-tag {
  color: #2a0d0b;
  background: var(--tw-danger);
}
.v-warn {
  background: rgb(242 178 60 / 12%);
  border-color: rgb(242 178 60 / 32%);
}
.v-warn .verdict-tag {
  color: #2a2008;
  background: var(--tw-warn);
}
.v-ok {
  background: rgb(53 210 156 / 10%);
  border-color: rgb(53 210 156 / 28%);
}
.v-ok .verdict-tag {
  color: #04231a;
  background: var(--tw-ok);
}
.v-loading .verdict-tag {
  color: var(--tw-bg);
  background: var(--tw-brand);
}

.v-idle .verdict-tag {
  color: var(--tw-bg);
  background: var(--tw-ink-3);
}
.v-void {
  background: rgb(155 142 222 / 12%);
  border-color: rgb(155 142 222 / 32%);
}
.v-void .verdict-tag {
  color: #16112b;
  background: var(--tw-void);
}

.top-right {
  display: flex;
  gap: 10px;
  align-items: center;
  white-space: nowrap;
}

.top-since {
  font-size: calc(12px * var(--tw-fs));
  color: var(--tw-ink-3);
}

.top-idle {
  font-size: calc(13.5px * var(--tw-fs));
  color: var(--tw-ink-2);
}

.top-fail {
  font-size: calc(13.5px * var(--tw-fs));
  color: var(--tw-danger);
}

.btn {
  display: inline-flex;
  gap: 5px;
  align-items: center;
  padding: 6px 11px;
  font-size: calc(13.5px * var(--tw-fs));
  color: var(--tw-ink);
  cursor: pointer;
  background: var(--tw-panel-2);
  border: 1px solid var(--tw-line);
  border-radius: 8px;
}

.btn:hover {
  border-color: var(--tw-brand);
}
.btn:disabled {
  cursor: default;
  opacity: 0.5;
}
.btn-big {
  color: var(--tw-brand);
  border-color: rgb(74 168 255 / 40%);
}

/* ── 主体 ──────────────────────────────────────────────────────── */
/* 🔴 面板放**右侧**,不放底部。
   这条随场景一起改过两次,判据是**场景的宽高比**:
   - 旧的扁平场景(四个台子一字排开)约 6:1 → 面板放底部才不被宽度卡死
   - 现在是一座 26×26m 的厂房,等距投影后约 1.8:1(等距下任何矩形都是 1:0.45)
     → 面板放底部会让舞台变成 2.95:1,高度卡死 U,场景只占宽度的 45%
   放回右侧后舞台约 1.5:1,U 由宽度决定,场景才铺得开。 */
.body {
  display: flex;
  flex: 1;
  gap: 10px;
  min-height: 0;
}

.stage {
  position: relative;
  flex: 1;

  /* 🔴 min-height:0 不能少 —— flex 项默认 min-height:auto,里面那张和容器等高的
     SVG 会反过来把它撑住,于是量到的高度是「上一轮的高度」,越量越不准。 */
  min-width: 0;
  min-height: 0;
  overflow: hidden;
  background: radial-gradient(
    120% 90% at 50% 18%,
    #16202e 0%,
    var(--tw-bg) 72%
  );
  border: 1px solid var(--tw-line);
  border-radius: 12px;
}

.scene {
  display: block;
}

/* 立方体三个面:三档明度冒充光照 */
.face-top {
  filter: none;
}
.f-box.face-top,
.f-box.face-side,
.f-box.face-front {
  stroke: rgb(255 214 140 / 45%);
  stroke-width: 0.6;
}

.f-box.face-top {
  fill: #e8b05f;
}
.f-box.face-side {
  fill: #ab7a37;
}
.f-box.face-front {
  fill: #7d5827;
}
.f-box-warm.face-top {
  fill: #d3a24c;
}
.f-box-warm.face-side {
  fill: #97722f;
}
.f-box-warm.face-front {
  fill: #6d5122;
}
.f-box-hot.face-top {
  fill: #c9765a;
}
.f-box-hot.face-side {
  fill: #8e4938;
}
.f-box-hot.face-front {
  fill: #693128;
}

.f-plat-ok.face-top {
  fill: #18332e;
}
.f-plat-ok.face-side {
  fill: #102422;
}
.f-plat-ok.face-front {
  fill: #0c1b19;
}
.f-plat-warn.face-top {
  fill: #2e2b1e;
}
.f-plat-warn.face-side {
  fill: #1f1e15;
}
.f-plat-warn.face-front {
  fill: #171610;
}
.f-plat-danger.face-top {
  fill: #362022;
}
.f-plat-danger.face-side {
  fill: #251719;
}
.f-plat-danger.face-front {
  fill: #1b1113;
}
.f-plat-idle.face-top {
  fill: #1a2432;
}
.f-plat-idle.face-side {
  fill: #121a25;
}
.f-plat-idle.face-front {
  fill: #0d141d;
}
.f-plat-void.face-top {
  fill: #241f33;
}
.f-plat-void.face-side {
  fill: #191526;
}
.f-plat-void.face-front {
  fill: #110f1a;
}

.f-person.face-top {
  fill: #5ad7bb;
}
.f-person.face-side {
  fill: #34a68d;
}
.f-person.face-front {
  fill: #26816e;
}
.f-person-head.face-top {
  fill: #7fe6cf;
}
.f-person-head.face-side {
  fill: #48bda2;
}
.f-person-head.face-front {
  fill: #2f9683;
}

/* 布景与数据货的区分。
   🔴 早先的做法是把布景**整体刷成冷灰蓝**,数据走暖琥珀 —— 结果仓库看着是空的、
      发灰,一百多板货像废弃库房。用户直接否了。
   现在换个办法:布景也是暖色的货(仓库本来就该是满的),但**压暗、去饱和**,
   数据货则**更亮、更饱和,并且描一圈暖色轮廓** —— 靠明度和轮廓拉开层次,
   不靠把整座仓库刷灰。 */
.hall-floor {
  fill: #121a24;
  stroke: rgb(120 170 230 / 9%);
}

.lightpool {
  fill: rgb(150 190 255 / 4%);
}

.aisle-paint {
  fill: rgb(232 176 95 / 7%);
  stroke: rgb(232 176 95 / 16%);
}

.zone-paint {
  fill: rgb(232 176 95 / 9%);
  stroke: rgb(232 176 95 / 30%);
  stroke-dasharray: 3 3;
}

.dock-apron {
  fill: #0f161f;
  stroke: rgb(120 170 230 / 8%);
}

.f-wall.face-top {
  fill: #1d2835;
}
.f-wall.face-side {
  fill: #151e28;
}
.f-wall.face-front {
  fill: #0f161e;
}
.f-col.face-top {
  fill: #2b3a4b;
}
.f-col.face-side {
  fill: #1e2a37;
}
.f-col.face-front {
  fill: #161f29;
}
.f-truss.face-top {
  fill: #2f3f52;
}
.f-truss.face-side {
  fill: #212d3b;
}
.f-truss.face-front {
  fill: #18212b;
}
.f-lamp.face-top {
  fill: #cfe4ff;
}
.f-lamp.face-side {
  fill: #7f9ec4;
}
.f-lamp.face-front {
  fill: #5d7796;
}
.f-rack.face-top {
  fill: #47536b;
}
.f-rack.face-side {
  fill: #303a4e;
}
.f-rack.face-front {
  fill: #232b3a;
}

/* 布景存货:冷灰蓝,明确区别于数据货的琥珀 */
.f-stock.face-top {
  fill: #9c7a46;
}
.f-stock.face-side {
  fill: #6d5430;
}
.f-stock.face-front {
  fill: #4e3c23;
}
.f-pallet.face-top {
  fill: #8a6d3f;
}
.f-pallet.face-side {
  fill: #634d2c;
}
.f-pallet.face-front {
  fill: #47371f;
}
.f-door.face-top {
  fill: #35485e;
}
.f-door.face-side {
  fill: #243240;
}
.f-door.face-front {
  fill: #1a242f;
}
.f-wheel.face-top {
  fill: #1c232b;
}
.f-wheel.face-side {
  fill: #141a20;
}
.f-wheel.face-front {
  fill: #0e1317;
}
.f-belt-leg.face-top {
  fill: #33445a;
}
.f-belt-leg.face-side {
  fill: #233144;
}
.f-belt-leg.face-front {
  fill: #18222f;
}

/* 下钻场景里每一格的标签 */
.cell-void {
  position: absolute;
  top: 46%;
  left: 50%;
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-width: 520px;
  text-align: center;
  transform: translate(-50%, -50%);
}

.cell-void .cv-t {
  font-size: 15px;
  font-weight: 600;
  color: rgb(226 232 240 / 78%);
}

.cell-void .cv-s {
  font-size: 13.5px;
  line-height: 1.6;
  color: rgb(148 163 184 / 78%);
}

.cell-tag {
  position: absolute;
  display: flex;
  flex-direction: column;
  gap: 1px;
  padding: 4px 8px;
  font-size: calc(13.5px * var(--tw-fs));
  line-height: 1.35;
  white-space: nowrap;
  background: rgb(12 18 27 / 78%);
  border: 1px solid var(--tw-line);
  border-radius: 7px;
  transform: translate(-50%, -100%);
}

.cell-tag.is-idle {
  color: var(--tw-ink-3);
  border-style: dashed;
}

.ct-name {
  font-size: calc(14px * var(--tw-fs));
  font-weight: 650;
  color: var(--tw-ink);
}

.cell-tag.is-idle .ct-name {
  color: var(--tw-ink-2);
}

.ct-line {
  color: var(--tw-ink-2);
}

.ct-danger {
  border-color: rgb(255 95 82 / 55%);
}

.ct-warning {
  border-color: rgb(242 178 60 / 45%);
}

.ct-brand {
  border-color: rgb(74 168 255 / 40%);
}

/* 每格的地面位:空的用虚线,有货的染色 */
.cell-floor {
  fill: rgb(255 255 255 / 4%);
  stroke: rgb(120 170 230 / 18%);
}

.cell-empty {
  fill: none;
  stroke-dasharray: 4 4;
}

.cell-brand {
  fill: rgb(74 168 255 / 8%);
  stroke: rgb(74 168 255 / 30%);
}

.cell-warning {
  fill: rgb(242 178 60 / 9%);
  stroke: rgb(242 178 60 / 34%);
}

.cell-danger {
  fill: rgb(255 95 82 / 10%);
  stroke: rgb(255 95 82 / 38%);
}

.cell-success {
  fill: rgb(53 210 156 / 9%);
  stroke: rgb(53 210 156 / 32%);
}

.leader {
  stroke: rgb(120 170 230 / 32%);
  stroke-dasharray: 3 4;
  stroke-width: 1;
}

.aisle-tag,
.zone-name {
  font-size: calc(13.5px * var(--tw-fs));
  fill: var(--tw-ink-3);
}

.f-truck.face-top {
  fill: #3a4a5e;
}
.f-truck.face-side {
  fill: #27333f;
}
.f-truck.face-front {
  fill: #1c2530;
}
.f-truck-cab.face-top {
  fill: #4b6076;
}
.f-truck-cab.face-side {
  fill: #32414f;
}
.f-truck-cab.face-front {
  fill: #232e39;
}
.f-bench.face-top {
  fill: #223243;
}
.f-bench.face-side {
  fill: #182533;
}
.f-bench.face-front {
  fill: #111b26;
}
.f-bench-top.face-top {
  fill: #35506b;
}
.f-bench-top.face-side {
  fill: #24374a;
}
.f-bench-top.face-front {
  fill: #1a2836;
}
.f-shelf.face-top {
  fill: #26313d;
}
.f-shelf.face-side {
  fill: #1a232c;
}
.f-shelf.face-front {
  fill: #131a21;
}
.f-shelf-post.face-top {
  fill: #33414f;
}
.f-shelf-post.face-side {
  fill: #232d38;
}
.f-shelf-post.face-front {
  fill: #19212a;
}
.f-dock-door.face-top {
  fill: #2c3947;
}
.f-dock-door.face-side {
  fill: #1e2833;
}
.f-dock-door.face-front {
  fill: #151d25;
}

.dock {
  fill: #1a232d;
  stroke: rgb(120 170 230 / 10%);
}

.shadow-soft {
  fill: rgb(0 0 0 / 22%);
}

.shadow {
  fill: rgb(0 0 0 / 34%);
}
.zone {
  fill: rgb(255 255 255 / 3%);
  stroke: rgb(255 255 255 / 8%);
}
.zone-danger {
  fill: rgb(255 95 82 / 9%);
  stroke: rgb(255 95 82 / 30%);
}
.zone-warn {
  fill: rgb(242 178 60 / 8%);
  stroke: rgb(242 178 60 / 26%);
}
.zone-void {
  fill: rgb(155 142 222 / 7%);
  stroke-dasharray: 5 4;
  stroke: rgb(155 142 222 / 40%);
}

/* 取不到 = 虚线幽灵,和「没有货」长得完全不一样 */
.ghost {
  fill: rgb(155 142 222 / 8%);
  stroke: var(--tw-void);
  stroke-dasharray: 5 4;
  stroke-width: 1.3;
}

.floor {
  fill: #131c27;
  stroke: rgb(120 170 230 / 12%);
}

.grid {
  fill: none;
  stroke: rgb(120 170 230 / 7%);
  stroke-width: 1;
}

.belt {
  fill: #1b2634;
  stroke: rgb(255 255 255 / 7%);
}
.belt-dead {
  fill: #141c27;
}

.belt-label {
  font-size: calc(13.5px * var(--tw-fs));
  text-anchor: middle;
  fill: var(--tw-ink-3);
}

.belt-num {
  font-weight: 700;
  fill: var(--tw-ok);
}
/* 取不到 / 读取中:紫色虚线下划线,与「真的是 0」的灰色实心字分得开 */
.belt-nil {
  font-weight: 700;
  fill: var(--tw-void);
  text-decoration: underline dashed;
}

.belt-zero {
  font-weight: 700;
  fill: var(--tw-ink-3);
}

/* 只动 transform / opacity —— 没有任何 filter / blur 动画 */
.belt-box {
  transform-box: view-box;
  will-change: transform, opacity;
  animation-name: lane;
  animation-timing-function: linear;
  animation-iteration-count: infinite;
}

@keyframes lane {
  0% {
    opacity: 0;
    transform: translate(0, 0);
  }
  12%,
  88% {
    opacity: 1;
  }
  100% {
    opacity: 0;
    transform: translate(var(--dx), var(--dy));
  }
}

/* ── HUD ───────────────────────────────────────────────────────── */
.sign {
  position: absolute;
  top: 0;
  font: inherit;
  color: inherit;
  text-align: left;
  cursor: pointer;

  /* 🔴 四张卡等高:锚点对齐的是底边,高度不一样的话顶边和头条数就错位,
     「横着扫过去比大小」当场失效。min-height 跟着字号一起缩放。
     宽度**不在这里写** —— 它要跟着工位间距走,由 signWidth() 算好内联给上去。
     🔴 **瘦身 + 半透明**:场景现在是一座仓库,四块不透明黑板悬在正中央会把
     「几个方块一字排开」那个观感原样装回来,还挡住后面的货架。明细都在抽屉里,
     牌子上只留「哪个工位 / 等了多久 / 在制多少」。 */
  min-height: calc(74px * var(--tw-fs));
  padding: 8px 10px;
  background: rgb(12 18 27 / 74%);
  border: 1px solid rgb(120 170 230 / 32%);
  border-radius: 8px;
  transform: translateX(-50%);
}

.s-danger {
  border-color: rgb(255 95 82 / 55%);
}
.s-warn {
  border-color: rgb(242 178 60 / 45%);
}
.s-void {
  border-color: rgb(155 142 222 / 50%);
  border-style: dashed;
}

.sign-head {
  display: flex;
  gap: 6px;
  align-items: center;
  margin-bottom: 4px;
}

.sign-name {
  font-size: calc(15px * var(--tw-fs));
  font-weight: 650;
}

.sign-flag {
  padding: 1px 6px;
  margin-left: auto;
  font-size: calc(11.5px * var(--tw-fs));
  font-weight: 700;
  border-radius: 4px;
}

.f-danger {
  color: #2a0d0b;
  background: var(--tw-danger);
}
.f-idle {
  color: var(--tw-bg);
  background: var(--tw-ink-3);
}
.f-void {
  color: #16112b;
  background: var(--tw-void);
}

/* 🔴 卡片的每一行都给固定高度、禁止折行 —— 卡宽是跟着工位间距变的,
   一旦内容换行,四张卡高度就不一样,而锚点对齐的是底边,于是顶边和头条数
   全部错位,「横着扫过去比大小」当场失效(实测 205px vs 177px)。 */
.sign-hero {
  display: flex;
  gap: 4px;
  align-items: baseline;
  justify-content: space-between;
  height: calc(30px * var(--tw-fs));
  overflow: hidden;
  white-space: nowrap;
}

.hero-num {
  font-size: calc(21px * var(--tw-fs));
  font-weight: 700;
  line-height: 1.1;
}

.hero-cap {
  font-size: calc(13.5px * var(--tw-fs));
  color: var(--tw-ink-3);
}

.hero-idle {
  font-size: calc(19px * var(--tw-fs));
  font-weight: 650;
  color: var(--tw-ink-2);
}

/* 「取不到」不许是全屏最小最暗的字 —— 它是最要紧的那条信息 */
.hero-void {
  font-size: calc(19px * var(--tw-fs));
  font-weight: 700;
  color: var(--tw-void);
  text-decoration: underline dashed;
  text-underline-offset: 4px;
}

.sign-wip {
  height: calc(26px * var(--tw-fs));
  margin-top: 2px;
  overflow: hidden;
  font-size: calc(14px * var(--tw-fs));
  color: var(--tw-ink-2);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sign-wip b {
  font-size: calc(16px * var(--tw-fs));
  color: var(--tw-ink);
}

.over {
  margin-left: 5px;
  font-size: calc(11.5px * var(--tw-fs));
  color: var(--tw-warn);
}

.nil {
  color: var(--tw-void);
}

/* 进 / 出 一行,时效一行 —— 固定两行,内容多寡不影响卡片高度 */
.sign-io {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 9px;
  height: calc(46px * var(--tw-fs));
  margin-top: 3px;
  overflow: hidden;
  font-size: calc(13.5px * var(--tw-fs));
  color: var(--tw-ink-2);
  white-space: nowrap;
}

.sign-io b {
  color: var(--tw-ink);
}
/* 时效自成一行(flex-basis 100% 把它挤到第二行) */
.io-t {
  flex: 0 0 100%;
  color: var(--tw-ink-3);
}

.sign-err {
  margin-top: 4px;
  overflow: hidden;
  font-size: calc(12px * var(--tw-fs));
  color: var(--tw-void);
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 图例是这套等距编码的**解码器**:不认识「垛高代表什么」「虚线是什么」,
   整个场景就是装饰。所以它横排在舞台底边、字号照业务内容给,
   而且**任何尺寸下都不许隐藏**(窄了就换行)。 */
.legend {
  position: absolute;
  right: 10px;
  bottom: 6px;
  left: 10px;
  display: flex;
  flex-wrap: wrap;
  gap: 4px 18px;
  justify-content: flex-end;
  font-size: calc(13.5px * var(--tw-fs));
  color: var(--tw-ink-3);
}

.legend span {
  display: flex;
  gap: 5px;
  align-items: center;
  justify-content: flex-end;
}

.lg {
  width: 10px;
  height: 10px;
  border-radius: 2px;
}
.lg-box {
  background: #c69651;
}
.lg-ghost {
  border: 1.4px dashed var(--tw-void);
}
.lg-idle {
  border: 1.4px solid var(--tw-line);
}

/* ── 下钻抽屉 ──────────────────────────────────────────────────── */
/* 🔴 **推挤式,不是覆盖式** —— 覆盖式会把最右边那个工位整个盖住
   (点收货就看不见入库了)。抽屉做成 .stage 的兄弟节点,一开场景自动收窄,
   U 由 measure() 自己重算,四个工位始终看得见。 */
.stage-row {
  display: flex;
  flex: 1;
  gap: 10px;
  min-width: 0;
  min-height: 0;
}

.drawer {
  display: flex;
  flex: 0 0 calc(310px * var(--tw-fs));
  flex-direction: column;
  min-height: 0;
  background: rgb(14 21 31 / 97%);
  border: 1px solid var(--tw-line);
  border-radius: 12px;
}

.drawer-enter-active,
.drawer-leave-active {
  transition:
    transform 0.18s ease,
    opacity 0.18s ease;
}

.drawer-enter-from,
.drawer-leave-to {
  flex-basis: 0;
  opacity: 0;
}

.dw-head {
  display: flex;
  gap: 7px;
  align-items: center;
  padding: 9px 11px;
  border-bottom: 1px solid var(--tw-line);
}

.dw-title {
  font-size: calc(15px * var(--tw-fs));
  font-weight: 650;
}

.dw-sub {
  font-size: calc(13.5px * var(--tw-fs));
  color: var(--tw-ink-2);
}

.dw-x {
  display: flex;
  margin-left: auto;
  color: var(--tw-ink-3);
  cursor: pointer;
  background: none;
  border: 0;
}

.dw-x:hover {
  color: var(--tw-ink);
}

.dw-body {
  flex: 1;
  padding: 4px 11px 8px;
  overflow-y: auto;
}

.dw-sec {
  padding: 8px 0;
  border-bottom: 1px solid rgb(255 255 255 / 5%);
}

.dw-sec h4 {
  margin: 0 0 6px;
  font-size: calc(13.5px * var(--tw-fs));
  font-weight: 600;
  color: var(--tw-ink-3);
}

.dw-bars,
.dw-rows,
.dw-alerts {
  padding: 0;
  margin: 0;
  list-style: none;
}

.dw-bars li {
  display: flex;
  gap: 7px;
  align-items: center;
  padding: 2px 0;
  font-size: calc(14px * var(--tw-fs));
}

.b-label {
  flex: 0 0 calc(76px * var(--tw-fs));
  overflow: hidden;
  color: var(--tw-ink-2);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.b-track {
  flex: 1;
  height: 7px;
  overflow: hidden;
  background: rgb(255 255 255 / 7%);
  border-radius: 4px;
}

.b-track i {
  display: block;
  height: 100%;
  background: var(--tw-ink-3);
  border-radius: 4px;
}

.b-brand .b-track i {
  background: var(--tw-brand);
}
.b-success .b-track i {
  background: var(--tw-ok);
}
.b-warning .b-track i {
  background: var(--tw-warn);
}
.b-danger .b-track i {
  background: var(--tw-danger);
}

.b-val {
  flex: 0 0 auto;
  min-width: calc(30px * var(--tw-fs));
  font-weight: 650;
  text-align: right;
}

.dw-rows li {
  display: flex;
  gap: 8px;
  justify-content: space-between;
  padding: 3px 0;
  font-size: calc(14px * var(--tw-fs));
  color: var(--tw-ink-2);
}

.dw-rows li b {
  color: var(--tw-ink);
}

.dw-alerts li {
  padding: 3px 0 3px 9px;
  font-size: calc(14px * var(--tw-fs));
  line-height: 1.45;
  border-left: 3px solid var(--tw-ink-3);
}

.dw-alerts li.a-danger {
  border-left-color: var(--tw-danger);
}
.dw-alerts li.a-warn {
  border-left-color: var(--tw-warn);
}

.dw-nil {
  margin: 0;
  font-size: calc(13.5px * var(--tw-fs));
  color: var(--tw-ink-3);
}

.dw-foot {
  padding: 8px 11px;
  border-top: 1px solid var(--tw-line);
}

.dw-foot .btn {
  justify-content: center;
  width: 100%;
}

/* 选中的工位卡:描边提亮,让人知道抽屉说的是哪一个 */
.sign.is-picked {
  border-color: var(--tw-brand);
  box-shadow: 0 0 0 1px var(--tw-brand);
}

/* ── 右栏 ──────────────────────────────────────────────────────── */
.rail {
  display: flex;
  flex: 0 0 calc(306px * var(--tw-fs));
  flex-direction: column;
  gap: 10px;
  min-height: 0;
}

.rail > .card {
  min-height: 0;
}

/* 事件流最长,让它吃掉剩下的高度 */
.rail > .card-feed {
  flex: 1;
}

.card {
  display: flex;
  flex-direction: column;
  min-height: 0;
  padding: 9px 11px;
  background: var(--tw-panel);
  border: 1px solid var(--tw-line);
  border-radius: 12px;
}

.card-feed {
  flex: 1;
  overflow: hidden;
}

.card h3 {
  display: flex;
  gap: 6px;
  align-items: center;
  margin: 0 0 6px;
  font-size: calc(14px * var(--tw-fs));
  font-weight: 650;
  color: var(--tw-ink-2);
}

.card h3 .n {
  padding: 0 6px;
  font-size: calc(12px * var(--tw-fs));
  color: var(--tw-bg);
  background: var(--tw-ink-2);
  border-radius: 9px;
}

.alerts,
.people,
.feed {
  padding: 0;
  margin: 0;
  overflow-y: auto;
  list-style: none;
}

.alerts li {
  display: flex;
  gap: 7px;
  padding: 4px 0;
  font-size: calc(14px * var(--tw-fs));
  line-height: 1.45;
  border-bottom: 1px solid rgb(255 255 255 / 4%);
}

.a-node {
  flex: 0 0 auto;
  padding: 1px 6px;
  font-size: calc(13.5px * var(--tw-fs));
  border-radius: 4px;
}

.a-danger .a-node {
  color: #2a0d0b;
  background: var(--tw-danger);
}
.a-warn .a-node {
  color: #2a2008;
  background: var(--tw-warn);
}
.a-info .a-node {
  color: var(--tw-bg);
  background: var(--tw-ink-3);
}
.a-text {
  flex: 1;
}

.people li {
  display: flex;
  gap: 8px;
  align-items: baseline;
  padding: 4px 0;
  font-size: calc(14px * var(--tw-fs));
}

.p-node {
  flex: 0 0 calc(46px * var(--tw-fs));
  color: var(--tw-ink-2);
}
.p-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.p-one {
  color: var(--tw-ink);
}
.p-one i {
  margin-left: 3px;
  font-style: normal;
  color: var(--tw-ok);
}
.p-rest,
.p-none {
  color: var(--tw-ink-3);
}

.feed li {
  display: flex;
  gap: 7px;
  align-items: baseline;
  padding: 3px 0;
  font-size: calc(14px * var(--tw-fs));
  line-height: 1.4;
}

.e-at {
  flex: 0 0 auto;
  font-family: var(--font-mono, ui-monospace, monospace);
  font-size: calc(12px * var(--tw-fs));
  color: var(--tw-ink-3);
}

.e-label {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.e-ref {
  font-size: calc(13.5px * var(--tw-fs));
  color: var(--tw-ink-3);
}
.e-receiving .e-label {
  color: #9ad0ff;
}
.e-qc .e-label {
  color: #ffd08a;
}
.e-assembly .e-label {
  color: #a8e6c8;
}
.e-inbound .e-label {
  color: #cbb6ff;
}

.empty,
.more {
  margin: 4px 0 0;
  font-size: calc(13.5px * var(--tw-fs));
  color: var(--tw-ink-3);
}

/* 🔴 宁可写「还有 N 条」也不许把句子从中间切断 —— 告警是这页唯一让人去做事的内容 */
.more {
  color: var(--tw-warn);
}

/* ── 口径 ──────────────────────────────────────────────────────── */
.notes {
  display: flex;

  /* 折叠时必须单行:换行会被 max-height 切掉半行,看着像坏了 */
  flex-wrap: nowrap;
  gap: 4px 16px;
  align-items: baseline;
  max-height: calc(34px * var(--tw-fs));
  padding: 6px 10px;
  overflow: hidden;
  transition: max-height 0.18s ease;
  font-size: calc(13.5px * var(--tw-fs));
  line-height: 1.5;
  color: var(--tw-ink-3);
  background: var(--tw-panel);
  border: 1px solid var(--tw-line);
  border-radius: 10px;
}

.notes.is-open {
  flex-wrap: wrap;
  align-items: baseline;
  max-height: calc(150px * var(--tw-fs));
  overflow-y: auto;
}

/* 🔴 高度写死:全局 button 样式会把它撑到 38px,顶破折叠态那一行 */
.notes-toggle {
  display: inline-flex;
  flex: 0 0 auto;
  gap: 4px;
  align-items: center;
  height: calc(20px * var(--tw-fs));
  min-height: 0;
  padding: 0;
  font: inherit;
  font-size: calc(13.5px * var(--tw-fs));
  line-height: 1.2;
  color: var(--tw-ink-2);
  cursor: pointer;
  background: none;
  border: 0;
}

.notes-toggle:hover {
  color: var(--tw-ink);
}

/* 折叠时只露第一条,单行省略 —— 但口径本身一条都没少,展开就在 */
.notes-peek {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 可访问性不是风格,「忽略风格限制」不豁免它 */
@media (prefers-reduced-motion: reduce) {
  .belt-box {
    animation: none !important;
    opacity: 0.85;
  }
}

/* 🔴 窄屏只收窄右栏,**绝不隐藏图例** —— 屏幕越小越需要那个解码器,
   把它藏掉等于让人对着一堆没有单位的裸数字猜。窄了就让它换行。 */
@media (width <= 1500px) {
  /* 装饰性副标题让位给结论 */
  .top-sub {
    display: none;
  }
}

@media (width <= 1280px) {
  .rail {
    flex-basis: calc(262px * var(--tw-fs));
  }
}
</style>
