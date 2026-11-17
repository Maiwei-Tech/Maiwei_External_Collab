<script setup lang="ts">
/**
 * 图标选择控件:预览 + 「图标库」弹层(搜索 + 分组网格 + 底色/图标色色板)+「上传图片」+「清除」。
 * v-model 绑定 icon 字段:选图标库 -> 斜杠 token(可带 ?c=&b= 配色);上传 -> data URL。
 *
 * 给「管理员添加工具/看板」「用户添加书签」复用。看板不需要上传图片,传 :allow-upload="false"。
 *
 * 弹层用 Teleport 到 body 自实现(不用 el-popover):抽屉 overflow:hidden 会裁掉抽屉内的绝对定位下拉,
 * 必须 teleport 出去;el-popover 受控模式与 trigger 互相打架关不掉,这里用 onClickOutside 完全自管。
 */
import { ref, computed, nextTick } from "vue";
import { ElMessage } from "element-plus";
import { onClickOutside, useEventListener } from "@vueuse/core";
import { readImageCompressed } from "@/utils/image";
import { PICKER_ICON_GROUPS } from "@/components/ReIcon/src/pickerIcons";
import {
  parseIcon,
  buildIconValue,
  buildEmojiValue,
  isEmojiIcon,
  emojiOf,
  ICON_FG_PALETTE,
  ICON_BG_PALETTE
} from "./iconValue";
import type { EmojiGroup } from "./emojiData";
import EntityIcon from "./EntityIcon.vue";

const props = withDefaults(
  defineProps<{ modelValue?: string; allowUpload?: boolean }>(),
  { modelValue: "", allowUpload: true }
);
const emit = defineEmits<{ (e: "update:modelValue", v: string): void }>();

const kw = ref("");
const open = ref(false);
const previewRef = ref<HTMLElement>();
const panelRef = ref<HTMLElement>();
const panelStyle = ref<Record<string, string>>({});

// 当前选中的 token / 配色键
const sel = computed(() => parseIcon(props.modelValue));

// ── Emoji 选择(支持任意 emoji:网格挑选 + 直接输入/粘贴) ──
type IconTab = "lib" | "emoji";
const tab = ref<IconTab>("lib");
const emojiKw = ref("");
const emojiCat = ref(0);
const emojiGroups = ref<EmojiGroup[]>([]);
const emojiLoading = ref(false);
const emojiInput = ref("");
const currentEmoji = computed(() => emojiOf(props.modelValue));

// emojiData(~66KB)按需懒加载:只在首次进入 Emoji 标签时拉,不进主包
async function ensureEmojiData() {
  if (emojiGroups.value.length || emojiLoading.value) return;
  emojiLoading.value = true;
  try {
    const m = await import("./emojiData");
    emojiGroups.value = m.EMOJI_GROUPS;
  } finally {
    emojiLoading.value = false;
  }
}
function switchTab(t: IconTab) {
  tab.value = t;
  if (t === "emoji") void ensureEmojiData();
}

// 取首个字形(grapheme):用户可能粘进多字符,只留第一个 emoji。优先 Intl.Segmenter 正确处理 ZWJ 组合
function firstGrapheme(s: string): string {
  const t = (s || "").trim();
  if (!t) return "";
  try {
    const Seg = (Intl as any).Segmenter;
    if (Seg) {
      const it = new Seg(undefined, { granularity: "grapheme" })
        .segment(t)
        [Symbol.iterator]()
        .next();
      return it.value?.segment ?? t;
    }
  } catch {
    /* 退化到码点切分 */
  }
  return Array.from(t)[0] ?? t;
}

const emojiResults = computed<{ e: string; n: string }[]>(() => {
  const q = emojiKw.value.trim().toLowerCase();
  if (!emojiGroups.value.length) return [];
  if (q) {
    const out: { e: string; n: string }[] = [];
    for (const g of emojiGroups.value) {
      for (const x of g.emojis) {
        if (x.n.includes(q) || x.e === q) {
          out.push(x);
          if (out.length >= 240) return out; // 搜索结果封顶,避免一次渲染过多
        }
      }
    }
    return out;
  }
  return emojiGroups.value[emojiCat.value]?.emojis ?? [];
});

function pickEmoji(e: string) {
  emojiInput.value = e;
  emit("update:modelValue", buildEmojiValue(e));
}
function onEmojiInput() {
  const e = firstGrapheme(emojiInput.value);
  emit("update:modelValue", buildEmojiValue(e));
}

