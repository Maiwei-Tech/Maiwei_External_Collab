<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, shallowRef, watch } from "vue";
import {
  geoOrthographic,
  geoPath,
  geoGraticule10,
  geoCircle,
  geoDistance,
  geoInterpolate
} from "d3-geo";
import { feature } from "topojson-client";
import { ZONES, zoneClock } from "../logic/timezone";
import { subsolarPoint, antisolarPoint, isDaylight } from "../logic/globe";

const props = defineProps<{ now: Date; focusedId?: string | null }>();
const emit = defineEmits<{
  (e: "release"): void;
  (e: "select", id: string): void;
}>();

const R = 106; // 球半径
const VB_W = 300;
const VB_H = 260; // viewBox 留出标签空间
const SPIN_TILT = 16;
const SPIN_SPEED = 3.2; // 度/秒
const TWEEN_MS = 900;
const DRAG_K = 0.5; // 度/像素
const HALF_PI = Math.PI / 2;

const projection = geoOrthographic().scale(R).translate([0, 0]).clipAngle(90);
const pathGen = geoPath(projection);

const reduceMotion =
  typeof window !== "undefined" &&
  !!window.matchMedia &&
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;

const land = shallowRef<any>(null);
const center = ref<[number, number]>([40, SPIN_TILT]);
const isDragging = ref(false);

let mode: "spin" | "tween" | "focused" | "manual" | "drag" = "spin";
let tweenInterp: ((t: number) => [number, number]) | null = null;
let tweenToFocused = false;
let tweenStart = 0;
let raf = 0;
let lastT: number | null = null;
let dragX = 0;
let dragY = 0;
let startX = 0;
let startY = 0;
let moved = false;

function now() {
  return typeof performance !== "undefined" ? performance.now() : Date.now();
}
function wrap(d: number): number {
  return ((((d + 180) % 360) + 360) % 360) - 180;
}
function clampLat(v: number): number {
  return Math.max(-85, Math.min(85, v));
}
function ease(t: number): number {
  return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
}

function startTween(to: [number, number], toFocused: boolean) {
  if (reduceMotion) {
    center.value = to;
    mode = toFocused ? "focused" : "spin";
    return;
  }
  tweenInterp = geoInterpolate([...center.value] as [number, number], to);
  tweenToFocused = toFocused;
  tweenStart = now();
  mode = "tween";
}

function loop(t: number) {
  if (lastT == null) lastT = t;
  const dt = (t - lastT) / 1000;
  lastT = t;
  if (mode === "tween" && tweenInterp) {
    const p = Math.min(1, (t - tweenStart) / TWEEN_MS);
    center.value = tweenInterp(ease(p));
    if (p >= 1) {
      tweenInterp = null;
      mode = tweenToFocused ? "focused" : "spin";
    }
  } else if (mode === "spin") {
    center.value = [wrap(center.value[0] + dt * SPIN_SPEED), center.value[1]];
  }
  raf = requestAnimationFrame(loop);
}

/* ---------- 鼠标拖动旋转 / 点击选中 ---------- */
const TAP_THRESHOLD = 4; // 像素:超过算拖动,否则算点击

function onDown(e: PointerEvent) {
  e.preventDefault(); // 拖动时不选中文本
  isDragging.value = true;
  startX = e.clientX;
  startY = e.clientY;
  dragX = e.clientX;
  dragY = e.clientY;
  moved = false;
  (e.currentTarget as Element).setPointerCapture?.(e.pointerId);
  tweenInterp = null;
  mode = "drag";
}

function onMove(e: PointerEvent) {
  if (!isDragging.value) return;
  if (!moved) {
    if (
      Math.abs(e.clientX - startX) > TAP_THRESHOLD ||
      Math.abs(e.clientY - startY) > TAP_THRESHOLD
    ) {
      moved = true;
      if (props.focusedId) emit("release"); // 真正拖动才取消定位
      dragX = e.clientX;
      dragY = e.clientY;
    } else {
      return; // 阈值内不旋转,保持点击干净
    }
  }
  const dx = e.clientX - dragX;
  const dy = e.clientY - dragY;
  dragX = e.clientX;
  dragY = e.clientY;
  center.value = [
    wrap(center.value[0] - dx * DRAG_K),
    clampLat(center.value[1] + dy * DRAG_K)
  ];
}

function onUp(e: PointerEvent) {
  if (!isDragging.value) return;
  isDragging.value = false;
  (e.currentTarget as Element).releasePointerCapture?.(e.pointerId);
  if (moved) {
    mode = reduceMotion ? "manual" : "spin";
  } else {
    // 点击(非拖动):命中城市点 / 名 → 选中对应卡片
    const id = hitTest(e.currentTarget as SVGSVGElement, e.clientX, e.clientY);
    if (id) emit("select", id);
    mode = props.focusedId ? "focused" : reduceMotion ? "manual" : "spin";
  }
}

