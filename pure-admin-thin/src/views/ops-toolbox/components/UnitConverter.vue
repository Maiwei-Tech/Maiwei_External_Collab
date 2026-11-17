<script setup lang="ts">
import { computed, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import DimensionPreview from "./DimensionPreview.vue";
import {
  UNIT_GROUPS,
  calculateDimensionMeasure,
  convertDimensions,
  convertUnit,
  formatDimensionCopyText,
  formatUnitValue,
  unitGroup,
  type DimensionCount,
  type UnitKind
} from "../logic/units";

const kind = ref<UnitKind>("length");
const group = computed(() => unitGroup(kind.value));

/** 当前作为输入源的单位 code,与其原始文本 */
const fromCode = ref<string>("cm");
const raw = ref<string>("1");

/** 长度分类专属：单值或尺寸组。 */
const lengthMode = ref<"single" | "dimensions">("single");
const dimensionCount = ref<DimensionCount>(2);
const dimensionRaw = reactive(["12", "19", "4"]);
const DIMENSION_LABELS = ["长", "宽", "高"] as const;

const amountNum = computed(() => {
  const n = parseFloat(raw.value);
  return isFinite(n) ? n : NaN;
});

const KIND_DEFAULTS: Record<UnitKind, { code: string; raw: string }> = {
  length: { code: "cm", raw: "1" },
  weight: { code: "kg", raw: "1" },
  temperature: { code: "C", raw: "25" },
  volume: { code: "L", raw: "1" }
};

function selectKind(k: UnitKind) {
  if (k === kind.value) return;
  kind.value = k;
  const d = KIND_DEFAULTS[k];
  fromCode.value = d.code;
  raw.value = d.raw;
}

const formatOut = formatUnitValue;

function displayOf(code: string): string {
  if (code === fromCode.value) return raw.value;
  return formatOut(
    convertUnit(group.value, amountNum.value, fromCode.value, code)
  );
}

function onInput(code: string, e: Event) {
  fromCode.value = code;
  raw.value = (e.target as HTMLInputElement).value;
}

const activeDimensionLabels = computed(() =>
  DIMENSION_LABELS.slice(0, dimensionCount.value)
);

const dimensionValues = computed(() =>
  dimensionRaw.map(value => {
    if (value.trim() === "") return Number.NaN;
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : Number.NaN;
  })
);

const dimensionRows = computed(() =>
  convertDimensions(dimensionValues.value, fromCode.value, dimensionCount.value)
);

const dimensionMeasure = computed(() =>
  calculateDimensionMeasure(
    dimensionValues.value,
    fromCode.value,
    dimensionCount.value
  )
);

const sourceUnit = computed(() =>
  group.value.units.find(unit => unit.code === fromCode.value)
);

function dimensionDisplay(code: string): string {
  const row = dimensionRows.value.find(item => item.code === code);
  return row ? row.values.map(formatOut).join(" × ") : "—";
}

function dimensionCopyText(code: string, unitSymbol: string): string {
  const row = dimensionRows.value.find(item => item.code === code);
  return row ? formatDimensionCopyText(row.values, unitSymbol) : "";
}

interface MeasureItem {
  key: string;
  value: number;
  symbol: string;
}

const measureItems = computed<MeasureItem[]>(() => {
  const measure = dimensionMeasure.value;
  const unit = sourceUnit.value;
  if (!measure || !unit) return [];

  const power = measure.kind === "area" ? "²" : "³";
  const items: MeasureItem[] = [];
  const seen = new Set<string>();
  const push = (key: string, value: number, symbol: string) => {
    if (seen.has(symbol)) return;
    seen.add(symbol);
    items.push({ key, value, symbol });
  };

  push("source", measure.sourceValue, `${unit.symbol}${power}`);
  if (measure.kind === "area") {
    push("cm2", measure.squareCm, "cm²");
    push("m2", measure.squareM, "m²");
  } else {
    push("cm3", measure.cubicCm, "cm³");
    push("liters", measure.liters, "L");
    push("m3", measure.cubicM, "m³");
  }
  return items;
});

function clipboardFallback(text: string) {
  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.style.position = "fixed";
  textarea.style.left = "-9999px";
  document.body.appendChild(textarea);
  textarea.select();
  document.execCommand("copy");
  document.body.removeChild(textarea);
}

async function copyDimensions() {
  const unit = sourceUnit.value;
  if (!unit || !dimensionMeasure.value || !dimensionRows.value.length) return;

  const source = dimensionRaw.slice(0, dimensionCount.value).join(" × ");
  const lines = [
    `${source} ${unit.symbol}`,
    ...dimensionRows.value.map(
      row => `${row.code}  ${row.values.map(formatOut).join(" × ")}`
    ),
    `${dimensionMeasure.value.kind === "area" ? "面积" : "体积"}  ${measureItems.value
      .map(item => `${formatOut(item.value)} ${item.symbol}`)
      .join(" · ")}`
  ];
  const text = lines.join("\n");

  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
    } else {
      clipboardFallback(text);
    }
    ElMessage.success("已复制尺寸结果");
  } catch {
    clipboardFallback(text);
    ElMessage.success("已复制尺寸结果");
  }
}

