<script setup lang="ts">
/**
 * 整图 mega prompt 重生成面板 —— 结果页(MegaPromptTab)与历史抽屉(MegaHistoryDetailDrawer)共用。
 *
 * 受控表单:5 个风格旋钮(可编辑)+ 一句 hint + 「重生成」按钮。校验集中在此(5 旋钮非空、
 * hint ≤300)。父组件负责调 API / 落库回显 —— 本组件只 emit 编辑后的 metadata + hint。
 *
 * 折叠式(默认收起),对齐 MegaPromptTab 的 .mp-analysis 内嵌折叠面板手势。
 * STYLE.md:token only、mono eyebrow、字号红线 ≥13.5px、3px brand 竖条。
 */
import { ref, reactive, watch, computed } from "vue";
import type { MegaPromptMetadata } from "@/api/prompt-gen";

const props = withDefaults(
  defineProps<{
    /** 当前 5 旋钮(种子值;重生成成功后父级回显新值会同步进表单) */
    metadata: MegaPromptMetadata | null;
    /** 正在重生成(父级调 API 期间) */
    busy: boolean;
    /** 硬禁用(如初次流还在跑 / 无权) */
    disabled?: boolean;
    /** 失败信息(父级在 catch 里塞进来;「重生成」按钮本身即重试) */
    error?: string | null;
    /** 文案可定制 —— 默认套图提示词(mega)文案;套图直出(draw-dev)复用时传自己的 */
    subtitle?: string;
    submitLabel?: string;
    busyLabel?: string;
    footHint?: string;
    progressLabel?: string;
    estLabel?: string;
    estDuration?: string;
  }>(),
  {
    disabled: false,
    error: null,
    subtitle: "改风格旋钮 + 一句提示,只重跑 composer 重写整段(~40-60s)",
    submitLabel: "重生成提示词",
    busyLabel: "重新组装中…(~40-60s)",
    footHint:
      "5 个旋钮会被逐字锁定用进 6 段 brief;competitor 洞察不参与重生成(保留原值)。",
    progressLabel: "正在重新组装套图提示词…",
    estLabel: "~40-60s",
    estDuration: "50s"
  }
);

const emit = defineEmits<{
  regenerate: [payload: { metadata: MegaPromptMetadata; hint: string }];
}>();

const open = ref(false);

/** 本地可编辑副本;随 props.metadata 变化重置(初次出图种子 / 重生成成功回显) */
const form = reactive<MegaPromptMetadata>({
  palette_hint: "",
  lighting_hint: "",
  material_hint: "",
  style_anchor: "",
  product_name_en: ""
});
const hint = ref("");

watch(
  () => props.metadata,
  m => {
    form.palette_hint = m?.palette_hint || "";
    form.lighting_hint = m?.lighting_hint || "";
    form.material_hint = m?.material_hint || "";
    form.style_anchor = m?.style_anchor || "";
    form.product_name_en = m?.product_name_en || "";
  },
  { immediate: true }
);

/** 5 旋钮全部非空才能提交(都是锁定锚点,upstream 逐字使用) */
const allFilled = computed(
  () =>
    !!form.palette_hint.trim() &&
    !!form.lighting_hint.trim() &&
    !!form.material_hint.trim() &&
    !!form.style_anchor.trim() &&
    !!form.product_name_en.trim()
);
const canSubmit = computed(
  () => allFilled.value && !props.busy && !props.disabled
);

function submit() {
  if (!canSubmit.value) return;
  emit("regenerate", {
    metadata: {
      palette_hint: form.palette_hint.trim(),
      lighting_hint: form.lighting_hint.trim(),
      material_hint: form.material_hint.trim(),
      style_anchor: form.style_anchor.trim(),
      product_name_en: form.product_name_en.trim()
    },
    hint: hint.value.trim()
  });
}
</script>

