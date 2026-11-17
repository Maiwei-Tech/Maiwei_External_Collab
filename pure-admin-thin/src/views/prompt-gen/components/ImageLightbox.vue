<script setup lang="ts">
/**
 * 图片灯箱 —— 套图直出 / 历史抽屉共用的「点图放大」覆盖层。
 *
 * 两种模式:
 *  - 看图(默认):暗场近全屏大图 + ← → / 缩略条切换 + 点图开原图原生缩放 + 下载本张。
 *  - 重绘(editable=true):涂蒙版(画布笔刷,涂抹处=要改的区域)+ 改提示词 + 重新生成。
 *    蒙版画布只记笔触(不画原图,无 canvas 跨域污染),导出时「涂过→透明 / 没涂→不透明黑」
 *    符合 gpt-image edit 的蒙版约定。重绘走父组件:emit('regenerate', {role,prompt,mask})。
 *
 * Teleport 到 body → 盖在 el-drawer 之上(z 3000)。暗场文字用 #fff(项目既有约定)。
 */
import { computed, watch, nextTick, onBeforeUnmount } from "vue";
import { ref } from "vue";

interface LightboxShot {
  role: string;
  label: string;
  url: string;
  prompt?: string;
}

const props = withDefaults(
  defineProps<{
    open: boolean;
    shots: LightboxShot[];
    index: number;
    editable?: boolean;
    /** 正在重绘的 role 列表(父组件按 role 标记,可并发多张)*/
    busyRoles?: string[];
  }>(),
  { editable: false, busyRoles: () => [] }
);
const emit = defineEmits<{
  "update:open": [v: boolean];
  "update:index": [v: number];
  regenerate: [
    p: { role: string; prompt: string; mask: string | null; quality: string }
  ];
}>();

const cur = computed<LightboxShot | null>(
  () => props.shots[props.index] ?? null
);
/** 当前这张是否正在重绘 */
const curBusy = computed(
  () => !!(cur.value && props.busyRoles.includes(cur.value.role))
);

// ── 重绘(编辑)态 ──
const editing = ref(false);
const editPrompt = ref("");
const brush = ref(46); // 笔刷直径(显示 px)
/** 重绘画质:low/medium/high — 越低越快越省。默认 high(跟初版一致),想快可降到 标准/快 */
const editQuality = ref<"high" | "medium" | "low">("high");
const maskCanvas = ref<HTMLCanvasElement | null>(null);
const dispW = ref(0);
const dispH = ref(0);
let painting = false;

const canRegen = computed(
  () => editing.value && editPrompt.value.trim().length > 0 && !curBusy.value
);

function close() {
  emit("update:open", false);
}
function setIndex(i: number) {
  emit("update:index", i);
}
function go(delta: number) {
  const n = props.shots.length;
  if (n < 2) return;
  setIndex((props.index + delta + n) % n);
}
function openOriginal() {
  if (cur.value) window.open(cur.value.url, "_blank");
}
function download() {
  const s = cur.value;
  if (!s) return;
  const a = document.createElement("a");
  a.href = s.url;
  a.download = `${s.role}.png`;
  document.body.appendChild(a);
  a.click();
  a.remove();
}

// ── 进/出重绘态 ──
function startEdit() {
  if (!cur.value || curBusy.value) return;
  editPrompt.value = cur.value.prompt || "";
  editing.value = true;
  nextTick(() => {
    // 图若已缓存,onEditImgLoad 可能不触发 → 主动初始化一次
    const c = maskCanvas.value;
    if (c && c.width === 0) sizeCanvas(c.width || 0, c.height || 0);
  });
}
function cancelEdit() {
  editing.value = false;
}

