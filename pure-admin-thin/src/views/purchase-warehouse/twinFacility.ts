/**
 * 仓库设施的几何 —— 厂房、货架阵列、月台、输送线、地面涂装。
 *
 * 纯函数、纯数据:返回一堆「世界坐标 + 尺寸 + 色调」的盒子与地块,
 * 由页面统一投影成 SVG。抽出来是为了**能被单测钉住**(尺度、图元数、深度键)。
 *
 * ## 🔴 1 个世界单位 = 1 米
 *
 * 旧版不是这样:以人的身高反推出来 1 单位 ≈ 2.07m,于是「货箱」实际 1.29m 宽、
 * 「货架」只有 1.62m 高 —— **比人还矮**。画面因此是「几个大方块摆在小架子旁边」,
 * 再加多少道具也不像仓库。这一版一律按真实米数给,以人 1.7m 为尺子对齐。
 *
 * ## 🔴 深度键必须逐格给,不能整排共用一个
 *
 * 画家算法按 `x + y` 从远到近画。一整排 15m 长的横梁如果只用「排的远端」当键,
 * 它会被排到这排所有货物**之后**绘制,于是横梁画在货物正面上,像用尺子划花了。
 * 所以横梁、屋架一律**按格 / 按跨拆开**,每段用自己的位置当键。
 *
 * ## 🔴 布景和数据必须在颜色上分开
 *
 * 货架上的存量货是**布景**(几十块),工位上的货垛才是**数据**(几块)。
 * 两者用同一种棕色的话,数据会被布景按 3:1 淹掉。所以布景走冷灰蓝、
 * 数据走暖琥珀,一眼分得开谁在动。
 */

export interface Box {
  x: number;
  y: number;
  z: number;
  w: number;
  d: number;
  h: number;
  tone: string;
}

export interface Slab {
  x: number;
  y: number;
  w: number;
  d: number;
  z: number;
  cls: string;
}

export interface Label {
  x: number;
  y: number;
  z: number;
  text: string;
  cls: string;
}

export interface Facility {
  boxes: Box[];
  slabs: Slab[];
  labels: Label[];
}

/* ── 真实尺寸(米)。以人为尺子,别随手改。 ──────────────────────────── */

export const PERSON_H = 1.7;
/** 国标托盘 1200×1000。 */
export const PALLET = { w: 1.2, d: 1.0, h: 0.14 };
/** 标准纸箱。人 = 5 个箱子高 —— 旧版是 1.8 倍,那是「像矮桩」的根因。 */
export const CARTON = { w: 0.5, d: 0.4, h: 0.34 };
/** 横梁式货架:立柱 5.25m(≈3 个人高)、货位宽 1.5m(放一板 1.2m 留间隙)、排深 1.1m。 */
export const RACK = {
  upright: 5.25,
  bay: 1.5,
  depth: 1.1,
  levels: [0.05, 1.65, 3.15, 4.65]
};
/** 厂房檐高。 */
export const EAVES = 6.5;
/** 工位间距(沿产线方向每轴 4m,实际地面距离 4√2 ≈ 5.7m)。 */
export const STEP = 4;

/** 厂房平面:正方形,**四个工位那条线正好是它的对角线**。 */
export const HALL = { x0: -7, y0: -19, size: 26 };

const T = {
  floorPaint: "paint",
  wall: "wall",
  column: "col",
  truss: "truss",
  rackSteel: "rack",
  /** 🔴 布景存货 —— 冷灰蓝,和数据货明显不同色 */
  stock: "stock",
  pallet: "pallet",
  truck: "truck",
  cab: "cab",
  belt: "belt",
  beltLeg: "belt-leg",
  fork: "fork"
};

/** 一块「货架上的存货」= 托盘 + 一垛货。布景色。 */
function stockPallet(x: number, y: number, z: number, tall: number): Box[] {
  return [
    { x, y, z, w: PALLET.w, d: PALLET.d, h: PALLET.h, tone: T.pallet },
    {
      x: x + 0.05,
      y: y + 0.05,
      z: z + PALLET.h,
      w: PALLET.w - 0.1,
      d: PALLET.d - 0.1,
      h: tall,
      tone: T.stock
    }
  ];
}

/* ── 厂房外壳 ──────────────────────────────────────────────────────── */