<template>
  <section class="mrp" :class="{ open }">
    <button class="mrp-bar" type="button" @click="open = !open">
      <span class="mrp-eyebrow mono">重生成 · REGENERATE</span>
      <span class="mrp-hint">{{ subtitle }}</span>
      <span class="mrp-spacer" />
      <span class="mrp-toggle mono">{{ open ? "收起" : "展开" }}</span>
    </button>

    <div v-if="open" class="mrp-body">
      <div v-if="error" class="mrp-err">
        <span class="mrp-err-tag mono">重生成失败</span>
        <span class="mrp-err-text">{{ error }}</span>
      </div>

      <div class="mrp-grid">
        <div class="mrp-field">
          <label class="mrp-label mono">调色板 · PALETTE</label>
          <input
            v-model="form.palette_hint"
            type="text"
            class="mrp-input"
            placeholder="如 cognac brown, cherry red, gold"
            :disabled="busy || disabled"
            maxlength="400"
          />
        </div>
        <div class="mrp-field">
          <label class="mrp-label mono">光线 · LIGHTING</label>
          <input
            v-model="form.lighting_hint"
            type="text"
            class="mrp-input"
            placeholder="如 soft natural window light"
            :disabled="busy || disabled"
            maxlength="400"
          />
        </div>
        <div class="mrp-field">
          <label class="mrp-label mono">材质 · MATERIAL</label>
          <input
            v-model="form.material_hint"
            type="text"
            class="mrp-input"
            placeholder="如 ribbed corduroy, metal hardware"
            :disabled="busy || disabled"
            maxlength="400"
          />
        </div>
        <div class="mrp-field">
          <label class="mrp-label mono">风格锚点 · STYLE</label>
          <input
            v-model="form.style_anchor"
            type="text"
            class="mrp-input"
            placeholder="如 professional product photography"
            :disabled="busy || disabled"
            maxlength="400"
          />
        </div>
        <div class="mrp-field mrp-field-wide">
          <label class="mrp-label mono">英文产品名 · NAME (EN)</label>
          <input
            v-model="form.product_name_en"
            type="text"
            class="mrp-input"
            placeholder="如 corduroy weekender duffel"
            :disabled="busy || disabled"
            maxlength="400"
          />
        </div>
      </div>

      <label class="mrp-label mono mrp-label-hint"
        >追加提示 · HINT <span class="mrp-opt">可选</span></label
      >
      <textarea
        v-model="hint"
        class="mrp-input mrp-textarea"
        placeholder="如 更高级感、更极简 / 把图 5 换成沙滩场景"
        :disabled="busy || disabled"
        maxlength="300"
      />
      <p class="mrp-foot-hint">{{ footHint }}</p>

      <div class="mrp-actions">
        <button
          class="mrp-submit"
          type="button"
          :disabled="!canSubmit"
          @click="submit"
        >
          <span>{{ busy ? busyLabel : submitLabel }}</span>
          <span v-if="!busy" class="mrp-submit-arrow mono">→</span>
        </button>
        <span v-if="!allFilled" class="mrp-warn mono">5 个旋钮都要填</span>
      </div>

      <div
        v-if="busy"
        class="rs-progress"
        data-running="true"
        :style="{ '--est-duration': estDuration }"
      >
        <div class="rs-progress-head">
          <span class="rs-progress-label">{{ progressLabel }}</span>
          <span class="rs-progress-time mono">{{ estLabel }}</span>
        </div>
        <div class="rs-progress-track"><div class="rs-progress-fill" /></div>
      </div>
    </div>
  </section>
</template>

<style scoped lang="scss">
/* 折叠外壳 — 对齐 MegaPromptTab .mp-analysis */
.mrp {
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  overflow: hidden;
  background: var(--surface-panel);
  transition: border-color 0.15s ease-out;
  &.open {
    border-color: color-mix(in srgb, var(--brand-600) 24%, transparent);
  }
}
.mrp-bar {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 18px;
  background: transparent;
  border: 0;
  cursor: pointer;
  font-family: inherit;
  text-align: left;
  transition: background 0.12s ease-out;
  &:hover {
    background: var(--surface-sunken);
  }
}
.mrp-eyebrow {
  font-size: 10.5px;
  letter-spacing: 0.16em;
  text-transform: uppercase;
  color: var(--brand-600);
  font-weight: 600;
  flex-shrink: 0;
}
.mrp-hint {
  font-size: 12.5px;
  color: var(--ink-muted);
}
.mrp-spacer {
  flex: 1;
}
.mrp-toggle {
  font-size: 11px;
  letter-spacing: 0.16em;
  text-transform: uppercase;
  color: var(--ink-faint);
  font-weight: 500;
}