async function copyDimensionRow(code: string, unitSymbol: string) {
  const text = dimensionCopyText(code, unitSymbol);
  if (!text) return;

  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
    } else {
      clipboardFallback(text);
    }
    ElMessage.success(`已复制 ${text}`);
  } catch {
    clipboardFallback(text);
    ElMessage.success(`已复制 ${text}`);
  }
}
</script>

<template>
  <div class="uc">
    <!-- 维度切换 -->
    <div class="uc-top">
      <div class="uc-kinds" role="tablist">
        <button
          v-for="g in UNIT_GROUPS"
          :key="g.kind"
          type="button"
          class="uc-kind"
          :class="{ active: kind === g.kind }"
          @click="selectKind(g.kind)"
        >
          {{ g.label }}
        </button>
      </div>
      <p class="uc-tip">
        <template v-if="kind === 'length' && lengthMode === 'dimensions'">
          {{ dimensionCount === 2 ? "长 × 宽" : "长 × 宽 × 高" }}同组换算 ·
          当前源
          <b>{{ sourceUnit?.name }}</b>
          <em>{{ sourceUnit?.symbol }}</em>
        </template>
        <template v-else>
          任意一格输入,其余即时换算 · 当前源
          <b>{{ raw || "—" }}</b>
          <em>{{ group.units.find(u => u.code === fromCode)?.symbol }}</em>
        </template>
      </p>
    </div>

    <div
      v-if="kind === 'length'"
      class="uc-length-mode"
      aria-label="长度换算模式"
    >
      <button
        type="button"
        :class="{ active: lengthMode === 'single' }"
        @click="lengthMode = 'single'"
      >
        单值换算
      </button>
      <button
        type="button"
        :class="{ active: lengthMode === 'dimensions' }"
        @click="lengthMode = 'dimensions'"
      >
        尺寸换算
      </button>
    </div>

    <!-- 单位矩阵:每格皆可输入 -->
    <div v-if="kind !== 'length' || lengthMode === 'single'" class="uc-grid">
      <label
        v-for="u in group.units"
        :key="u.code"
        class="uc-cell"
        :class="{ active: u.code === fromCode }"
      >
        <span class="uc-cell-label">
          <span class="name">{{ u.name }}</span>
          <span class="sym">{{ u.symbol }}</span>
        </span>
        <input
          class="uc-input"
          type="text"
          inputmode="decimal"
          autocomplete="off"
          spellcheck="false"
          :value="displayOf(u.code)"
          @input="onInput(u.code, $event)"
        />
      </label>
    </div>

    <div v-else class="uc-dimension">
      <div class="uc-dimension-head">
        <div class="uc-dimension-toggle" aria-label="尺寸维度">
          <button
            type="button"
            :class="{ active: dimensionCount === 2 }"
            @click="dimensionCount = 2"
          >
            二维
          </button>
          <button
            type="button"
            :class="{ active: dimensionCount === 3 }"
            @click="dimensionCount = 3"
          >
            三维
          </button>
        </div>
        <button
          type="button"
          class="uc-copy"
          :disabled="!dimensionMeasure"
          @click="copyDimensions"
        >
          <IconifyIconOffline icon="ph/copy" />
          复制全部
        </button>
      </div>

      <div class="uc-source-picker">
        <span class="uc-section-label">输入单位</span>
        <div class="uc-source-options">
          <button
            v-for="unit in group.units"
            :key="unit.code"
            type="button"
            :class="{ active: unit.code === fromCode }"
            :title="unit.name"
            @click="fromCode = unit.code"
          >
            {{ unit.symbol }}
          </button>
        </div>
      </div>

      <div class="uc-dimension-inputs" :class="{ three: dimensionCount === 3 }">
        <template v-for="(label, index) in activeDimensionLabels" :key="label">
          <span v-if="index > 0" class="uc-times">×</span>
          <label class="uc-dimension-field">
            <span>{{ label }}</span>
            <input
              v-model="dimensionRaw[index]"
              type="text"
              inputmode="decimal"
              autocomplete="off"
              spellcheck="false"
              :aria-label="`${label}（${sourceUnit?.name ?? ''}）`"
            />
          </label>
        </template>
      </div>

      <DimensionPreview
        :values="dimensionValues"
        :dimension-count="dimensionCount"
        :unit-symbol="sourceUnit?.symbol ?? ''"
      />

      <div class="uc-results" aria-live="polite">
        <button
          v-for="unit in group.units"
          :key="unit.code"
          type="button"
          class="uc-result-row"
          :class="{ active: unit.code === fromCode }"
          :disabled="!dimensionCopyText(unit.code, unit.symbol)"
          :aria-label="
            dimensionCopyText(unit.code, unit.symbol)
              ? `复制${unit.name}尺寸：${dimensionCopyText(unit.code, unit.symbol)}`
              : `${unit.name}尺寸无可复制结果`
          "
          :title="
            dimensionCopyText(unit.code, unit.symbol)
              ? `点击复制 ${dimensionCopyText(unit.code, unit.symbol)}`
              : undefined
          "
          @click="copyDimensionRow(unit.code, unit.symbol)"
        >
          <span class="uc-result-unit">
            <strong>{{ unit.name }}</strong>
            <small>{{ unit.symbol }}</small>
          </span>
          <span class="uc-result-value">{{ dimensionDisplay(unit.code) }}</span>
          <span
            v-if="dimensionCopyText(unit.code, unit.symbol)"
            class="uc-result-copy"
            aria-hidden="true"
          >
            <span>点击复制</span>
            <IconifyIconOffline icon="ph/copy" />
          </span>
        </button>
      </div>

      <div class="uc-measure" :class="{ empty: !measureItems.length }">
        <span class="uc-measure-label">
          {{ dimensionCount === 2 ? "面积" : "体积" }}
        </span>
        <div v-if="measureItems.length" class="uc-measure-values">
          <span v-for="item in measureItems" :key="item.key">
            <strong>{{ formatOut(item.value) }}</strong>
            <em>{{ item.symbol }}</em>
          </span>
        </div>
        <span v-else class="uc-measure-placeholder"
          >输入完整尺寸后自动计算</span
        >
      </div>
    </div>
  </div>