const PANEL_W = 320;
const PANEL_MAX_H = 460;
// 触发器距视口某侧不足这个高度时,认为「这一侧放不下」→ 考虑翻转
const FLIP_THRESHOLD = 320;
function positionPanel() {
  const el = previewRef.value;
  if (!el) return;
  const r = el.getBoundingClientRect();
  const margin = 12;
  const left = Math.max(
    margin,
    Math.min(r.left, window.innerWidth - PANEL_W - margin)
  );
  const spaceBelow = window.innerHeight - r.bottom - margin;
  const spaceAbove = r.top - margin;
  // 下方放不下且上方更宽 → 向上翻转(锚定触发器顶边、向上生长),
  // 保证底部「底色 / 图标色 / 完成」始终落在视口内 —— 修「太靠下改不了颜色」
  const flipUp = spaceBelow < FLIP_THRESHOLD && spaceAbove > spaceBelow;
  const avail = Math.max(0, flipUp ? spaceAbove : spaceBelow);
  // 高度封顶到可用空间:弹层只会落在视口内,内部图标网格自己滚动,配色区永远贴底可见
  const maxH = Math.round(Math.min(PANEL_MAX_H, avail));
  const base: Record<string, string> = {
    position: "fixed",
    left: `${Math.round(left)}px`,
    width: `${PANEL_W}px`,
    maxHeight: `${maxH}px`
  };
  panelStyle.value = flipUp
    ? { ...base, bottom: `${Math.round(window.innerHeight - r.top + 6)}px` }
    : { ...base, top: `${Math.round(r.bottom + 6)}px` };
}
async function toggle() {
  open.value = !open.value;
  if (open.value) {
    // 当前值是 emoji 就直接落到 Emoji 标签,并回填输入框
    if (isEmojiIcon(props.modelValue)) {
      tab.value = "emoji";
      emojiInput.value = currentEmoji.value;
      void ensureEmojiData();
    } else {
      tab.value = "lib";
    }
    await nextTick();
    positionPanel();
  }
}

onClickOutside(panelRef, () => (open.value = false), { ignore: [previewRef] });
useEventListener(
  window,
  "scroll",
  e => {
    if (open.value && !panelRef.value?.contains(e.target as Node))
      open.value = false;
  },
  { capture: true }
);
useEventListener(window, "resize", () => (open.value = false));

const filteredGroups = computed(() => {
  const q = kw.value.trim().toLowerCase();
  if (!q) return PICKER_ICON_GROUPS;
  return PICKER_ICON_GROUPS.map(g => ({
    label: g.label,
    icons: g.icons.filter(n => n.toLowerCase().includes(q))
  })).filter(g => g.icons.length);
});

// 选图标库:保留已选配色,不关弹层(可继续配色)
function pickToken(token: string) {
  emit("update:modelValue", buildIconValue(token, sel.value.fg, sel.value.bg));
}
function pickBg(key: string) {
  emit("update:modelValue", buildIconValue(sel.value.token, sel.value.fg, key));
}
function pickFg(key: string) {
  emit("update:modelValue", buildIconValue(sel.value.token, key, sel.value.bg));
}
function clear() {
  emit("update:modelValue", "");
}
async function onUpload(file: any) {
  const raw: File = file.raw;
  if (!raw) return;
  try {
    const dataUrl = await readImageCompressed(raw);
    emit("update:modelValue", dataUrl);
    if (raw.size > 200 * 1024) ElMessage.success("图片已自动压缩");
  } catch {
    ElMessage.error("图片读取失败");
  }
}
</script>

