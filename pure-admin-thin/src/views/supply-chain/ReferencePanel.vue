<script setup lang="ts">
import { computed, ref } from "vue";
import {
  MARKET_CONFIGS,
  getFbaReferenceRows,
  type FbaProgram,
  type FbaReferenceRow,
  type MarketKey
} from "../profit-calculator/calculator";

const markets = Object.values(MARKET_CONFIGS);
const market = ref<MarketKey>("UK");
const program = ref<FbaProgram>("standard");
const selectedMarket = computed(() => MARKET_CONFIGS[market.value]);
const sizeGroups = computed(() => {
  const groups = new Map<string, FbaReferenceRow[]>();
  for (const row of getFbaReferenceRows(market.value, program.value)) {
    const group = groups.get(row.sizeName) ?? [];
    group.push(row);
    groups.set(row.sizeName, group);
  }
  return [...groups].map(([name, rows]) => ({
    name,
    dimensions: rows[0].maxDims,
    weightMode: rows[0].weightMode,
    rows
  }));
});
</script>

<template>
  <div class="sc-reference">
    <section aria-labelledby="sc-fba-title" class="sc-fee-section">
      <header class="sc-fee-heading">
        <h2 id="sc-fba-title">尾程尺寸与费用参考</h2>
        <span
          >毛利计算器预设 · FBA · {{ selectedMarket.currencyCode }} / 件</span
        >
      </header>
      <div class="sc-fee-controls">
        <el-radio-group v-model="market" aria-label="费用参考市场">
          <el-radio-button
            v-for="config in markets"
            :key="config.key"
            :value="config.key"
            >{{ config.label }}</el-radio-button
          >
        </el-radio-group>
        <el-radio-group v-model="program" aria-label="FBA 费率档">
          <el-radio-button value="standard">标准档</el-radio-button>
          <el-radio-button value="low-price">低价档</el-radio-button>
        </el-radio-group>
      </div>
      <div class="sc-fee-rules" aria-live="polite">
        <p>{{ selectedMarket.lowPriceRule }}</p>
        <p v-if="market === 'FR'">
          法国独立FR列 · 2026-04-17价表基础费，未含燃油/物流附加费。
          <a
            href="https://m.media-amazon.com/images/G/02/sell/images/260410-FBA-Rate-Card-FR.pdf"
            target="_blank"
            rel="noopener noreferrer"
            >官方价表与脚注</a
          >
        </p>
        <p>
          体积重（kg）＝ 包装长 × 宽 × 高（cm）÷
          {{ selectedMarket.dimensionalDivisor }}；是否计体积重以各档口径为准。
        </p>
        <p>
          包装尺寸按最长边 × 次长边 × 最短边核对，三边均须在上限内。
          <template v-if="selectedMarket.deliveryFeeTaxRatePct">
            下列配送费未含 {{ selectedMarket.deliveryFeeTaxRatePct }}% 配送税。
          </template>
        </p>
      </div>
      <div class="sc-size-grid">
        <article
          v-for="group in sizeGroups"
          :key="`${market}-${program}-${group.name}`"
          class="sc-size-card"
        >
          <header>
            <h3>{{ group.name }}</h3>
            <p class="sc-size-limit">
              {{ group.dimensions.lengthCm }} × {{ group.dimensions.widthCm }} ×
              {{ group.dimensions.heightCm }} <span>cm</span>
            </p>
            <p>
              {{
                group.weightMode === "actual"
                  ? "按包装实重计费"
                  : "实重 / 体积重取较大值"
              }}
            </p>
          </header>
          <table :aria-label="`${selectedMarket.label}${group.name}配送费`">
            <thead>
              <tr>
                <th scope="col">重量上限</th>
                <th scope="col">{{ selectedMarket.currencyCode }} / 件</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in group.rows" :key="row.tierName">
                <th scope="row">{{ row.tierName }}</th>
                <td>{{ row.feeLocal.toFixed(2) }}</td>
              </tr>
            </tbody>
          </table>
        </article>
      </div>
      <p class="sc-fee-note">
        费率与毛利计算器共用同一份内置档位，不含超档估算、仓储及其他附加费；欧洲沿用计算器的通用欧洲预设，不代表各国独立报价。缺少实际站点、售价或物流信息时，不作利润达标判断。
      </p>
      <p v-if="program === 'low-price'" class="sc-fee-note">
        低价门槛与尺寸、重量限制需同时满足；英国、欧洲超出低价档位时按计算器规则回退标准档。
      </p>
    </section>
  </div>
</template>

<style scoped lang="scss">
.sc-reference {
  container: fee-reference / inline-size;
  min-width: 0;
  padding-inline: clamp(12px, 2%, 28px);
  color: var(--ink-body);
  font-size: var(--text-base);
  line-height: 1.6;
}
.sc-fee-section {
  padding: 20px 0;
}
.sc-fee-heading,
.sc-fee-controls {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
}
.sc-fee-heading {
  margin-bottom: 16px;
}
h2,
h3,
p {
  margin: 0;
}
h2 {
  color: var(--ink-strong);
  font-size: var(--text-lg);
  font-weight: 600;
}
h3 {
  color: var(--ink-strong);
  font-size: var(--text-base);
  font-weight: 600;
}
.sc-fee-heading > span,
.sc-fee-note,
.sc-fee-rules,
.sc-size-card header > p:last-child {
  color: var(--ink-muted);
}
.sc-size-grid {
  display: grid;
  gap: 16px;
}
.sc-size-card {
  min-width: 0;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  background: var(--surface-panel);
  overflow-wrap: anywhere;
}
.sc-size-limit,
td {
  font-family: var(--font-mono);
  font-variant-numeric: tabular-nums;
}
.sc-fee-controls {
  justify-content: flex-start;
  gap: 16px;
}
.sc-fee-controls :deep(.el-radio-button__inner) {
  padding: 10px 16px;
  font-size: var(--text-base);
}
.sc-fee-rules {
  margin: 16px 0;
}
.sc-size-grid {
  grid-template-columns: repeat(3, minmax(0, 1fr));
  align-items: start;
  margin-bottom: 16px;
}
.sc-size-card header {
  padding: 14px 16px;
  border-bottom: 1px solid var(--line);
  background: color-mix(in srgb, var(--brand-600) 4%, var(--surface-panel));
}
.sc-size-limit {
  margin: 6px 0 2px;
  color: var(--ink-strong);
  font-size: var(--text-lg);
}
table {
  width: 100%;
  border-collapse: collapse;
  table-layout: fixed;
}
th,
td {
  padding: 8px 16px;
  text-align: left;
  font-weight: 400;
}
thead th {
  color: var(--ink-muted);
}
tr > :last-child {
  text-align: right;
}
tbody tr {
  border-top: 1px solid var(--line);
}
tbody tr:hover {
  background: var(--surface-base);
}
.sc-fee-note + .sc-fee-note {
  margin-top: 8px;
}
@container fee-reference (max-width: 900px) {
  .sc-size-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@container fee-reference (max-width: 500px) {
  .sc-size-grid {
    grid-template-columns: 1fr;
  }
  .sc-fee-controls :deep(.el-radio-button__inner) {
    padding-inline: 12px;
  }
}
</style>
