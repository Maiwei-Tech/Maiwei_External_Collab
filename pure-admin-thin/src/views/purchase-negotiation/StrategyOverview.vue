<script setup lang="ts">
import { businessNumber } from "../../utils/business-number.mjs";
import { computed } from "vue";
import type { AdviceItem } from "@/api/purchase-negotiation";
const props = defineProps<{ item: AdviceItem }>();
const monthlyText = computed(() => {
  const c = props.item.current_monthly_trend?.comparison;
  if (!c) return "";
  const n = (v: number) => businessNumber(v);
  let text = `${c.previous_month} 为${n(c.previous_quantity)}，${c.latest_month} 为${n(c.latest_quantity)}采购单位；`;
  text +=
    c.growth_percent != null
      ? `环比${n(c.growth_percent)}%。`
      : c.signal === "new"
        ? `${c.pattern === "resumed" ? "恢复采购" : "本月新增"}，不计算增幅。`
        : "两月均无采购。";
  if (c.pattern === "rebound" && c.baseline_quantity != null)
    text += `仍低于${c.baseline_month}的${n(c.baseline_quantity)}，属于单月回升。`;
  return text;
});
</script>
<template>
  <div class="strategy-overview">
    <p>
      {{
        item.ai_plan?.negotiation?.position ||
        item.playbook?.summary ||
        item.playbook?.brief ||
        item.base.conclusion
      }}
    </p>
    <p v-if="item.playbook?.price_history" class="price-history">
      <strong>历史价格：</strong>{{ item.playbook.price_history.text }}
    </p>
    <p
      v-if="
        item.currency === 'CNY' && Number(item.metrics.latest_price?.value) > 15
      "
      class="price-focus"
    >
      单价＞15元 · 重点关注
    </p>
    <p v-if="monthlyText" class="price-history">
      <strong>当前供方月采购：</strong>{{ monthlyText }}
    </p>
  </div>
</template>
<style scoped>
.strategy-overview {
  margin: 0;
  color: var(--ink-body);
  font-size: var(--text-reading);
  line-height: 1.5;
  white-space: normal;
  overflow-wrap: anywhere;
}
p {
  margin: 0;
}
.price-history {
  margin-top: 4px;
  font-variant-numeric: tabular-nums;
}
.price-history strong {
  color: var(--ink-strong);
  font-weight: 600;
}
.price-focus {
  margin-top: 4px;
  color: var(--warning-ink);
  font-weight: 600;
}
</style>