function sizeCanvas(natW: number, natH: number) {
  const c = maskCanvas.value;
  if (!c || !natW || !natH) return;
  const maxW = Math.min(window.innerWidth * 0.66, 860);
  const maxH = window.innerHeight * 0.58;
  const r = Math.min(maxW / natW, maxH / natH, 1);
  dispW.value = Math.round(natW * r);
  dispH.value = Math.round(natH * r);
  c.width = natW;
  c.height = natH;
  const ctx = c.getContext("2d");
  if (ctx) ctx.clearRect(0, 0, c.width, c.height);
}
function onEditImgLoad(e: Event) {
  const img = e.target as HTMLImageElement;
  sizeCanvas(img.naturalWidth, img.naturalHeight);
}

// ── 画笔 ──
function brushCanvasPx(): number {
  const c = maskCanvas.value;
  if (!c) return brush.value;
  const rect = c.getBoundingClientRect();
  return brush.value * (c.width / (rect.width || c.width));
}
function ptToCanvas(e: PointerEvent) {
  const c = maskCanvas.value!;
  const rect = c.getBoundingClientRect();
  return {
    x: (e.clientX - rect.left) * (c.width / (rect.width || c.width)),
    y: (e.clientY - rect.top) * (c.height / (rect.height || c.height))
  };
}
function onDown(e: PointerEvent) {
  const c = maskCanvas.value;
  if (!c) return;
  painting = true;
  c.setPointerCapture?.(e.pointerId);
  const ctx = c.getContext("2d")!;
  const { x, y } = ptToCanvas(e);
  const w = brushCanvasPx();
  ctx.fillStyle = "rgba(224,67,60,0.55)";
  ctx.strokeStyle = "rgba(224,67,60,0.55)";
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  ctx.lineWidth = w;
  ctx.beginPath();
  ctx.arc(x, y, w / 2, 0, Math.PI * 2);
  ctx.fill();
  ctx.beginPath();
  ctx.moveTo(x, y);
}
function onMove(e: PointerEvent) {
  if (!painting) return;
  const c = maskCanvas.value;
  if (!c) return;
  const ctx = c.getContext("2d")!;
  const { x, y } = ptToCanvas(e);
  ctx.lineWidth = brushCanvasPx();
  ctx.lineTo(x, y);
  ctx.stroke();
  ctx.beginPath();
  ctx.moveTo(x, y);
}
function onUp() {
  painting = false;
}
function clearMask() {
  const c = maskCanvas.value;
  if (!c) return;
  const ctx = c.getContext("2d");
  if (ctx) ctx.clearRect(0, 0, c.width, c.height);
}
/** 笔触 → 蒙版 PNG base64:涂过处透明(要改),其余不透明黑(保留)。无笔触返回 null。 */
function buildMask(): string | null {
  const c = maskCanvas.value;
  if (!c || !c.width) return null;
  const ctx = c.getContext("2d");
  if (!ctx) return null;
  const src = ctx.getImageData(0, 0, c.width, c.height).data;
  let painted = false;
  for (let i = 3; i < src.length; i += 4) {
    if (src[i] > 0) {
      painted = true;
      break;
    }
  }
  if (!painted) return null;
  const out = document.createElement("canvas");
  out.width = c.width;
  out.height = c.height;
  const octx = out.getContext("2d")!;
  const od = octx.createImageData(c.width, c.height);
  for (let i = 0; i < src.length; i += 4) {
    const transparent = src[i + 3] > 0; // 涂过 → 透明
    od.data[i] = 0;
    od.data[i + 1] = 0;
    od.data[i + 2] = 0;
    od.data[i + 3] = transparent ? 0 : 255;
  }
  octx.putImageData(od, 0, 0);
  const url = out.toDataURL("image/png");
  return url.includes(",") ? url.split(",", 2)[1] : url;
}
function doRegenerate() {
  if (!cur.value || !canRegen.value) return;
  emit("regenerate", {
    role: cur.value.role,
    prompt: editPrompt.value.trim(),
    mask: buildMask(),
    quality: editQuality.value
  });
  // 立刻退出编辑态 → 用户可切到别的图 / 关闭,重绘在后台继续,完成自动更新
  editing.value = false;
}