export function buildHall(): Facility {
  const boxes: Box[] = [];
  const slabs: Slab[] = [];
  const { x0, y0, size } = HALL;

  // 地面
  slabs.push({ x: x0, y: y0, w: size, d: size, z: 0, cls: "hall-floor" });

  // 🔴 只砌后面两堵墙(x=x0 与 y=y0)。另外两堵在观察者这一侧,砌了会把整个场景挡住。
  boxes.push({
    x: x0 - 0.3,
    y: y0,
    z: 0,
    w: 0.3,
    d: size,
    h: EAVES,
    tone: T.wall
  });
  boxes.push({
    x: x0,
    y: y0 - 0.3,
    z: 0,
    w: size,
    d: 0.3,
    h: EAVES,
    tone: T.wall
  });

  // 钢柱:沿两堵墙每 6.5m 一根
  for (let i = 0; i <= 4; i++) {
    const t = i * (size / 4);
    boxes.push({
      x: x0,
      y: y0 + t,
      z: 0,
      w: 0.34,
      d: 0.34,
      h: EAVES,
      tone: T.column
    });
    boxes.push({
      x: x0 + t,
      y: y0,
      z: 0,
      w: 0.34,
      d: 0.34,
      h: EAVES,
      tone: T.column
    });
  }

  // 屋架:后半场几榀,**逐跨拆开**给各自的深度键(整榀一个键会画到货物正面上)
  for (let r = 0; r < 4; r++) {
    const y = y0 + 3 + r * 5.5;
    for (let s = 0; s < 6; s++) {
      const x = x0 + 0.5 + s * 4;
      if (x + y > -2) continue; // 只在后半场,别横到前场挡视线
      boxes.push({
        x,
        y,
        z: EAVES - 0.5,
        w: 3.6,
        d: 0.22,
        h: 0.22,
        tone: T.truss
      });
    }
  }

  // 顶灯 + 地面光池
  for (let r = 0; r < 3; r++) {
    for (let c = 0; c < 3; c++) {
      const x = x0 + 5 + c * 8;
      const y = y0 + 5 + r * 8;
      if (x + y > 6) continue;
      boxes.push({
        x,
        y,
        z: EAVES - 1.1,
        w: 0.9,
        d: 0.3,
        h: 0.22,
        tone: "lamp"
      });
      slabs.push({
        x: x - 2.2,
        y: y - 2.2,
        w: 5.4,
        d: 5.4,
        z: 0.01,
        cls: "lightpool"
      });
    }
  }

  return { boxes, slabs, labels: [] };
}

/* ── 货架阵列 ──────────────────────────────────────────────────────── */

/**
 * 后场的托盘货架阵列。
 *
 * 排沿 x 方向,越往后(y 越小)越长 —— 因为产线是对角线,后方三角区更宽。
 * `fill` 是货位装载率:留出空位才像真仓库(满仓反而假)。
 */
export function buildRacks(fill = 0.62): Facility {
  const boxes: Box[] = [];
  const labels: Label[] = [];
  const rows = [-6.5, -7.8, -11, -12.3, -15.5, -16.8];

  rows.forEach((ry, ri) => {
    // 这一排能铺到哪:不能越过产线(x + y < -1.5),也不能出墙
    const xEnd = Math.min(-ry - 2.5, HALL.x0 + HALL.size - 2);
    const xStart = HALL.x0 + 1.5;
    const bays = Math.floor((xEnd - xStart) / RACK.bay);
    if (bays < 2) return;

    // 立柱:每个货位边界一根
    for (let b = 0; b <= bays; b++) {
      const x = xStart + b * RACK.bay;
      boxes.push({
        x,
        y: ry,
        z: 0,
        w: 0.12,
        d: 0.12,
        h: RACK.upright,
        tone: T.rackSteel
      });
      boxes.push({
        x,
        y: ry + RACK.depth - 0.12,
        z: 0,
        w: 0.12,
        d: 0.12,
        h: RACK.upright,
        tone: T.rackSteel
      });
    }

    // 🔴 横梁与货位**逐格**给深度键,绝不整排一根
    for (let b = 0; b < bays; b++) {
      const x = xStart + b * RACK.bay;
      RACK.levels.forEach((lz, li) => {
        if (li === 0) return; // 地面层不要横梁
        boxes.push({
          x,
          y: ry,
          z: lz - 0.12,
          w: RACK.bay,
          d: 0.1,
          h: 0.12,
          tone: T.rackSteel
        });
      });

      // 货位上的存货。后排(ri 为奇数)做 LOD:只画上面两层,省图元
      RACK.levels.forEach((lz, li) => {
        if (ri % 2 === 1 && li < 2) return;
        // 稳定的伪随机:同一个格子每次渲染结果一致,不会闪
        const seed = (b * 31 + li * 17 + ri * 7) % 100;
        if (seed >= fill * 100) return;
        const tall = 0.8 + (seed % 5) * 0.12;
        boxes.push(...stockPallet(x + 0.15, ry + 0.05, lz, tall));
      });
    }

    // 巷道端头牌(每两排一个)
    if (ri % 2 === 0) {
      labels.push({
        x: xStart - 0.9,
        y: ry + 0.5,
        z: 2.6,
        text: String.fromCharCode(65 + ri / 2),
        cls: "aisle-tag"
      });
    }
  });

  return { boxes, slabs: [], labels };
}

