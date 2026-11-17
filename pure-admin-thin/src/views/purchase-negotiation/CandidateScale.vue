<script setup lang="ts">
import { businessNumber } from "../../utils/business-number.mjs";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import type { Candidate } from "@/api/purchase-collaboration";
import { computed } from "vue";
const props = defineProps<{ product: Candidate; supplierOnly?: boolean }>();
const validLatest = computed(
  () =>
    typeof props.product.latest_price === "number" &&
    Number.isFinite(props.product.latest_price) &&
    props.product.latest_price > 0
);
const n = (value: number | null | undefined) =>
  value == null ? "—" : businessNumber(value);
</script>
<template>
  <div class="candidate-scale">
    <div class="scale-quantity">
      <strong>{{ n(product.quantity) }}</strong
      ><span>采购单位</span>
    </div>
    <div class="scale-background">
      {{ product.order_count }} 单 · {{ n(product.amount) }}
      {{ product.currency }}
    </div>
    <div class="scale-price">
      <span>当前供方近价</span
      ><strong v-if="validLatest">{{ n(product.latest_price) }}</strong
      ><span v-if="validLatest">{{ product.currency }}</span>
      <StatusBadge v-else tone="warning">{{
        product.latest_price === 0
          ? "源单零价 · 待核对"
          : "单价缺失或无效 · 待核对"
      }}</StatusBadge>
    </div>
    <div v-if="supplierOnly" class="scale-background">
      历史 {{ n(product.price_min) }}–{{ n(product.price_max) }}
      {{ product.currency }}
    </div>
    <div class="scale-evidence">
      <div class="signal-badges">
        <StatusBadge v-if="product.continuous_order_up" tone="warning">{{
          product.order_trend?.increasing_orders
            ? `连续${product.order_trend.increasing_orders}单增长`
            : "单量持续增长"
        }}</StatusBadge>
        <StatusBadge
          v-else-if="(product.quantity_delta ?? 0) > 0"
          tone="warning"
          >最近一单增长</StatusBadge
        >
        <StatusBadge v-if="product.price_drop" tone="success"
          >历史曾降价</StatusBadge
        >
        <StatusBadge v-if="product.price_rise" tone="danger"
          >较首单涨价</StatusBadge
        >
      </div>
      <div class="scale-signal">{{ product.signal }}</div>
    </div>
  </div>
</template>
<style scoped>
.candidate-scale {
  font-size: var(--text-reading);
  line-height: 1.5;
  font-variant-numeric: tabular-nums;
  color: var(--ink-body);
}
.scale-quantity,
.scale-price {
  display: flex;
  justify-content: flex-end;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 5px;
}
.scale-quantity strong {
  color: var(--ink-strong);
  font-size: var(--text-lg);
}
.scale-price {
  margin-top: 7px;
}
.scale-price strong {
  color: var(--ink-strong);
  font-size: var(--text-md);
}
.scale-quantity span,
.scale-price span,
.scale-background {
  color: var(--ink-muted);
}
.scale-evidence {
  border-top: 1px solid var(--line-strong);
  padding-top: 7px;
  margin-top: 8px;
  text-align: left;
}
.signal-badges {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}
.scale-signal {
  margin-top: 5px;
  color: var(--ink-body);
  overflow-wrap: anywhere;
}
</style>