</template>

<style scoped lang="scss">
/* 限宽居中:宽屏上不铺满、视线集中 */
.uc {
  display: flex;
  flex-direction: column;
  gap: 18px;
  max-width: 600px;
  margin: 0 auto;
}

.uc-top {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 16px;
  align-items: center;
}

.uc-kinds {
  display: inline-flex;
  padding: 3px;
  background: var(--surface-sunken);
  border: 1px solid var(--line);
  border-radius: 11px;
}

.uc-kind {
  min-height: 32px;
  padding: 5px 18px;
  color: var(--ink-muted);
  font-size: var(--text-base);
  font-weight: 600;
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: 8px;
  transition:
    color 0.16s,
    background 0.16s,
    box-shadow 0.16s;

  &:hover {
    color: var(--ink-strong);
  }

  &.active {
    color: var(--brand-600);
    background: var(--surface-panel);
    box-shadow: 0 1px 4px color-mix(in srgb, var(--ink-900) 10%, transparent);
  }
}

.uc-tip {
  margin: 0;
  color: var(--ink-faint);
  font-size: var(--text-sm);

  b {
    color: var(--ink-strong);
    font-family: var(--font-mono);
    font-variant-numeric: tabular-nums;
  }

  em {
    margin-left: 3px;
    color: var(--ink-muted);
    font-style: normal;
  }
}

.uc-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
  gap: 12px;
}

.uc-cell {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 14px 16px;
  cursor: text;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 12px;
  transition:
    border-color 0.16s,
    background 0.16s,
    transform 0.16s,
    box-shadow 0.16s;

  &:hover:not(.active) {
    border-color: color-mix(in srgb, var(--brand-600) 32%, var(--line));
    background: color-mix(in srgb, var(--brand-600) 3%, var(--surface-panel));
  }

  /* 当前输入源:品牌色描边 + 浅底,明确「这是源」 */
  &.active {
    background: color-mix(in srgb, var(--brand-600) 6%, var(--surface-panel));
    border-color: var(--brand-600);
    box-shadow:
      0 0 0 1px var(--brand-600) inset,
      0 2px 12px color-mix(in srgb, var(--brand-600) 16%, transparent);
  }
}

