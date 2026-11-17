<script setup lang="ts">
import type { StockItem, StockPart } from "@/api/stock-check";

defineOptions({ name: "StockLockDetails" });
defineProps<{ stock: StockItem | StockPart }>();
</script>

<template>
  <section
    v-if="(stock.locked ?? 0) > 0"
    class="sc-stock-locks"
    :aria-label="`${stock.sku} 锁定与发货单`"
  >
    <strong
      >锁定 {{ stock.locked }}
      {{ "combo" in stock && stock.combo ? "套" : "件" }}</strong
    >
    <p>
      {{
        stock.stock_lock?.note ??
        "旧结果未包含发货单明细，请重新查询；锁定量已从现货可用中排除。"
      }}
    </p>
    <ul v-if="stock.stock_lock?.details.length">
      <li
        v-for="(row, index) in stock.stock_lock.details"
        :key="`${row.shipment_sn}:${index}`"
      >
        <strong>{{ row.shipment_sn }}</strong>
        <span>{{ row.store }} · {{ row.status_name }}</span>
        <span>{{ row.warehouse }} / {{ row.source }}</span>
        <span
          >发货数量 {{ row.quantity ?? "待核对" }}
          {{ "combo" in stock && stock.combo ? "套" : "件" }}</span
        >
      </li>
    </ul>
    <p v-if="stock.stock_lock?.checked_at">
      核验时间 {{ stock.stock_lock.checked_at }}
    </p>
  </section>
</template>

<style scoped lang="scss">
.sc-stock-locks {
  padding: 12px 0;
  font-size: var(--text-reading);
  line-height: 1.6;
  color: var(--ink-body);
  overflow-wrap: anywhere;

  > strong {
    color: var(--ink-strong);
  }

  p {
    margin: 6px 0;
    color: var(--ink-muted);
  }

  ul {
    padding: 0;
    margin: 12px 0;
    list-style: none;
  }

  li {
    display: flex;
    flex-wrap: wrap;
    gap: 8px 16px;
    padding: 8px 0;
    border-bottom: 1px solid var(--line);
  }
}
</style>