<template>
  <div class="icon-field">
    <button
      ref="previewRef"
      class="if-preview"
      type="button"
      :class="{ filled: !!modelValue, active: open }"
      :title="modelValue ? '更换图标' : '选择图标'"
      @click="toggle"
    >
      <EntityIcon
        :icon="modelValue"
        img-class="if-preview-img"
        icon-class="if-preview-svg"
      >
        <span class="if-preview-plus">+</span>
      </EntityIcon>
    </button>

    <Teleport to="body">
      <div
        v-if="open"
        ref="panelRef"
        class="icon-field-popper"
        :style="panelStyle"
      >
        <div class="if-tabs mono">
          <button
            type="button"
            class="if-tab"
            :class="{ on: tab === 'lib' }"
            @click="switchTab('lib')"
          >
            图标库
          </button>
          <button
            type="button"
            class="if-tab"
            :class="{ on: tab === 'emoji' }"
            @click="switchTab('emoji')"
          >
            Emoji
          </button>
        </div>

        <!-- ───── 图标库 ───── -->
        <template v-if="tab === 'lib'">
          <div class="if-search">
            <IconifyIconOffline icon="ri/search-line" class="if-search-ic" />
            <input
              v-model="kw"
              class="if-search-input"
              placeholder="搜索图标名…"
            />
          </div>

          <div class="if-scroll">
            <template v-for="g in filteredGroups" :key="g.label">
              <div class="if-group mono">{{ g.label }}</div>
              <div class="if-grid">
                <button
                  v-for="name in g.icons"
                  :key="name"
                  type="button"
                  class="if-cell"
                  :class="{ on: name === sel.token }"
                  :title="name"
                  @click="pickToken(name)"
                >
                  <IconifyIconOffline :icon="name" />
                </button>
              </div>
            </template>
            <div v-if="!filteredGroups.length" class="if-empty mono">
              没有匹配的图标
            </div>
          </div>
        </template>

        <!-- ───── Emoji ───── -->
        <template v-else>
          <div class="if-emoji-bar">
            <span class="if-emoji-cur">{{ currentEmoji || "·" }}</span>
            <input
              v-model="emojiInput"
              class="if-emoji-field"
              maxlength="8"
              placeholder="输入 / 粘贴任意 Emoji(Win + .)"
              @input="onEmojiInput"
            />
          </div>
          <div class="if-search">
            <IconifyIconOffline icon="ri/search-line" class="if-search-ic" />
            <input
              v-model="emojiKw"
              class="if-search-input"
              placeholder="搜索 emoji 英文名…"
            />
          </div>
          <div v-if="!emojiKw.trim()" class="if-cats mono">
            <button
              v-for="(g, gi) in emojiGroups"
              :key="g.label"
              type="button"
              class="if-cat"
              :class="{ on: gi === emojiCat }"
              @click="emojiCat = gi"
            >
              {{ g.label }}
            </button>
          </div>
          <div class="if-scroll">
            <div v-if="emojiLoading" class="if-empty mono">加载 Emoji…</div>
            <template v-else>
              <div class="if-grid if-grid--emoji">
                <button
                  v-for="x in emojiResults"
                  :key="x.e"
                  type="button"
                  class="if-cell if-cell--emoji"
                  :class="{ on: x.e === currentEmoji }"
                  :title="x.n"
                  @click="pickEmoji(x.e)"
                >
                  {{ x.e }}
                </button>
              </div>
              <div v-if="!emojiResults.length" class="if-empty mono">
                没有匹配的 Emoji
              </div>
            </template>
          </div>
          <div class="if-emoji-foot">
            <button class="if-done" type="button" @click="open = false">
              完成
            </button>
          </div>
        </template>

        <!-- 配色:仅在图标库标签、已选图标库图标时显示 -->
        <div v-if="tab === 'lib' && sel.token" class="if-colors">
          <div class="if-color-row">
            <span class="if-color-label">底色</span>
            <div class="if-swatches">
              <button
                v-for="c in ICON_BG_PALETTE"
                :key="`b-${c.key}`"
                type="button"
                class="if-swatch"
                :class="{ on: c.key === sel.bg }"
                :title="c.label"
                @click="pickBg(c.key)"
              >
                <span v-if="!c.swatch" class="if-swatch-none">/</span>
                <span
                  v-else
                  class="if-swatch-dot"
                  :style="{ background: c.swatch }"
                />
              </button>
            </div>
          </div>
          <div class="if-color-row">
            <span class="if-color-label">图标色</span>
            <div class="if-swatches">
              <button
                v-for="c in ICON_FG_PALETTE"
                :key="`f-${c.key}`"
                type="button"
                class="if-swatch"
                :class="{ on: c.key === sel.fg }"
                :title="c.label"
                @click="pickFg(c.key)"
              >
                <span v-if="!c.key" class="if-swatch-none">/</span>
                <span
                  v-else
                  class="if-swatch-dot bordered"
                  :style="{ background: c.swatch }"
                />
              </button>
            </div>
          </div>
          <button class="if-done" type="button" @click="open = false">
            完成
          </button>
        </div>
      </div>
    </Teleport>

    <div class="if-actions">
      <el-upload
        v-if="allowUpload"
        class="if-upload"
        :auto-upload="false"
        :show-file-list="false"
        accept="image/*"
        :on-change="onUpload"
      >
        <button class="if-btn" type="button">上传图片</button>
      </el-upload>
      <button
        v-if="modelValue"
        class="if-btn if-ghost"
        type="button"
        @click="clear"
      >
        清除
      </button>
    </div>
  </div>
