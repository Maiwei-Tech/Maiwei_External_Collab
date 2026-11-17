<script setup lang="ts">
import { computed, reactive } from "vue";
import {
  DIVISOR_PRESETS,
  calcVolumetric,
  type DimUnit,
  type WeightUnit
} from "../logic/volumetric";

const form = reactive({
  length: 40,
  width: 30,
  height: 20,
  dimUnit: "cm" as DimUnit,
  actualWeight: 3,
  weightUnit: "kg" as WeightUnit,
  divisorKey: "express" as string,
  customDivisor: 5000
});

const divisor = computed(() => {
  if (form.divisorKey === "custom") return form.customDivisor || 5000;
  return DIVISOR_PRESETS.find(p => p.key === form.divisorKey)?.value ?? 5000;
});

const result = computed(() =>
  calcVolumetric({
    length: form.length,
    width: form.width,
    height: form.height,
    dimUnit: form.dimUnit,
    actualWeight: form.actualWeight,
    weightUnit: form.weightUnit,
    divisor: divisor.value
  })
);

const isCustom = computed(() => form.divisorKey === "custom");

function fmtKg(v: number): string {
  if (!isFinite(v)) return "—";
  return v.toFixed(v < 10 ? 3 : 2);
}

function fmtInt(v: number): string {
  if (!isFinite(v)) return "—";
  return new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 }).format(v);
}

const governMsg = computed(() => {
  const r = result.value;
  const diff = Math.abs(r.volumetricKg - r.actualKg);
  if (r.governedBy === "equal") return "体积重与实重相等,均可计费。";
  if (r.governedBy === "volumetric")
    return `体积重计费,比实重高 ${fmtKg(diff)} kg —— 抛货,建议压缩包装。`;
  return `实重计费,比体积重高 ${fmtKg(diff)} kg —— 实重货。`;
});

const tone = computed(() =>
  result.value.governedBy === "volumetric" ? "warn" : "good"
);
</script>

<template>
  <div class="vw">
    <!-- 输入 -->
    <div class="vw-inputs">
      <div class="vw-group">
        <div class="vw-group-head">
          <span>包裹尺寸</span>
          <div class="vw-seg">
            <button
              type="button"
              :class="{ active: form.dimUnit === 'cm' }"
              @click="form.dimUnit = 'cm'"
            >
              cm
            </button>
            <button
              type="button"
              :class="{ active: form.dimUnit === 'in' }"
              @click="form.dimUnit = 'in'"
            >
              in
            </button>
          </div>
        </div>
        <div class="vw-dims">
          <label>
            <span>长</span>
            <el-input-number
              v-model="form.length"
              :min="0"
              :step="1"
              :precision="2"
              :controls="false"
            />
          </label>
          <i class="vw-x">×</i>
          <label>
            <span>宽</span>
            <el-input-number
              v-model="form.width"
              :min="0"
              :step="1"
              :precision="2"
              :controls="false"
            />
          </label>
          <i class="vw-x">×</i>
          <label>
            <span>高</span>
            <el-input-number
              v-model="form.height"
              :min="0"
              :step="1"
              :precision="2"
              :controls="false"
            />
          </label>
        </div>
      </div>

      <div class="vw-group">
        <div class="vw-group-head">
          <span>实际重量</span>
          <div class="vw-seg">
            <button
              type="button"
              :class="{ active: form.weightUnit === 'kg' }"
              @click="form.weightUnit = 'kg'"
            >
              kg
            </button>
            <button
              type="button"
              :class="{ active: form.weightUnit === 'lb' }"
              @click="form.weightUnit = 'lb'"
            >
              lb
            </button>
          </div>
        </div>
        <el-input-number
          v-model="form.actualWeight"
          class="vw-weight"
          :min="0"
          :step="0.1"
          :precision="3"
          :controls="false"
        />
      </div>

      <div class="vw-group">
        <div class="vw-group-head"><span>体积系数</span></div>
        <div class="vw-divisors">
          <button
            v-for="p in DIVISOR_PRESETS"
            :key="p.key"
            type="button"
            class="vw-div-btn"
            :class="{ active: form.divisorKey === p.key }"
            @click="form.divisorKey = p.key"
          >
            <strong>÷{{ p.value }}</strong>
            <small>{{ p.label }}</small>
          </button>
          <button
            type="button"
            class="vw-div-btn"
            :class="{ active: isCustom }"
            @click="form.divisorKey = 'custom'"
          >
            <strong>自定义</strong>
            <small>cm³/kg</small>
          </button>
        </div>
        <el-input-number
          v-if="isCustom"
          v-model="form.customDivisor"
          class="vw-custom"
          :min="1"
          :step="100"
          :precision="0"
          :controls="false"
          placeholder="如 5000"
        />
      </div>
    </div>

    <!-- 结果 -->
    <div class="vw-out">
      <div class="vw-hero" :class="tone">
        <span class="vw-hero-label">计费重 · CHARGEABLE</span>
        <strong class="vw-hero-value"
          >{{ fmtKg(result.chargeableKg) }} <em>kg</em></strong
        >
        <span class="vw-hero-sub">≈ {{ fmtKg(result.chargeableLb) }} lb</span>
      </div>

      <div class="vw-metrics">
        <div
          class="vw-metric"
          :class="{ hit: result.governedBy === 'volumetric' }"
        >
          <span>体积重</span>
          <strong>{{ fmtKg(result.volumetricKg) }} kg</strong>
          <small>L×W×H ÷ {{ divisor }}</small>
        </div>
        <div class="vw-metric" :class="{ hit: result.governedBy === 'actual' }">
          <span>实重</span>
          <strong>{{ fmtKg(result.actualKg) }} kg</strong>
          <small>{{ fmtKg(result.actualLb) }} lb</small>
        </div>
        <div class="vw-metric">
          <span>体积</span>
          <strong>{{ fmtInt(result.volumeCm3) }} <em>cm³</em></strong>
          <small>{{ (result.volumeCm3 / 1e6).toFixed(4) }} m³</small>
        </div>
      </div>

      <p class="vw-note" :class="tone">{{ governMsg }}</p>
    </div>
  </div>