.uc-cell-label {
  display: flex;
  gap: 6px;
  align-items: baseline;
  justify-content: space-between;

  .name {
    color: var(--ink-muted);
    font-size: var(--text-sm);
    font-weight: 600;
  }

  .sym {
    color: var(--ink-ghost);
    font-family: var(--font-mono);
    font-size: var(--text-xs);
  }
}

.uc-cell.active .uc-cell-label .name {
  color: var(--brand-600);
}

.uc-input {
  width: 100%;
  min-height: 34px;
  padding: 3px 0;
  color: var(--ink-strong);
  font-family: var(--font-mono);
  font-size: var(--text-xl);
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  background: transparent;
  border: 0;
  border-bottom: 1.5px solid var(--line);
  outline: none;
  transition: border-color 0.16s;

  &:focus {
    border-bottom-color: var(--brand-600);
  }
}

.uc-cell.active .uc-input {
  color: var(--brand-600);
  border-bottom-color: color-mix(in srgb, var(--brand-600) 45%, var(--line));
}

/* ---- 长度：单值 / 尺寸组 ---- */
.uc-length-mode,
.uc-dimension-toggle {
  display: inline-flex;
  align-self: flex-start;
  padding: 3px;
  background: var(--surface-sunken);
  border: 1px solid var(--line);
  border-radius: 10px;

  button {
    min-height: 30px;
    padding: 4px 14px;
    color: var(--ink-muted);
    font-size: var(--text-sm);
    font-weight: 600;
    cursor: pointer;
    background: transparent;
    border: 0;
    border-radius: 7px;

    &.active {
      color: var(--brand-600);
      background: var(--surface-panel);
      box-shadow: 0 1px 4px color-mix(in srgb, var(--ink-900) 10%, transparent);
    }
  }
}