function onKey(e: KeyboardEvent) {
  if (!props.open) return;
  if (editing.value) {
    if (e.key === "Escape") {
      e.stopPropagation();
      e.preventDefault();
      cancelEdit();
    }
    return; // 重绘态不响应方向键
  }
  if (e.key === "Escape" || e.key === "ArrowLeft" || e.key === "ArrowRight") {
    e.stopPropagation();
    e.preventDefault();
  }
  if (e.key === "Escape") close();
  else if (e.key === "ArrowLeft") go(-1);
  else if (e.key === "ArrowRight") go(1);
}

watch(
  () => props.open,
  o => {
    if (o) {
      window.addEventListener("keydown", onKey, true);
      document.body.style.overflow = "hidden";
    } else {
      window.removeEventListener("keydown", onKey, true);
      document.body.style.overflow = "";
      editing.value = false;
    }
  }
);
// 切换到另一张图 → 退出重绘
watch(
  () => props.index,
  () => {
    editing.value = false;
  }
);
onBeforeUnmount(() => {
  window.removeEventListener("keydown", onKey, true);
  document.body.style.overflow = "";
});
</script>

<template>
  <Teleport to="body">
    <Transition name="lb">
      <div v-if="open && cur" class="lb" @click.self="!editing && close()">
        <header class="lb-bar">
          <span class="lb-eyebrow mono">{{ cur.role }}</span>
          <span class="lb-title">{{ cur.label }}</span>
          <span v-if="editing" class="lb-mode mono">蒙版重绘</span>
          <span class="lb-fill" />
          <span v-if="!editing" class="lb-count mono">
            {{ String(index + 1).padStart(2, "0") }} /
            {{ String(shots.length).padStart(2, "0") }}
          </span>
          <button
            v-if="editable && !editing && !curBusy"
            class="lb-edit-btn mono"
            type="button"
            title="涂蒙版 + 改提示词重绘这张"
            @click="startEdit"
          >
            ✎ 修改这张
          </button>
          <button
            class="lb-close"
            type="button"
            title="关闭 (Esc)"
            @click="close"
          >
            ✕
          </button>
        </header>

        <!-- ─────────── 看图态 ─────────── -->
        <template v-if="!editing">
          <button
            v-if="shots.length > 1"
            class="lb-arrow lb-arrow-prev"
            type="button"
            title="上一张 (←)"
            @click="go(-1)"
          >
            ‹
          </button>

          <figure class="lb-stage" @click.self="close">
            <img
              :src="cur.url"
              :alt="cur.label"
              class="lb-img"
              title="点击查看原图(浏览器原生缩放)"
              @click="openOriginal"
            />
            <div v-if="curBusy" class="lb-regenning">
              <span class="lb-spinner" />
              <span class="lb-regenning-title">AI 重绘中…</span>
              <span class="lb-regenning-sub">
                通常 30 秒 – 2 分钟,完成会自动更新<br />
                可切到别的图,或关掉这里去忙别的
              </span>
            </div>
          </figure>

          <button
            v-if="shots.length > 1"
            class="lb-arrow lb-arrow-next"
            type="button"
            title="下一张 (→)"
            @click="go(1)"
          >
            ›
          </button>

          <footer class="lb-foot" @click.self="close">
            <div v-if="shots.length > 1" class="lb-thumbs">
              <button
                v-for="(s, i) in shots"
                :key="s.role"
                class="lb-thumb"
                :class="{ active: i === index }"
                type="button"
                :title="s.label"
                @click="setIndex(i)"
              >
                <img :src="s.url" :alt="s.label" />
              </button>
            </div>
            <button class="lb-dl" type="button" @click="download">
              <span class="mono">↓</span><span>下载本张</span>
            </button>
          </footer>
        </template>

        <!-- ─────────── 重绘态 ─────────── -->
        <div v-else class="lb-edit">
          <div
            class="lb-edit-stage"
            :style="{ width: dispW + 'px', height: dispH + 'px' }"
          >
            <img
              :src="cur.url"
              :alt="cur.label"
              class="lb-edit-img"
              @load="onEditImgLoad"
            />
            <canvas
              ref="maskCanvas"
              class="lb-mask"
              :style="{ width: dispW + 'px', height: dispH + 'px' }"
              @pointerdown="onDown"
              @pointermove="onMove"
              @pointerup="onUp"
              @pointerleave="onUp"
            />
          </div>

          <div class="lb-panel">
            <div class="lb-panel-row">
              <span class="lb-panel-eyebrow mono">蒙版</span>
              <span class="lb-panel-hint"
                >涂抹要修改的区域;<b>不涂 = 整图按提示词改</b></span
              >
            </div>
            <div class="lb-panel-row">
              <label class="lb-brush mono">
                笔刷
                <input
                  v-model.number="brush"
                  type="range"
                  min="12"
                  max="120"
                  step="2"
                />
                <span>{{ brush }}</span>
              </label>
              <button class="lb-ghost" type="button" @click="clearMask">
                清除蒙版
              </button>
            </div>
            <textarea
              v-model="editPrompt"
              class="lb-prompt"
              rows="3"
              spellcheck="false"
              maxlength="4000"
              placeholder="描述这张要怎么改(英文,不能为空)"
            />
            <div class="lb-panel-row lb-quality-row">
              <span class="lb-panel-eyebrow mono">画质</span>
              <div class="lb-quality">
                <button
                  type="button"
                  :class="{ active: editQuality === 'low' }"
                  @click="editQuality = 'low'"
                >
                  快
                </button>
                <button
                  type="button"
                  :class="{ active: editQuality === 'medium' }"
                  @click="editQuality = 'medium'"
                >
                  标准
                </button>
                <button
                  type="button"
                  :class="{ active: editQuality === 'high' }"
                  @click="editQuality = 'high'"
                >
                  高清
                </button>
              </div>
              <span class="lb-quality-hint">高清最慢(~1-2 分钟)</span>
            </div>
            <div class="lb-panel-actions">
              <button class="lb-ghost" type="button" @click="cancelEdit">
                取消
              </button>
              <button
                class="lb-regen"
                type="button"
                :disabled="!canRegen"
                @click="doRegenerate"
              >
                重新生成这张
              </button>
            </div>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped lang="scss">
