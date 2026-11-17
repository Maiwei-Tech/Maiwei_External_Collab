<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { Candidate, Requirements, SourceData } from "@/api/supply-chain";
import {
  MARKET_CONFIGS,
  type FbaProgram,
  type MarketKey
} from "../profit-calculator/calculator";
import {
  comparePackage,
  fulfillmentResult,
  packageMeasurement,
  parseSourcingRange,
  sourcingMarket
} from "./fulfillment-guide";
import { displayValue } from "./logic";

const props = defineProps<{
  requirements: Requirements;
  candidate?: Candidate;
  source?: SourceData | null;
  sourceIsCurrent: boolean;
}>();
const market = ref<MarketKey | null>(null);
const program = ref<FbaProgram>("standard");
watch(
  () => props.requirements.country,
  value => {
    market.value = sourcingMarket(value);
  },
  { immediate: true }
);
const config = computed(() =>
  market.value ? MARKET_CONFIGS[market.value] : null
);
const range = computed(() => parseSourcingRange(props.requirements));
const supplierMeasure = computed(() => packageMeasurement(props.candidate));
const sourceMeasure = computed(() => packageMeasurement(props.source));
const supplierWarnings = computed(() =>
  comparePackage(supplierMeasure.value, range.value)
);
const cases = computed(() => {
  const same =
    range.value.lower &&
    JSON.stringify(range.value.lower) === JSON.stringify(range.value.upper);
  const rows = [];
  if (range.value.lower && !same)
    rows.push({
      key: "lower",
      title: "需求下限组合",
      measure: range.value.lower
    });
  if (range.value.upper)
    rows.push({
      key: "upper",
      title: same ? "需求规格" : "需求上限组合",
      measure: range.value.upper
    });
  if (props.candidate?.id || props.candidate?.supplier_name)
    rows.push({
      key: "supplier",
      title: "当前供应商包装",
      measure: supplierMeasure.value
    });
  if (props.source?.match_state === "matched")
    rows.push({
      key: "source",
      title: props.sourceIsCurrent ? "现有商品包装" : "导入时商品包装",
      measure: sourceMeasure.value
    });
  return rows.map(row => ({
    ...row,
    estimate: market.value
      ? fulfillmentResult(row.measure, market.value, program.value)
      : null
  }));
});
const crossTier = computed(() => {
  const lower = cases.value.find(row => row.key === "lower")?.estimate;
  const upper = cases.value.find(row => row.key === "upper")?.estimate;
  return (
    lower &&
    upper &&
    ["sizeName", "tierName", "effectiveProgram"].some(
      key => lower.result[key] !== upper.result[key]
    )
  );
});
const grams = (kg: number) => Math.round(kg * 100000) / 100;
</script>

