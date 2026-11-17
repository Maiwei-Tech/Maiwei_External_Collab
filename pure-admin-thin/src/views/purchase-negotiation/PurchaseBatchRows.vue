<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { PurchaseBatch } from "@/api/purchase-negotiation";
import { businessNumber } from "@/utils/business-number.mjs";
const props = defineProps<{ rows: PurchaseBatch[]; currency: string }>();
const limit = ref(20);
watch(
  () => props.rows,
  () => {
    limit.value = 20;
  }
);
const visible = computed(() => props.rows.slice(0, limit.value));
const n = (value: number | null | undefined) =>
  value == null ? "—" : businessNumber(value);
</script>
<template>
  <div class="batch-rows">
    <article
      v-for="row in visible"
      :key="`${row.order_sn}:${row.item_id}`"
      class="batch-row"
    >
      <div class="batch-heading">
        <strong>{{ row.order_sn || "未提供单号" }}</strong
        ><span>采购行 {{ row.item_id }} · {{ row.status }}</span>
      </div>
      <div class="batch-meta">
        <span>下单 {{ row.order_time || "未下单" }}</span
        ><span>{{ row.supplier || "供方未填写" }}</span>
      </div>
      <dl>
        <div>
          <dt>采购量 / 采购单位</dt>
          <dd>{{ n(row.quantity) }}</dd>
        </div>
        <div>
          <dt>原成交单价 / {{ currency }}</dt>
          <dd>{{ n(row.price) }}</dd>
        </div>
        <div>
          <dt>金额 / {{ currency }}</dt>
          <dd>{{ n(row.amount) }}</dd>
        </div>
        <div>
          <dt>含税 / 税率</dt>
          <dd>
            {{
              row.is_tax === 1 ? "含税" : row.is_tax === 0 ? "不含税" : "未明确"
            }}
            ·
            {{
              row.tax_rate === "" || row.tax_rate == null
                ? "—"
                : n(Number(row.tax_rate)) + "%"
            }}
          </dd>
        </div>
      </dl>
    </article>
    <el-button
      v-if="limit < rows.length"
      class="studio-ghost negotiation-action"
      @click="limit += 20"
      >继续显示原始行（已显示{{ visible.length }}/{{ rows.length }}）</el-button
    >
  </div>
</template>
<style scoped>
.batch-row {
  padding: 12px 0;
  border-bottom: 1px solid var(--line);
  font-size: var(--text-reading);
}
.batch-heading,
.batch-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 16px;
  overflow-wrap: anywhere;
}
.batch-meta,
.batch-heading span,
dt {
  color: var(--ink-muted);
}
dl {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin: 8px 0 0;
}
dd {
  margin: 4px 0 0;
  font-variant-numeric: tabular-nums;
}
@media (max-width: 640px) {
  dl {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