.uc-dimension {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.uc-dimension-head {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
}

.uc-copy {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  justify-content: center;
  min-height: 34px;
  padding: 5px 12px;
  color: var(--ink-body);
  font-size: var(--text-sm);
  font-weight: 600;
  cursor: pointer;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 9px;

  &:hover:not(:disabled) {
    color: var(--brand-600);
    border-color: color-mix(in srgb, var(--brand-600) 40%, var(--line));
  }

  &:disabled {
    cursor: not-allowed;
    opacity: 0.45;
  }
}

.uc-source-picker {
  display: flex;
  gap: 12px;
  align-items: center;
}

.uc-section-label {
  flex: 0 0 auto;
  color: var(--ink-muted);
  font-size: var(--text-sm);
  font-weight: 600;
}

.uc-source-options {
  display: grid;
  flex: 1;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 6px;

  button {
    min-width: 0;
    min-height: 32px;
    padding: 4px 6px;
    overflow: hidden;
    color: var(--ink-muted);
    font-family: var(--font-mono);
    font-size: var(--text-sm);
    font-weight: 700;
    text-overflow: ellipsis;
    cursor: pointer;
    background: var(--surface-panel);
    border: 1px solid var(--line);
    border-radius: 8px;

    &.active {
      color: var(--brand-600);
      background: color-mix(in srgb, var(--brand-600) 7%, var(--surface-panel));
      border-color: var(--brand-600);
    }
  }
}

.uc-dimension-inputs {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  gap: 8px;
  align-items: end;

  &.three {
    grid-template-columns:
      minmax(0, 1fr) auto minmax(0, 1fr) auto
      minmax(0, 1fr);
  }
}

.uc-dimension-field {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 6px;
  padding: 11px 13px;
  background: color-mix(
    in srgb,
    var(--surface-sunken) 55%,
    var(--surface-panel)
  );
  border: 1px solid var(--line);
  border-radius: 10px;

  &:focus-within {
    border-color: var(--brand-600);
    box-shadow: 0 0 0 2px color-mix(in srgb, var(--brand-600) 12%, transparent);
  }

  span {
    color: var(--ink-muted);
    font-size: var(--text-sm);
    font-weight: 600;
  }

  input {
    width: 100%;
    min-width: 0;
    padding: 1px 0 4px;
    color: var(--ink-strong);
    font-family: var(--font-mono);
    font-size: var(--text-xl);
    font-weight: 700;
    font-variant-numeric: tabular-nums;
    background: transparent;
    border: 0;
    border-bottom: 1.5px solid var(--line);
    outline: none;

    &:focus {
      border-bottom-color: var(--brand-600);
    }
  }
}

.uc-times {
  padding-bottom: 18px;
  color: var(--ink-ghost);
  font-family: var(--font-mono);
  font-size: var(--text-lg);
}

.uc-results {
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 11px;
}

.uc-result-row {
  display: grid;
  grid-template-columns: 94px minmax(0, 1fr) auto;
  gap: 12px;
  align-items: center;
  width: 100%;
  padding: 10px 13px;
  text-align: left;
  cursor: pointer;
  background: var(--surface-panel);
  border: 0;
  border-bottom: 1px solid var(--line);

  &:last-child {
    border-bottom: 0;
  }

  &:hover:not(:disabled, .active) {
    background: color-mix(in srgb, var(--brand-600) 4%, var(--surface-panel));
  }

  &:focus-visible {
    position: relative;
    z-index: 1;
    outline: 2px solid var(--brand-600);
    outline-offset: -2px;
  }

  &:hover:not(:disabled),
  &:focus-visible {
    .uc-result-copy {
      color: var(--brand-600);
    }
  }

  &:disabled {
    cursor: not-allowed;
    opacity: 0.55;
  }

  &.active {
    background: color-mix(in srgb, var(--brand-600) 8%, var(--surface-panel));

    .uc-result-unit strong,
    .uc-result-value {
      color: var(--brand-600);
    }
  }
}

.uc-result-unit {
  display: flex;
  gap: 6px;
  align-items: baseline;

  strong {
    color: var(--ink-muted);
    font-size: var(--text-sm);
  }

  small {
    color: var(--ink-ghost);
    font-family: var(--font-mono);
    font-size: var(--text-xs);
  }
}

.uc-result-value {
  min-width: 0;
  overflow-wrap: anywhere;
  color: var(--ink-strong);
  font-family: var(--font-mono);
  font-size: var(--text-md);
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  text-align: right;
}

.uc-result-copy {
  display: inline-flex;
  gap: 5px;
  align-items: center;
  color: var(--ink-ghost);
  font-size: var(--text-sm);
  white-space: nowrap;
  transition: color 0.15s ease;

  svg {
    flex: 0 0 auto;
    font-size: var(--text-base);
  }
}

.uc-measure {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 12px;
  align-items: center;
  padding: 12px 14px;
  background: color-mix(in srgb, var(--brand-600) 6%, var(--surface-panel));
  border: 1px solid color-mix(in srgb, var(--brand-600) 22%, var(--line));
  border-radius: 10px;

  &.empty {
    background: var(--surface-sunken);
    border-color: var(--line);
  }
}

.uc-measure-label {
  color: var(--ink-muted);
  font-size: var(--text-sm);
  font-weight: 700;
}

.uc-measure-values {
  display: flex;
  flex-wrap: wrap;
  gap: 7px 16px;
  justify-content: flex-end;

  span {
    display: inline-flex;
    gap: 4px;
    align-items: baseline;
  }

  strong {
    color: var(--brand-600);
    font-family: var(--font-mono);
    font-size: var(--text-md);
    font-variant-numeric: tabular-nums;
  }

  em {
    color: var(--ink-muted);
    font-family: var(--font-mono);
    font-size: var(--text-sm);
    font-style: normal;
  }
}

.uc-measure-placeholder {
  color: var(--ink-faint);
  font-size: var(--text-sm);
  text-align: right;
}

@media (max-width: 520px) {
  .uc {
    gap: 14px;
  }

  .uc-source-picker {
    align-items: stretch;
    flex-direction: column;
    gap: 7px;
  }

  .uc-dimension-inputs {
    gap: 4px;
  }

  .uc-dimension-field {
    padding: 9px 8px;
  }

  .uc-times {
    padding-bottom: 16px;
    font-size: var(--text-base);
  }

  .uc-result-row {
    grid-template-columns: 74px minmax(0, 1fr) auto;
    gap: 8px;
    padding: 10px;
  }

  .uc-result-copy span {
    display: none;
  }

  .uc-measure {
    grid-template-columns: 1fr;
    gap: 8px;
  }

  .uc-measure-values {
    justify-content: flex-start;
  }

  .uc-measure-placeholder {
    text-align: left;
  }
}
</style>