</template>

<style scoped lang="scss">
.icon-field {
  display: flex;
  align-items: center;
  gap: 12px;
}

/* 预览 / 触发器 */
.if-preview {
  display: grid;
  place-items: center;
  width: 56px;
  height: 56px;
  flex: 0 0 auto;
  padding: 0;
  border: 1px dashed var(--line-strong);
  border-radius: 14px;
  background: color-mix(in srgb, var(--surface-panel) 70%, transparent);
  color: var(--ink-muted);
  cursor: pointer;
  overflow: hidden;
  transition: all 0.15s ease-out;

  &.filled {
    border-style: solid;
    border-color: var(--line);
    background: var(--surface-panel);
  }
  &:hover,
  &.active {
    border-color: var(--brand-600);
    color: var(--brand-600);
  }
}
.if-preview-plus {
  font-size: 22px;
  font-weight: 300;
  line-height: 1;
}
:deep(.if-preview-img) {
  width: 38px;
  height: 38px;
  object-fit: contain;
  border-radius: 8px;
}
:deep(.if-preview-svg) {
  font-size: 28px;
  color: var(--ink-strong);
}

.if-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}
.if-btn {
  height: 32px;
  padding: 0 14px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: var(--surface-panel);
  color: var(--ink-body);
  font-size: 13px;
  cursor: pointer;
  transition: all 0.15s ease-out;

  &:hover {
    border-color: var(--brand-600);
    color: var(--brand-600);
  }
}
.if-ghost {
  background: transparent;
  color: var(--ink-muted);
}
.if-upload {
  display: inline-flex;
}
</style>

<style lang="scss">
/* 弹层 teleport 到 body,样式必须非 scoped。z-index 高于添加书签抽屉(3000)。 */
.icon-field-popper {
  z-index: 3100;
  display: flex;
  flex-direction: column;
  max-height: 440px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 16px;
  box-shadow: 0 14px 44px rgb(10 14 20 / 16%);
  overflow: hidden;
}
.icon-field-popper .if-search {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 12px;
  border-bottom: 1px solid var(--line);
  color: var(--ink-muted);
}
.icon-field-popper .if-search-ic {
  font-size: 16px;
}
.icon-field-popper .if-search-input {
  flex: 1;
  min-width: 0;
  border: none;
  outline: none;
  background: transparent;
  color: var(--ink-strong);
  font-size: 13.5px;
}
.icon-field-popper .if-scroll {
  flex: 1;
  padding: 4px 12px 12px;
  overflow-y: auto;
}
.icon-field-popper .if-group {
  margin: 12px 2px 6px;
  color: var(--ink-muted);
  font-size: 10.5px;
  font-weight: 600;
  letter-spacing: 0.1em;
}
.icon-field-popper .if-grid {
  display: grid;
  grid-template-columns: repeat(6, 1fr);
  gap: 6px;
}
.icon-field-popper .if-cell {
  display: grid;
  place-items: center;
  aspect-ratio: 1;
  padding: 0;
  border: 1px solid transparent;
  border-radius: 10px;
  background: transparent;
  color: var(--ink-body);
  font-size: 19px;
  cursor: pointer;
  transition: all 0.12s ease-out;
}
.icon-field-popper .if-cell:hover {
  background: color-mix(in srgb, var(--brand-600) 10%, transparent);
  color: var(--brand-600);
}
.icon-field-popper .if-cell.on {
  border-color: var(--brand-600);
  background: color-mix(in srgb, var(--brand-600) 14%, transparent);
  color: var(--brand-600);
}
.icon-field-popper .if-empty {
  padding: 24px 0;
  color: var(--ink-muted);
  font-size: 12.5px;
  text-align: center;
}