<template>
  <section class="sc-fulfillment" aria-label="寻源尾程档位参考">
    <header class="sc-fulfillment-heading">
      <h3>寻源尾程参考 <span>FBA</span></h3>
      <div class="sc-fulfillment-controls">
        <el-select
          v-model="market"
          placeholder="选择参考市场"
          aria-label="任务尾程市场"
          clearable
        >
          <el-option
            v-for="item in Object.values(MARKET_CONFIGS)"
            :key="item.key"
            :value="item.key"
            :label="`${item.label} · ${item.currencyCode}`"
          />
        </el-select>
        <el-radio-group v-model="program" aria-label="任务尾程档位">
          <el-radio-button value="standard">标准档</el-radio-button>
          <el-radio-button value="low-price">低价档</el-radio-button>
        </el-radio-group>
      </div>
    </header>
    <dl class="sc-fulfillment-original">
      <div>
        <dt>运营尺寸范围</dt>
        <dd>{{ displayValue(requirements["尺寸范围"]) }}</dd>
      </div>
      <div>
        <dt>运营重量范围</dt>
        <dd>{{ displayValue(requirements["重量范围"]) }}</dd>
      </div>
    </dl>
    <p
      v-for="issue in range.issues"
      :key="issue"
      class="sc-fulfillment-warning"
    >
      {{ issue }}
    </p>
    <p
      v-if="range.basis === 'unknown' && range.upper"
      class="sc-fulfillment-warning"
    >
      需求未注明包装口径，以下仅假设原文为销售包装范围试算，须核实包装与毛重。
    </p>
    <p v-if="range.upper && !range.lower" class="sc-fulfillment-note">
      原文仅给出上限，未推定下限；边界按上限保守核对。
    </p>
    <p v-if="!market" class="sc-fulfillment-warning">
      目标国家未填写或无对应内置费率（{{
        displayValue(requirements.country)
      }}），尚未判定尾程档位。
    </p>
    <template v-else>
      <p class="sc-fulfillment-note">
        {{ config.lowPriceRule }}。当前为档位试算，实际资格还需核对售价与类目。
      </p>
      <p v-if="market === 'EU'" class="sc-fulfillment-note">
        欧洲为计算器通用预设，不代表各国独立报价。
      </p>
      <p v-if="market === 'FR'" class="sc-fulfillment-note">
        法国独立费率 ·
        本地及泛欧FBA基础费（2026-04-17价表FR列），未含燃油/物流附加费及其他附加项。
        <a
          href="https://m.media-amazon.com/images/G/02/sell/images/260410-FBA-Rate-Card-FR.pdf"
          target="_blank"
          rel="noopener noreferrer"
          >查看官方价表</a
        >
      </p>
      <p v-if="config.deliveryFeeTaxRatePct" class="sc-fulfillment-note">
        以下配送费未含 {{ config.deliveryFeeTaxRatePct }}% 配送税。
      </p>
      <p v-if="crossTier" class="sc-fulfillment-warning" role="status">
        需求上下限跨档，采购需同时控制包装厚度和重量，不能只按较低档费用找货。
      </p>
      <div class="sc-fulfillment-grid">
        <article
          v-for="row in cases"
          :key="row.key"
          class="sc-fulfillment-case"
          :data-fee-case="row.key"
        >
          <h4>{{ row.title }}</h4>
          <template v-if="row.measure && row.estimate">
            <p class="sc-fulfillment-measure">
              {{ row.measure.lengthCm }} × {{ row.measure.widthCm }} ×
              {{ row.measure.heightCm }} cm ·
              {{ grams(row.measure.weightKg) }} g
            </p>
            <template v-if="row.estimate.tariff">
              <strong
                >{{ row.estimate.result.sizeName }} ·
                {{ row.estimate.result.tierName }}</strong
              >
              <p class="sc-fulfillment-fee">
                {{ row.estimate.feeLocal.toFixed(2) }}
                <span>{{ config.currencyCode }} / 件</span>
              </p>
              <p
                v-if="row.estimate.result.effectiveProgram !== program"
                class="sc-fulfillment-warning"
              >
                低价超档，按标准档参考
              </p>
              <p>
                计费重 {{ grams(row.estimate.result.billableWeightKg) }} g ·
                {{
                  row.estimate.result.weightMode === "actual"
                    ? "实重"
                    : "实重 / 体积重取大"
                }}
              </p>
              <p>距该重量档上限 {{ row.estimate.remainingWeightG }} g</p>
            </template>
            <p v-else class="sc-fulfillment-warning">
              超出内置档位，待核价；不沿用计算器的超档估算价。
            </p>
          </template>
          <p v-else class="sc-fulfillment-note">
            销售包装长宽高或毛重不完整，暂不判定。
          </p>
        </article>
      </div>
    </template>
    <p
      v-for="warning in supplierWarnings"
      :key="warning"
      class="sc-fulfillment-warning"
    >
      {{ warning }}，需核对方案。
    </p>
    <p class="sc-fulfillment-note">
      范围边界为组合试算，不代表中间每个规格的最低/最高费用。仅作寻源参考，不自动改变采购需求或审核结论。
    </p>
  </section>
</template>

<style scoped lang="scss">
.sc-fulfillment {
  container: fulfillment / inline-size;
  padding: 18px 0;
  border-block: 1px solid var(--line);
  font-size: var(--text-base);
}
.sc-fulfillment-heading,
.sc-fulfillment-controls {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
}
.sc-fulfillment-heading h3,
.sc-fulfillment-case h4 {
  margin: 0;
  color: var(--ink-strong);
  font-size: var(--text-md);
}
.sc-fulfillment-heading h3 span {
  margin-left: 8px;
  color: var(--ink-muted);
  font-family: var(--font-mono);
  font-size: var(--text-base);
}
.sc-fulfillment-controls :deep(.el-select) {
  width: 170px;
}
.sc-fulfillment-controls :deep(.el-radio-button__inner) {
  font-size: var(--text-base);
}
.sc-fulfillment-original,
.sc-fulfillment-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  margin: 16px 0;
}
.sc-fulfillment-original dt {
  color: var(--ink-muted);
}
.sc-fulfillment-original dd {
  margin: 4px 0 0;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}
.sc-fulfillment-case {
  min-width: 0;
  padding: 14px;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  background: var(--surface-panel);
  overflow-wrap: anywhere;
}
.sc-fulfillment p {
  margin: 8px 0;
}
.sc-fulfillment-note,
.sc-fulfillment-measure {
  color: var(--ink-muted);
}
.sc-fulfillment-warning {
  color: var(--danger);
}
.sc-fulfillment-fee {
  color: var(--brand-600);
  font-family: var(--font-mono);
  font-size: var(--text-xl);
}
.sc-fulfillment-fee span {
  color: var(--ink-muted);
  font-family: var(--font-sans);
  font-size: var(--text-base);
}
@container fulfillment (max-width:520px) {
  .sc-fulfillment-original,
  .sc-fulfillment-grid {
    grid-template-columns: 1fr;
  }
}
</style>
