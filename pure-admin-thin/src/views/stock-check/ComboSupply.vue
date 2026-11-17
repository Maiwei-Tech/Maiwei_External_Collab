<script setup lang="ts">
import type { StockItem } from "@/api/stock-check";

defineOptions({ name: "StockComboSupply" });
defineProps<{ stock: StockItem }>();
const quantity = (value: number | null) =>
  value === null ? "待核对" : `${value} 套`;
</script>

<template>
  <div v-if="stock.combo_supply" class="sc-combo-supply">
    <p :class="{ 'is-review': stock.combo_supply.status !== 'ready' }">
      {{
        stock.combo_supply.status === "ready"
          ? `未齐货 ${stock.combo_supply.incomplete_quantity} 套`
          : "组合归属待核对"
      }}
    </p>
    <details>
      <summary>采购 / 加工归属</summary>
      <p>
        成品现货 {{ quantity(stock.combo_supply.finished_quantity) }}；
        齐货待加工 {{ quantity(stock.combo_supply.ready_quantity) }}； 加工中
        {{ quantity(stock.combo_supply.processing_quantity) }}。
      </p>
      <p>{{ stock.combo_supply.note }}</p>
      <ul v-if="stock.combo_supply.plans.length">
        <li v-for="plan in stock.combo_supply.plans" :key="plan.ptp_sn">
          {{ plan.purchase_plan_sn }} / {{ plan.ptp_sn }} · {{ plan.warehouse }}
          <p>
            待完成 {{ plan.pending_quantity }} 套；齐货
            {{ plan.ready_quantity }} 套；未齐货
            {{ plan.incomplete_quantity }} 套
          </p>
          <p v-for="note in plan.notes" :key="note">{{ note }}</p>
        </li>
      </ul>
      <p v-if="stock.combo_supply.checked_at">
        核验时间 {{ stock.combo_supply.checked_at }}
      </p>
    </details>
  </div>
</template>

<style scoped lang="scss">
.sc-combo-supply {
  font-size: var(--text-reading);
  line-height: 1.6;
  color: var(--ink-muted);
  text-align: left;
  overflow-wrap: anywhere;

  p {
    margin: 4px 0;
  }

  summary {
    cursor: pointer;
  }

  li {
    margin-top: 8px;
  }

  .is-review {
    color: var(--warning-ink);
  }
}
</style>