/* ── 月台与卡车 ────────────────────────────────────────────────────── */

export function buildDock(): Facility {
  const boxes: Box[] = [];
  const slabs: Slab[] = [];
  // 月台在收货工位(0,0)的西侧墙外
  const dx = HALL.x0 - 0.3;
  const dy = -1.2;

  slabs.push({ x: dx - 9, y: dy - 1.6, w: 9, d: 5.2, z: 0, cls: "dock-apron" });
  // 卷帘门洞
  boxes.push({ x: dx, y: dy, z: 0, w: 0.34, d: 3.4, h: 4.4, tone: "door" });
  // 厢式货车:厢体 6.5×2.42×2.86,顶面 4.0m —— 正好比 4.4m 门洞矮
  boxes.push({
    x: dx - 7.2,
    y: dy + 0.4,
    z: 1.15,
    w: 6.5,
    d: 2.42,
    h: 2.86,
    tone: T.truck
  });
  boxes.push({
    x: dx - 9.5,
    y: dy + 0.5,
    z: 0.7,
    w: 2.3,
    d: 2.2,
    h: 1.9,
    tone: T.cab
  });
  // 轮子
  [dx - 6.6, dx - 3.2, dx - 9.0].forEach(wx => {
    boxes.push({
      x: wx,
      y: dy + 0.3,
      z: 0,
      w: 0.5,
      d: 2.6,
      h: 0.95,
      tone: "wheel"
    });
  });
  return { boxes, slabs, labels: [] };
}

/* ── 输送线 ────────────────────────────────────────────────────────── */

/** 沿产线方向的滚筒线:台面 0.92m(人腰高)、带支腿与侧栏。 */
export function buildConveyor(): Facility {
  const boxes: Box[] = [];
  const t0 = -1.5;
  const t1 = 3 * STEP + 1.5;
  const half = 0.36;
  const top = 0.92;

  // 逐段给深度键(整条一根会横在所有货物前面)
  const seg = 1.5;
  for (let t = t0; t < t1; t += seg) {
    const x = t;
    const y = -t;
    boxes.push({
      x: x - 0.1,
      y: y - half,
      z: top,
      w: seg,
      d: half * 2,
      h: 0.1,
      tone: T.belt
    });
    boxes.push({
      x: x - 0.1,
      y: y - half - 0.06,
      z: top,
      w: seg,
      d: 0.06,
      h: 0.2,
      tone: T.beltLeg
    });
    boxes.push({
      x: x - 0.1,
      y: y + half,
      z: top,
      w: seg,
      d: 0.06,
      h: 0.2,
      tone: T.beltLeg
    });
    // 支腿每 3m 一对
    if (Math.round((t - t0) / seg) % 2 === 0) {
      boxes.push({
        x,
        y: y - half,
        z: 0,
        w: 0.1,
        d: 0.1,
        h: top,
        tone: T.beltLeg
      });
      boxes.push({
        x,
        y: y + half - 0.1,
        z: 0,
        w: 0.1,
        d: 0.1,
        h: top,
        tone: T.beltLeg
      });
    }
  }
  return { boxes, slabs: [], labels: [] };
}

/* ── 地面分区涂装 ──────────────────────────────────────────────────── */

export function buildFloorZones(): Facility {
  const slabs: Slab[] = [];
  const labels: Label[] = [];

  // 主通道涂装:沿产线方向贯穿全场的一条琥珀带。真仓库地面就是这么刷的,
  // 而且它把四个作业区串成「一条线」,不然四块涂装是四个孤岛。
  // 逐段铺,每段自带深度键(整条一块会压住沿途所有东西)。
  for (let t = -3; t < 3 * STEP + 3; t += 2) {
    slabs.push({
      x: t - 2.6,
      y: -t - 2.6,
      w: 2,
      d: 5.2,
      z: 0.015,
      cls: "aisle-paint"
    });
  }
  const zones: [number, string][] = [
    [0, "收货区"],
    [1, "质检区"],
    [2, "组装区"],
    [3, "存储区"]
  ];
  zones.forEach(([i, name]) => {
    const cx = i * STEP;
    const cy = -i * STEP;
    slabs.push({
      x: cx - 2.6,
      y: cy - 2.6,
      w: 5.2,
      d: 5.2,
      z: 0.02,
      cls: "zone-paint"
    });
    labels.push({
      x: cx - 2.2,
      y: cy + 2.0,
      z: 0.03,
      text: name,
      cls: "zone-name"
    });
  });
  return { boxes: [], slabs, labels };
}