.mrp-body {
  padding: 16px 20px 18px;
  border-top: 1px solid var(--line);
  background: color-mix(in srgb, var(--brand-600) 3%, transparent);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

/* 错误条 — 对齐 .mp-err */
.mrp-err {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  padding: 10px 14px;
  background: color-mix(in srgb, var(--danger) 7%, transparent);
  border: 1px solid color-mix(in srgb, var(--danger) 30%, transparent);
  border-radius: var(--radius-sm);
}
.mrp-err-tag {
  font-size: 11px;
  letter-spacing: 0.16em;
  text-transform: uppercase;
  color: var(--danger);
  font-weight: 700;
  flex-shrink: 0;
}
.mrp-err-text {
  flex: 1;
  font-size: 13.5px;
  color: var(--ink-strong);
  line-height: 1.5;
}

/* 5 旋钮栅格 */
.mrp-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px 16px;
}
.mrp-field {
  display: flex;
  flex-direction: column;
  gap: 5px;
}
.mrp-field-wide {
  grid-column: 1 / -1;
}
.mrp-label {
  font-size: 11px;
  letter-spacing: 0.16em;
  text-transform: uppercase;
  color: var(--ink-faint);
  font-weight: 600;
}
.mrp-label-hint {
  margin-top: 4px;
}
.mrp-opt {
  margin-left: 6px;
  padding: 1px 5px;
  font-size: 10px;
  letter-spacing: 0.1em;
  color: var(--ink-muted);
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: 3px;
}

/* 输入 — 对齐 .cmp-input(字号 14px ≥ 红线) */
.mrp-input {
  width: 100%;
  padding: 10px 13px;
  font-size: 14px;
  font-family: var(--font-sans);
  font-weight: 500;
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  color: var(--ink-strong);
  letter-spacing: -0.005em;
  transition:
    border-color 0.15s,
    background 0.15s,
    box-shadow 0.15s;
  &::placeholder {
    color: var(--ink-faint);
    font-weight: 400;
  }
  &:focus {
    outline: none;
    border-color: var(--brand-600);
    background: var(--surface-panel);
    box-shadow: 0 0 0 3px color-mix(in srgb, var(--brand-600) 10%, transparent);
  }
  &:disabled {
    opacity: 0.55;
    cursor: not-allowed;
  }
}
.mrp-textarea {
  min-height: 60px;
  resize: vertical;
  line-height: 1.55;
}
.mrp-foot-hint {
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--ink-muted);
}

.mrp-actions {
  display: flex;
  align-items: center;
  gap: 14px;
  margin-top: 2px;
}
/* 主按钮 — 对齐 .cmp-submit */
.mrp-submit {
  padding: 12px 22px;
  font-size: 14.5px;
  font-weight: 600;
  font-family: var(--font-sans);
  background: var(--brand-600);
  color: #fff;
  border: 1px solid var(--brand-600);
  border-radius: var(--radius-sm);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 10px;
  letter-spacing: 0.04em;
  transition:
    background 0.15s,
    opacity 0.15s,
    transform 0.06s;
  &:hover:not(:disabled) {
    background: var(--brand-700);
    border-color: var(--brand-700);
  }
  &:active:not(:disabled) {
    transform: translateY(1px);
  }
  &:disabled {
    opacity: 0.35;
    cursor: not-allowed;
  }
}
.mrp-submit-arrow {
  font-size: 16px;
  font-weight: 600;
}
.mrp-warn {
  font-size: 11px;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--ink-faint);
  font-weight: 500;
}

/* 假进度条 — 对齐 MegaPromptTab .rs-progress */
.rs-progress {
  margin-top: 4px;
  padding: 14px 16px 13px;
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}
.rs-progress-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}
.rs-progress-label {
  font-size: 13.5px;
  color: var(--ink-body);
  font-weight: 500;
  letter-spacing: 0;
}
.rs-progress-time {
  font-size: 11px;
  color: var(--ink-faint);
  letter-spacing: 0.06em;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}
.rs-progress-track {
  height: 3px;
  background: var(--surface-sunken);
  border-radius: 2px;
  overflow: hidden;
}
.rs-progress-fill {
  height: 100%;
  width: 0;
  background: var(--brand-600);
  border-radius: 2px;
  box-shadow: 0 0 8px 0 color-mix(in srgb, var(--brand-600) 35%, transparent);
}
.rs-progress[data-running="true"] .rs-progress-fill {
  animation: mrp-fake-progress var(--est-duration, 50s)
    cubic-bezier(0.25, 0.46, 0.45, 0.94) forwards;
}
@keyframes mrp-fake-progress {
  0% {
    width: 0%;
  }
  100% {
    width: 92%;
  }
}

@media (max-width: 720px) {
  .mrp-grid {
    grid-template-columns: 1fr;
  }
}
</style>