.lb {
  position: fixed;
  inset: 0;
  z-index: 3000;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 64px 76px 104px;
  background: color-mix(in srgb, var(--ink-strong) 90%, transparent);
  backdrop-filter: blur(10px) saturate(1.1);
}
.lb-bar {
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 18px 24px;
}
.lb-eyebrow {
  font-size: 11px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: rgba(255, 255, 255, 0.55);
  font-weight: 600;
}
.lb-title {
  font-size: 15px;
  font-weight: 500;
  color: #fff;
  letter-spacing: -0.005em;
}
.lb-mode {
  font-size: 11px;
  letter-spacing: 0.12em;
  color: var(--brand-500);
  border: 1px solid color-mix(in srgb, var(--brand-500) 50%, transparent);
  padding: 2px 8px;
  border-radius: var(--radius-sm);
}
.lb-fill {
  flex: 1;
}
.lb-count {
  font-size: 12px;
  letter-spacing: 0.12em;
  color: rgba(255, 255, 255, 0.6);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}
.lb-edit-btn {
  font-size: 12px;
  letter-spacing: 0.06em;
  color: #fff;
  background: rgba(255, 255, 255, 0.1);
  border: 1px solid rgba(255, 255, 255, 0.24);
  padding: 6px 12px;
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: background 0.15s;
  &:hover {
    background: rgba(255, 255, 255, 0.2);
  }
}
.lb-close {
  width: 34px;
  height: 34px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 16px;
  color: #fff;
  background: rgba(255, 255, 255, 0.08);
  border: 1px solid rgba(255, 255, 255, 0.18);
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: background 0.15s;
  &:hover {
    background: rgba(255, 255, 255, 0.18);
  }
}
.lb-stage {
  position: relative;
  margin: 0;
  max-width: 100%;
  max-height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
}
.lb-img {
  max-width: min(92vw, 1280px);
  max-height: 80vh;
  object-fit: contain;
  background: #fff;
  border: 1px solid rgba(255, 255, 255, 0.12);
  border-radius: var(--radius-sm);
  box-shadow: 0 24px 64px rgba(0, 0, 0, 0.5);
  cursor: zoom-in;
}
.lb-arrow {
  position: absolute;
  top: 50%;
  transform: translateY(-50%);
  width: 48px;
  height: 48px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 30px;
  line-height: 1;
  color: #fff;
  background: rgba(255, 255, 255, 0.06);
  border: 1px solid rgba(255, 255, 255, 0.16);
  border-radius: 50%;
  cursor: pointer;
  transition: background 0.15s;
  &:hover {
    background: rgba(255, 255, 255, 0.2);
  }
  &.lb-arrow-prev {
    left: 18px;
  }
  &.lb-arrow-next {
    right: 18px;
  }
}
.lb-foot {
  position: absolute;
  bottom: 0;
  left: 0;
  right: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 18px;
  padding: 16px 24px;
  flex-wrap: wrap;
}
.lb-thumbs {
  display: flex;
  gap: 8px;
  max-width: 64vw;
  overflow-x: auto;
  padding: 4px;
  scrollbar-width: thin;
}
.lb-thumb {
  flex-shrink: 0;
  width: 52px;
  height: 52px;
  padding: 0;
  background: #fff;
  border: 1px solid rgba(255, 255, 255, 0.2);
  border-radius: var(--radius-sm);
  overflow: hidden;
  cursor: pointer;
  opacity: 0.5;
  transition:
    opacity 0.15s,
    box-shadow 0.15s,
    border-color 0.15s;
  img {
    width: 100%;
    height: 100%;
    object-fit: cover;
    display: block;
  }
  &:hover {
    opacity: 0.85;
  }
  &.active {
    opacity: 1;
    border-color: var(--brand-500);
    box-shadow: 0 0 0 2px var(--brand-500);
  }
}
.lb-dl {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 9px 18px;
  font-family: var(--font-sans);
  font-size: 13.5px;
  font-weight: 500;
  color: #fff;
  background: var(--brand-600);
  border: 1px solid var(--brand-600);
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: background 0.15s;
  .mono {
    font-size: 14px;
  }
  &:hover {
    background: var(--brand-700);
  }
}