/* 图标库 / Emoji 标签切换 */
.icon-field-popper .if-tabs {
  display: flex;
  border-bottom: 1px solid var(--line);
}
.icon-field-popper .if-tab {
  flex: 1;
  padding: 9px 0;
  border: 0;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: var(--ink-muted);
  font-size: 12px;
  letter-spacing: 0.04em;
  cursor: pointer;
  transition:
    color 0.12s,
    border-color 0.12s;
}
.icon-field-popper .if-tab:hover {
  color: var(--ink-strong);
}
.icon-field-popper .if-tab.on {
  color: var(--brand-600);
  border-bottom-color: var(--brand-600);
}

/* Emoji:当前值 + 直接输入框(支持任意 emoji) */
.icon-field-popper .if-emoji-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border-bottom: 1px solid var(--line);
}
.icon-field-popper .if-emoji-cur {
  width: 30px;
  height: 30px;
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 22px;
  line-height: 1;
  border-radius: 8px;
  background: color-mix(in srgb, var(--ink-body) 6%, transparent);
}
.icon-field-popper .if-emoji-field {
  flex: 1;
  min-width: 0;
  border: 1px solid var(--line);
  border-radius: 8px;
  outline: none;
  padding: 6px 10px;
  background: var(--surface-base);
  color: var(--ink-strong);
  font-size: 16px;
}
.icon-field-popper .if-emoji-field:focus {
  border-color: var(--brand-600);
}

/* Emoji 分类 chips */
.icon-field-popper .if-cats {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  padding: 8px 12px 4px;
}
.icon-field-popper .if-cat {
  padding: 2px 8px;
  border: 1px solid transparent;
  border-radius: 999px;
  background: color-mix(in srgb, var(--ink-body) 5%, transparent);
  color: var(--ink-muted);
  font-size: 11px;
  cursor: pointer;
  transition: all 0.12s;
}
.icon-field-popper .if-cat:hover {
  color: var(--ink-strong);
}
.icon-field-popper .if-cat.on {
  background: color-mix(in srgb, var(--brand-600) 12%, transparent);
  color: var(--brand-600);
}

/* Emoji 网格:比线性图标窄,每行多放几个 */
.icon-field-popper .if-grid--emoji {
  grid-template-columns: repeat(8, 1fr);
  gap: 2px;
}
.icon-field-popper .if-cell--emoji {
  font-size: 20px;
  border-radius: 8px;
}
.icon-field-popper .if-cell--emoji:hover {
  background: color-mix(in srgb, var(--brand-600) 10%, transparent);
}

.icon-field-popper .if-emoji-foot {
  display: flex;
  justify-content: flex-end;
  padding: 8px 12px;
  border-top: 1px solid var(--line);
}

/* 配色区 */
.icon-field-popper .if-colors {
  border-top: 1px solid var(--line);
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  background: color-mix(in srgb, var(--surface-base) 50%, var(--surface-panel));
}
.icon-field-popper .if-color-row {
  display: flex;
  align-items: center;
  gap: 10px;
}
.icon-field-popper .if-color-label {
  flex: 0 0 40px;
  color: var(--ink-muted);
  font-size: 12px;
}
.icon-field-popper .if-swatches {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.icon-field-popper .if-swatch {
  display: grid;
  place-items: center;
  width: 22px;
  height: 22px;
  padding: 0;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: var(--surface-panel);
  color: var(--ink-faint);
  cursor: pointer;
  transition: all 0.12s ease-out;
}
.icon-field-popper .if-swatch:hover {
  border-color: var(--brand-600);
}
.icon-field-popper .if-swatch.on {
  border-color: var(--brand-600);
  box-shadow: 0 0 0 2px color-mix(in srgb, var(--brand-600) 22%, transparent);
}
.icon-field-popper .if-swatch-dot {
  width: 14px;
  height: 14px;
  border-radius: 999px;
}
.icon-field-popper .if-swatch-dot.bordered {
  border: 1px solid color-mix(in srgb, var(--ink-body) 22%, transparent);
}
.icon-field-popper .if-swatch-none {
  font-size: 12px;
  color: var(--ink-faint);
}
.icon-field-popper .if-done {
  align-self: flex-end;
  height: 28px;
  padding: 0 16px;
  border: none;
  border-radius: 999px;
  background: var(--brand-600);
  color: #fff;
  font-size: 12.5px;
  cursor: pointer;
}
.icon-field-popper .if-done:hover {
  background: color-mix(in srgb, var(--brand-600) 88%, black);
}
</style>
