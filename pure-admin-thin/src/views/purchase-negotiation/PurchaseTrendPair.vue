<script setup lang="ts">
import { computed, ref, watch } from "vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import EvidenceMiniChart from "./EvidenceMiniChart.vue";
import PurchaseEvidenceTable from "./PurchaseEvidenceTable.vue";
import {
  collaborationTrends,
  trendGrains,
  type TrendGrain
} from "./collaboration-trends";
import type { EvidenceProduct } from "./evidence-data";
const props = withDefaults(
  defineProps<{
    product: EvidenceProduct;
    defaultGrain?: TrendGrain;
    frozen?: boolean;
    detailed?: boolean;
  }>(),
  { defaultGrain: "order", detailed: false }
);
const emit = defineEmits<{ details: [grain: TrendGrain] }>();
const grain = ref<TrendGrain>(props.defaultGrain);
watch(
  () => props.defaultGrain,
  value => {
    grain.value = value;
  }
);
const rows = computed(() =>
  collaborationTrends(props.product, grain.value, "actual")
);
const comparableRows = computed(() =>
  collaborationTrends(props.product, grain.value)
);
const coverage = computed(() => {
  const lines = rows.value.flatMap(row => row.lines);
  const priced = lines.filter(
    b => typeof b.price === "number" && Number.isFinite(b.price) && b.price > 0
  );
  return {
    contexts: new Set(
      priced.map(b => JSON.stringify([b.supplier_id, b.is_tax, b.tax_rate]))
    ).size,
    missing: lines.length - priced.length,
    zero: lines.filter(b => b.price === 0).length,
    pricedOrders: new Set(priced.map(b => b.order_sn)).size
  };
});
const points = computed(() =>
  rows.value.map(r => ({ ...r, value: r.quantity }))
);
const pricePoints = computed(() =>
  rows.value.map(r => ({
    ...r,
    value: r.price,
    quantity: r.priceQuantity,
    amount: r.priceAmount,
    suppliers: r.suppliers,
    note:
      r.priceQuantity < r.quantity
        ? "部分采购行缺少有效价格；均价仅按有价数量计算"
        : "历史采购事实；不同供方或税费条件不代表可直接比价"
  }))
);
const quantityTitle = computed(() =>
  grain.value === "month" ? "月采购量" : "逐单采购量"
);
const priceEmptyReason = computed(() =>
  coverage.value.zero
    ? "源单含零价，待核对\n未计入有效采购价"
    : "未取得有效采购价\n请查看原始采购行核对"
);
</script>
<template>
  <div class="product-trends" :class="{ 'detailed-trends': detailed }">
    <div class="trend-controls">
      <SegmentedControl
        v-model="grain"
        :options="trendGrains"
        :aria-label="product.sku + '量价周期'"
      />
      <el-button
        v-if="!detailed"
        class="studio-ghost negotiation-action trend-details"
        @click="emit('details', grain)"
        >放大量价 / 明细</el-button
      >
    </div>
    <div class="chart-pair">
      <EvidenceMiniChart
        :title="quantityTitle"
        unit="采购单位"
        :currency="product.currency"
        :points="points"
        :expanded="detailed"
      />
      <EvidenceMiniChart
        :title="grain === 'order' ? '逐单采购价' : '月采购均价'"
        :unit="product.currency"
        :currency="product.currency"
        price
        :empty-reason="priceEmptyReason"
        :points="pricePoints"
        :expanded="detailed"
      />
    </div>
    <div class="trend-scroll-hint">
      {{ product.start }}—{{ product.end }} · {{ rows.length
      }}{{ grain === "order" ? "次采购" : "个月" }} · 全期间趋势 ·
      {{ coverage.pricedOrders }}单有价
      <span v-if="coverage.contexts > 1" class="price-scope-note">
        · {{ coverage.contexts }}个供方/税费口径，价格按原单展示
      </span>
      <span v-if="coverage.zero" class="price-missing-note">
        · {{ coverage.zero }}行源单价为0，待核对
      </span>
      <span v-if="coverage.missing > coverage.zero" class="price-missing-note">
        · {{ coverage.missing - coverage.zero }}行价格缺失或无效，未补零
      </span>
    </div>
    <template v-if="detailed">
      <p class="trend-basis">
        {{ frozen ? "选品时保存的量价依据" : "当前查看的量价依据" }}。{{
          product.supplier_context_id
            ? "数量与金额仅当前供方；"
            : "数量与金额包含本商品全部供方；"
        }}价格展示全部有价采购记录，按有价采购量加权；不同供方或税费不作为同条件降价结论。明细保留当前供方同条件价，原始行可核对成交价与税费。
      </p>
      <PurchaseEvidenceTable
        :rows="rows"
        :comparable-rows="comparableRows"
        :grain="grain"
        :currency="product.currency"
        :batches="product.batches"
      />
    </template>
  </div>
</template>
<style scoped>
.product-trends {
  min-width: 0;
  container-type: inline-size;
}
.trend-scroll-hint,
.trend-basis {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.6;
  margin: 4px 0;
}
.trend-controls {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
}
.price-scope-note {
  color: var(--ink-body);
}
.price-missing-note {
  color: var(--warning-ink);
}
.trend-controls :deep(.pseg-item) {
  padding: 3px 9px;
  min-height: 28px;
}
.chart-pair {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}
.detailed-trends .trend-controls {
  margin-bottom: 12px;
}
.detailed-trends :deep(.expanded-plot) {
  height: 180px;
}
.trend-basis {
  margin-top: 8px;
}
@container (max-width: 680px) {
  .detailed-trends .chart-pair {
    grid-template-columns: minmax(0, 1fr);
  }
}
@container (max-width: 420px) {
  .chart-pair {
    grid-template-columns: minmax(0, 1fr);
    gap: 8px;
  }
}
</style>