/* ── 重绘态 ── */
.lb-edit {
  display: flex;
  align-items: flex-start;
  gap: 22px;
  max-width: 100%;
  flex-wrap: wrap;
  justify-content: center;
}
.lb-edit-stage {
  position: relative;
  background: #fff;
  border: 1px solid rgba(255, 255, 255, 0.14);
  border-radius: var(--radius-sm);
  box-shadow: 0 24px 64px rgba(0, 0, 0, 0.5);
  overflow: hidden;
  flex-shrink: 0;
}
.lb-edit-img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain;
  pointer-events: none;
  user-select: none;
}
.lb-mask {
  position: absolute;
  inset: 0;
  cursor: crosshair;
  touch-action: none;
}
/* 看图态:正在重绘的那张盖一层醒目的"AI 重绘中"遮罩 */
.lb-regenning {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 14px;
  text-align: center;
  padding: 16px;
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--ink-strong) 68%, transparent);
  backdrop-filter: blur(2px);
}
.lb-regenning-title {
  font-size: 17px;
  font-weight: 600;
  color: #fff;
  letter-spacing: 0.04em;
}
.lb-regenning-sub {
  font-size: 12.5px;
  line-height: 1.7;
  color: rgba(255, 255, 255, 0.82);
}
.lb-spinner {
  width: 46px;
  height: 46px;
  border-radius: 50%;
  border: 3px solid rgba(255, 255, 255, 0.22);
  border-top-color: #fff;
  animation: lb-spin 0.8s linear infinite;
}
@keyframes lb-spin {
  to {
    transform: rotate(360deg);
  }
}
.lb-panel {
  width: 320px;
  max-width: 90vw;
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 16px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}
.lb-panel-row {
  display: flex;
  align-items: center;
  gap: 10px;
  justify-content: space-between;
}
.lb-panel-eyebrow {
  font-size: 10.5px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--brand-600);
  font-weight: 700;
}
.lb-panel-hint {
  font-size: 12px;
  color: var(--ink-muted);
  line-height: 1.5;
  b {
    color: var(--ink-strong);
    font-weight: 600;
  }
}
.lb-brush {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 11.5px;
  letter-spacing: 0.06em;
  color: var(--ink-muted);
  input[type="range"] {
    width: 110px;
    accent-color: var(--brand-600);
  }
  span {
    color: var(--ink-strong);
    min-width: 22px;
    font-feature-settings: "tnum" 1;
  }
}
.lb-prompt {
  width: 100%;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  padding: 10px 12px;
  font-family: var(--font-mono);
  font-size: 13.5px;
  line-height: 1.6;
  color: var(--ink-strong);
  background: var(--surface-base);
  resize: vertical;
  min-height: 72px;
  outline: none;
  &:focus {
    border-color: var(--brand-600);
    box-shadow: 0 0 0 3px color-mix(in srgb, var(--brand-600) 10%, transparent);
  }
  &:disabled {
    color: var(--ink-muted);
  }
}
.lb-quality-row {
  gap: 10px;
}
.lb-quality {
  display: inline-flex;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  overflow: hidden;
  button {
    padding: 5px 12px;
    font-size: 12.5px;
    font-family: var(--font-sans);
    background: var(--surface-base);
    border: 0;
    border-right: 1px solid var(--line);
    color: var(--ink-muted);
    cursor: pointer;
    transition: all 0.15s;
    &:last-child {
      border-right: 0;
    }
    &:hover:not(.active) {
      color: var(--ink-strong);
    }
    &.active {
      background: var(--brand-600);
      color: #fff;
    }
  }
}
.lb-quality-hint {
  font-size: 11px;
  color: var(--ink-faint);
}
.lb-panel-actions {
  display: flex;
  gap: 10px;
  justify-content: flex-end;
}
.lb-ghost {
  padding: 8px 14px;
  font-size: 13px;
  font-weight: 500;
  font-family: var(--font-sans);
  color: var(--ink-muted);
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: all 0.15s;
  &:hover:not(:disabled) {
    color: var(--ink-strong);
    border-color: var(--ink-muted);
  }
  &:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }
}
.lb-regen {
  padding: 8px 18px;
  font-size: 13px;
  font-weight: 600;
  font-family: var(--font-sans);
  color: #fff;
  background: var(--brand-600);
  border: 1px solid var(--brand-600);
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: background 0.15s;
  &:hover:not(:disabled) {
    background: var(--brand-700);
  }
  &:disabled {
    opacity: 0.45;
    cursor: not-allowed;
  }
}

/* 进场 */
.lb-enter-active,
.lb-leave-active {
  transition: opacity 0.22s ease;
}
.lb-enter-from,
.lb-leave-to {
  opacity: 0;
}
.lb-enter-active .lb-img {
  transition: transform 0.3s cubic-bezier(0.34, 1.56, 0.64, 1);
}
.lb-enter-from .lb-img {
  transform: scale(0.93);
}

@media (max-width: 720px) {
  .lb {
    padding: 54px 10px 92px;
  }
  .lb-arrow {
    width: 38px;
    height: 38px;
    font-size: 24px;
  }
  .lb-img {
    max-height: 68vh;
  }
  .lb-edit {
    gap: 14px;
  }
  .lb-panel {
    width: 100%;
  }
}
</style>
