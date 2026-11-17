<script setup lang="ts">
import { businessNumber } from "../../utils/business-number.mjs";
import { computed } from "vue";
import ResultImages from "./ResultImages.vue";
const props = defineProps<{
  result: Record<string, any>;
  taskId: string;
  currency: string;
  imageParams?: object;
}>();
// Existing agreement records only contain unit prices. Do not rewrite history.
const kinds = computed<string[]>(
  () => props.result.benefit_types ?? ["unit_price"]
);
const names: Record<string, string> = {
  unit_price: "单价优惠",
  freight: "运费优惠",
  other: "其他优惠"
};
const price = (value: number | null | undefined) =>
  value == null ? "未填写" : businessNumber(value);
const quantity = computed(() => {
  const left = props.result.quantity_min;
  const right = props.result.quantity_max;
  if (left != null && right != null)
    return `${price(left)}–${price(right)}（含边界）`;
  if (left != null) return `至少${price(left)}`;
  if (right != null) return `至多${price(right)}`;
  return props.result.quantity_scope || "未填写";
});
</script>
<template>
  <div class="agreement-summary">
    <strong>{{ kinds.map(kind => names[kind] || kind).join("、") }}</strong>
    <p v-if="kinds.includes('unit_price')">
      议价前 {{ price(result.before_price) }} → 议价后
      {{ price(result.quoted_price) }} {{ currency }} / 采购单位
    </p>
    <p v-if="kinds.includes('freight')">运费优惠：{{ result.freight_terms }}</p>
    <p v-if="kinds.includes('other')">其他优惠：{{ result.other_terms }}</p>
    <p>数量范围：{{ quantity }}</p>
    <p v-if="result.quote_terms">适用说明：{{ result.quote_terms }}</p>
    <ResultImages
      :task-id="taskId"
      :images="result.screenshots || []"
      :params="imageParams"
    />
  </div>
</template>
<style scoped>
.agreement-summary {
  font-size: var(--text-reading);
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.agreement-summary p {
  margin: 6px 0;
  white-space: pre-wrap;
}
</style>