</template>

<style scoped lang="scss">
/* 限宽居中:保留输入 / 结果两栏,但宽屏上不再拉伸铺满 */
.vw {
  display: grid;
  grid-template-columns: minmax(300px, 360px) minmax(0, 1fr);
  gap: 22px;
  align-items: start;
  max-width: 760px;
  margin: 0 auto;
}

/* ---- inputs ---- */
.vw-inputs {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.vw-group-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 9px;
  color: var(--ink-muted);
  font-size: var(--text-sm);
  font-weight: 600;
}

.vw-seg {
  display: inline-flex;
  padding: 2px;
  background: var(--surface-sunken);
  border: 1px solid var(--line);
  border-radius: 9px;

  button {
    min-width: 38px;
    min-height: 26px;
    padding: 3px 12px;
    color: var(--ink-muted);
    font-family: var(--font-mono);
    font-size: var(--text-sm);
    cursor: pointer;
    background: transparent;
    border: 0;
    border-radius: 7px;
    transition:
      color 0.16s,
      background 0.16s,
      box-shadow 0.16s;

    &.active {
      color: #fff;
      background: var(--brand-600);
      box-shadow: 0 1px 4px
        color-mix(in srgb, var(--brand-600) 32%, transparent);
    }
  }
}

.vw-dims {
  display: flex;
  gap: 7px;
  align-items: flex-end;

  label {
    display: flex;
    flex: 1;
    flex-direction: column;
    gap: 4px;

    span {
      color: var(--ink-faint);
      font-size: var(--text-xs);
    }
  }

  :deep(.el-input-number) {
    width: 100%;
  }
}

.vw-x {
  padding-bottom: 9px;
  color: var(--ink-ghost);
  font-style: normal;
}

.vw-weight,
.vw-custom {
  width: 100%;
  margin-top: 9px;
}

.vw-divisors {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 9px;
}