/** 把点击位置换算到 viewBox 坐标,命中标签框或就近城市点 → 返回 id */
function hitTest(
  svg: SVGSVGElement,
  clientX: number,
  clientY: number
): string | null {
  const rect = svg.getBoundingClientRect();
  if (!rect.width || !rect.height) return null;
  const ux = ((clientX - rect.left) / rect.width) * VB_W - VB_W / 2;
  const uy = ((clientY - rect.top) / rect.height) * VB_H - VB_H / 2;
  // 标签框优先
  for (const l of labels.value) {
    const w = l.mapCity.length * 12 + 6;
    const x0 = l.anchor === "start" ? l.lx - 2 : l.lx - w;
    const x1 = l.anchor === "start" ? l.lx + w : l.lx + 2;
    if (ux >= x0 && ux <= x1 && uy >= l.ly - 13 && uy <= l.ly + 4) return l.id;
  }
  // 就近城市点(半径内)
  let best: string | null = null;
  let bestD = 9;
  for (const d of frame.value.dots) {
    const dd = Math.hypot(ux - d.x, uy - d.y);
    if (dd < bestD) {
      bestD = dd;
      best = d.id;
    }
  }
  return best;
}

watch(
  () => props.focusedId,
  id => {
    if (id) {
      const z = ZONES.find(x => x.id === id);
      if (z) startTween([z.lon, z.lat], true);
    } else if (mode !== "drag") {
      startTween([center.value[0], SPIN_TILT], false);
    }
  }
);

watch(
  () => props.now,
  n => {
    if (reduceMotion && mode === "spin") {
      center.value = [subsolarPoint(n).lonDeg, SPIN_TILT];
    }
  }
);

onMounted(async () => {
  try {
    const url = `${import.meta.env.BASE_URL}ops-toolbox/land-110m.json`;
    const topo: any = await (await fetch(url)).json();
    land.value = feature(topo, topo.objects.land);
  } catch {
    /* 拉不到海岸线也不致命 */
  }
  if (reduceMotion) {
    center.value = [subsolarPoint(props.now).lonDeg, SPIN_TILT];
    if (props.focusedId) {
      const z = ZONES.find(x => x.id === props.focusedId);
      if (z) {
        center.value = [z.lon, z.lat];
        mode = "focused";
      }
    }
  } else {
    raf = requestAnimationFrame(loop);
  }
});

onUnmounted(() => {
  if (raf) cancelAnimationFrame(raf);
});

const frame = computed(() => {
  const c = center.value;
  projection.rotate([-c[0], -c[1]]);

  const sphere = pathGen({ type: "Sphere" } as any) ?? "";
  const grat = pathGen(geoGraticule10()) ?? "";
  const landPath = land.value ? (pathGen(land.value) ?? "") : "";

  const a = antisolarPoint(props.now);
  const night =
    pathGen(geoCircle().center([a.lonDeg, a.latDeg]).radius(90)()) ?? "";

  const dots = ZONES.map(z => {
    const xy = projection([z.lon, z.lat]) as [number, number] | null;
    const visible = !!xy && geoDistance([z.lon, z.lat], c) < HALF_PI;
    return {
      id: z.id,
      city: z.city,
      mapCity: z.mapCity,
      x: xy ? xy[0] : 0,
      y: xy ? xy[1] : 0,
      visible,
      day: isDaylight(z.lat, z.lon, props.now),
      focused: z.id === props.focusedId,
      time: zoneClock(z.id, props.now).timeText
    };
  }).filter(d => d.visible);

  return { sphere, grat, landPath, night, dots };
});

/** 标签防重叠:选中的优先且必显示,其余与已放标签同带重叠则跳过 */
const labels = computed(() => {
  const placed: Array<{ x0: number; x1: number; y: number }> = [];
  const out: Array<
    (typeof frame.value.dots)[number] & {
      lx: number;
      ly: number;
      anchor: "start" | "end";
    }
  > = [];
  const sorted = [...frame.value.dots].sort(
    (a, b) => (b.focused ? 1 : 0) - (a.focused ? 1 : 0)
  );
  for (const d of sorted) {
    const side = d.x >= 0 ? 1 : -1;
    const lx = d.x + side * 6;
    const ly = d.y + 3.5;
    const w = d.mapCity.length * 11 + 4;
    const x0 = side > 0 ? lx : lx - w;
    const x1 = side > 0 ? lx + w : lx;
    const collides = placed.some(
      p => Math.abs(p.y - ly) < 11 && !(x1 < p.x0 || x0 > p.x1)
    );
    if (collides && !d.focused) continue;
    placed.push({ x0, x1, y: ly });
    out.push({ ...d, lx, ly, anchor: side > 0 ? "start" : "end" });
  }
  return out;
});

const dayCount = computed(
  () => ZONES.filter(z => isDaylight(z.lat, z.lon, props.now)).length
);
const total = ZONES.length;
</script>