/** 整座设施(不含随数据变的部分)。 */
export function buildFacility(): Facility {
  const parts = [
    buildHall(),
    buildFloorZones(),
    buildRacks(),
    buildDock(),
    buildConveyor()
  ];
  return {
    boxes: parts.flatMap(p => p.boxes),
    slabs: parts.flatMap(p => p.slabs),
    labels: parts.flatMap(p => p.labels)
  };
}

/* ── 场景尺寸 ──────────────────────────────────────────────────────── */

export interface ScreenExtent {
  w: number;
  h: number;
  /** 把场景左上角挪到原点要加的偏移(屏幕单位)。 */
  ox: number;
  oy: number;
}

/**
 * 场景在屏幕上到底占多大 —— **由真实几何算,不用手填的进深常量**。
 *
 * 🔴 手填 BACK/FRONT 那套已经翻过车:填多了场景缩在中间一小块、四周空掉,
 *    填少了两端的构件探出画面被切。这里直接把每个构件的四角投影一遍取包围盒,
 *    加什么道具都不用再回来改数字。
 *
 * `AY`/`AZ` 与 twinScene 的投影保持一致(传进来,避免两处各写一份系数)。
 */
export function facilityScreenExtent(
  f: Facility,
  opts: {
    ay: number;
    az: number;
    topZ?: number;
    pad?: number;
    /**
     * 挂标签的锚点 —— 标签浮在这些点上方,包围盒必须把它们算进去。
     *
     * 默认是**四个工位**(全厂视图的 HUD 卡挂在那儿,抬高到 `topZ`)。
     * 🔴 **下钻时必须传这个环节自己的格子锚点**:那时舞台上没有那四个工位
     *    (HUD 卡改成了固定一排、引线也收了),拿它们撑包围盒就是拿四个不存在的
     *    点撑 —— 实测入库只有 2 个货架时,场景被挤到只占舞台的 44%×18%,缩在左上角。
     * ⚠️ 这里只管锚点在世界里的位置;标签**自己**那 80 来 px 的高度是屏幕空间的,
     *    由页面的 TAG_RESERVE 预留(用世界坐标估会绕回缩放本身)。
     */
    anchors?: Array<{ x: number; y: number; z: number }>;
  }
): ScreenExtent {
  const { ay, az, topZ = 0, pad = 1.5 } = opts;
  let sx0 = Infinity;
  let sx1 = -Infinity;
  let sy0 = Infinity;
  let sy1 = -Infinity;

  const eat = (x: number, y: number, z: number) => {
    const sx = x - y;
    const sy = (x + y) * ay - z * az;
    if (sx < sx0) sx0 = sx;
    if (sx > sx1) sx1 = sx;
    if (sy < sy0) sy0 = sy;
    if (sy > sy1) sy1 = sy;
  };

  f.boxes.forEach(b => {
    // 只看会落到包围盒边界上的那几个角
    eat(b.x, b.y + b.d, b.z); // 屏幕最左
    eat(b.x + b.w, b.y, b.z); // 屏幕最右
    eat(b.x, b.y, b.z + b.h); // 屏幕最上
    eat(b.x + b.w, b.y + b.d, b.z); // 屏幕最下
  });
  f.slabs.forEach(s => {
    eat(s.x, s.y + s.d, s.z);
    eat(s.x + s.w, s.y, s.z);
    eat(s.x, s.y, s.z);
    eat(s.x + s.w, s.y + s.d, s.z);
  });

  const anchors =
    opts.anchors ??
    Array.from({ length: 4 }, (_, i) => ({
      x: i * STEP,
      y: -i * STEP,
      z: topZ
    }));
  anchors.forEach(a => eat(a.x, a.y, a.z));

  return {
    w: sx1 - sx0 + pad * 2,
    h: sy1 - sy0 + pad * 2,
    ox: -sx0 + pad,
    oy: -sy0 + pad
  };
}