.vw-div-btn {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 10px 12px;
  text-align: left;
  cursor: pointer;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 10px;
  transition:
    border-color 0.16s,
    background 0.16s,
    transform 0.16s,
    box-shadow 0.16s;

  strong {
    color: var(--ink-strong);
    font-family: var(--font-mono);
    font-size: var(--text-base);
    font-variant-numeric: tabular-nums;
  }

  small {
    color: var(--ink-faint);
    font-size: 11px;
    line-height: 1.25;
  }

  &:hover:not(.active) {
    border-color: color-mix(in srgb, var(--brand-600) 36%, var(--line));
    background: color-mix(in srgb, var(--brand-600) 4%, var(--surface-panel));
  }

  &.active {
    background: color-mix(in srgb, var(--brand-600) 8%, var(--surface-panel));
    border-color: var(--brand-600);
    box-shadow: 0 0 0 1px var(--brand-600) inset;

    strong {
      color: var(--brand-600);
    }
  }
}

.vw :deep(.el-input__wrapper) {
  min-height: 36px;
  background: color-mix(
    in srgb,
    var(--surface-sunken) 55%,
    var(--surface-panel)
  );
  border-radius: 9px;
  box-shadow: 0 0 0 1px var(--line) inset;
}

.vw :deep(.el-input__wrapper.is-focus) {
  box-shadow: 0 0 0 1px var(--brand-600) inset;
}

.vw :deep(.el-input__inner) {
  color: var(--ink-strong);
  font-family: var(--font-mono);
  font-size: var(--text-base);
  font-variant-numeric: tabular-nums;
  text-align: left;
}

/* ---- output ---- */
.vw-out {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.vw-hero {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 20px 22px;
  border: 1px solid var(--line);
  border-radius: 14px;
  box-shadow:
    0 1px 2px color-mix(in srgb, var(--ink-900) 5%, transparent),
    0 8px 24px color-mix(in srgb, var(--ink-900) 6%, transparent);

  &.good {
    background: color-mix(in srgb, var(--success) 8%, var(--surface-panel));
    border-color: color-mix(in srgb, var(--success) 28%, var(--line));
  }

  &.warn {
    background: color-mix(in srgb, var(--warning) 10%, var(--surface-panel));
    border-color: color-mix(in srgb, var(--warning) 30%, var(--line));
  }
}

.vw-hero-label {
  color: var(--ink-muted);
  font-size: var(--text-xs);
  font-weight: 700;
  letter-spacing: 0.06em;
}

.vw-hero-value {
  color: var(--ink-strong);
  font-family: var(--font-mono);
  font-size: var(--text-2xl);
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  line-height: 1.02;
  letter-spacing: -0.01em;

  em {
    font-size: var(--text-lg);
    font-style: normal;
    color: var(--ink-muted);
  }
}

.vw-hero-sub {
  color: var(--ink-muted);
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  font-variant-numeric: tabular-nums;
}

.vw-metrics {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 12px;
}

.vw-metric {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 11px 13px;
  border-right: 1px solid var(--line);
  transition: background 0.16s;

  &:last-child {
    border-right: 0;
  }

  span {
    color: var(--ink-muted);
    font-size: var(--text-xs);
  }

  strong {
    color: var(--ink-strong);
    font-family: var(--font-mono);
    font-size: var(--text-md);
    font-variant-numeric: tabular-nums;

    em {
      font-size: var(--text-xs);
      font-style: normal;
      color: var(--ink-faint);
    }
  }

  small {
    color: var(--ink-faint);
    font-family: var(--font-mono);
    font-size: 11px;
    font-variant-numeric: tabular-nums;
  }

  &.hit {
    background: color-mix(in srgb, var(--brand-600) 9%, var(--surface-panel));

    strong {
      color: var(--brand-600);
    }
  }
}

.vw-note {
  margin: 0;
  padding: 10px 14px;
  font-size: var(--text-sm);
  border-radius: 10px;

  &.good {
    color: var(--success);
    background: color-mix(in srgb, var(--success) 9%, var(--surface-panel));
  }

  &.warn {
    color: var(--warning);
    background: color-mix(in srgb, var(--warning) 11%, var(--surface-panel));
  }
}

@media (max-width: 900px) {
  .vw {
    grid-template-columns: 1fr;
  }
}
</style>