<template>
  <figure class="globe">
    <svg
      :viewBox="`${-VB_W / 2} ${-VB_H / 2} ${VB_W} ${VB_H}`"
      class="globe-svg"
      :class="{ dragging: isDragging }"
      role="img"
      aria-label="昼夜地球(可拖动旋转)"
      @pointerdown="onDown"
      @pointermove="onMove"
      @pointerup="onUp"
      @pointercancel="onUp"
    >
      <defs>
        <radialGradient id="ob-vol" cx="36%" cy="32%" r="74%">
          <stop offset="0%" stop-color="rgba(255,255,255,0.16)" />
          <stop offset="62%" stop-color="rgba(255,255,255,0)" />
          <stop offset="100%" stop-color="rgba(6,10,22,0.20)" />
        </radialGradient>
      </defs>

      <path :d="frame.sphere" class="ocean" />
      <path :d="frame.grat" class="grat" fill="none" />
      <path v-if="frame.landPath" :d="frame.landPath" class="land" />
      <path v-if="frame.night" :d="frame.night" class="night" />
      <path :d="frame.sphere" class="vol" />
      <path :d="frame.sphere" class="rim" fill="none" />

      <g
        v-for="d in frame.dots"
        :key="d.id"
        class="dot"
        :class="{ day: d.day, focused: d.focused }"
      >
        <circle v-if="d.focused" :cx="d.x" :cy="d.y" r="5.5" class="ring" />
        <circle v-if="d.day" :cx="d.x" :cy="d.y" r="4.2" class="halo" />
        <circle
          :cx="d.x"
          :cy="d.y"
          :r="d.focused ? 2.8 : d.day ? 2.2 : 1.9"
          class="pin"
        />
        <title>
          {{ d.city }} · {{ d.mapCity }} · {{ d.time }} ·
          {{ d.day ? "白天" : "夜间" }}
        </title>
      </g>

      <text
        v-for="d in labels"
        :key="'l' + d.id"
        class="label"
        :class="{ focused: d.focused }"
        :x="d.lx"
        :y="d.ly"
        :text-anchor="d.anchor"
      >
        {{ d.mapCity }}
      </text>
    </svg>

    <figcaption>
      {{
        reduceMotion
          ? "拖动旋转 · 点卡片定位"
          : "缓慢自转 · 拖动旋转 · 点卡片定位"
      }}
      <span class="cap-sep">·</span>
      <span class="cap-day">● 白天 {{ dayCount }}</span>
      <span class="cap-night">○ 夜间 {{ total - dayCount }}</span>
    </figcaption>
  </figure>
</template>

<style scoped lang="scss">
.globe {
  display: flex;
  flex-direction: column;
  gap: 8px;
  align-items: center;
  width: 100%;
  margin: 0;
  user-select: none;
  -webkit-user-select: none;
}

.globe-svg {
  width: 100%;
  max-width: 680px;
  aspect-ratio: 300 / 260;
  overflow: visible;
  cursor: grab;
  touch-action: none;

  &.dragging {
    cursor: grabbing;
  }
}

/* 海洋蓝、陆地浅 —— 用 token 派生,随暗色自动翻转 */
.ocean {
  fill: color-mix(in srgb, var(--brand-600) 24%, var(--surface-base));
}

.grat {
  stroke: color-mix(in srgb, var(--ink-ghost) 28%, transparent);
  stroke-width: 0.5;
}

.land {
  fill: var(--ink-200);
  stroke: color-mix(in srgb, var(--brand-600) 30%, var(--ink-300));
  stroke-width: 0.4;
}

.night {
  fill: rgba(6, 10, 22, 0.4);
  pointer-events: none;
}

.vol {
  fill: url(#ob-vol);
  pointer-events: none;
}

.rim {
  stroke: color-mix(in srgb, var(--brand-600) 38%, var(--line));
  stroke-width: 1.1;
}

.dot {
  cursor: pointer;

  .pin {
    fill: var(--ink-ghost);
    stroke: var(--surface-panel);
    stroke-width: 0.8;
  }

  &.day .pin {
    fill: var(--success);
  }

  &.focused .pin {
    fill: var(--brand-600);
  }

  .halo {
    fill: color-mix(in srgb, var(--success) 26%, transparent);
  }

  .ring {
    fill: none;
    stroke: var(--brand-600);
    stroke-width: 1.5;
  }
}

/* 固定深字 + 白描边:浅陆地与深海洋上都可读,不随暗色翻成低对比 */
.label {
  fill: #222a3a;
  font-family: var(--font-sans);
  font-size: 10.5px;
  font-weight: 600;
  paint-order: stroke;
  stroke: #fff;
  stroke-width: 2.8px;
  stroke-linejoin: round;
  pointer-events: none;

  &.focused {
    fill: var(--brand-600);
    font-size: 12px;
    font-weight: 800;
  }
}

figcaption {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 8px;
  justify-content: center;
  color: var(--ink-faint);
  font-size: var(--text-xs);
}

.cap-sep {
  color: var(--ink-ghost);
}

.cap-day {
  color: var(--success);
}

.cap-night {
  color: var(--ink-faint);
}
</style>
