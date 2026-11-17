<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { PurchaseBatch } from "@/api/purchase-negotiation";
import type { TrendRow, TrendGrain } from "./collaboration-trends";
import PurchaseBatchRows from "./PurchaseBatchRows.vue";
import { businessNumber } from "@/utils/business-number.mjs";
const props = defineProps<{
  rows: TrendRow[];
  comparableRows: TrendRow[];
  grain: TrendGrain;
  currency: string;
  batches: PurchaseBatch[];
}>();
const page = ref(1),
  opened = ref<string[]>([]),
  excludedOpen = ref(false);
const top = ref<HTMLElement>();
watch(
  () => [props.rows, props.grain],
  () => {
    page.value = 1;
    opened.value = [];
    excludedOpen.value = false;
  }
);
const visible = computed(() =>
  props.rows.slice((page.value - 1) * 20, page.value * 20)
);
const key = (b: PurchaseBatch) => `${b.order_sn}:${b.item_id}`;
const excluded = computed(() => {
  const used = new Set(props.rows.flatMap(r => r.lines.map(key)));
  return [...new Map(props.batches.map(b => [key(b), b])).values()].filter(
    b => !used.has(key(b))
  );
});
const n = (value: number | null | undefined) =>
  value == null ? "—" : businessNumber(value);
const comparable = computed(
  () => new Map(props.comparableRows.map(row => [row.key, row.price]))
);
const showComparable = (row: TrendRow) =>
  row.price != null && n(row.price) !== n(comparable.value.get(row.key));
const comparableLabel = (row: TrendRow) =>
  comparable.value.get(row.key) == null
    ? "未纳入当前供方同条件范围"
    : `当前供方同条件价 ${n(comparable.value.get(row.key))} ${props.currency}`;
const range = (row: TrendRow) =>
  row.priceMin == null
    ? "—"
    : row.priceMin === row.priceMax
      ? n(row.priceMin)
      : `${n(row.priceMin)}–${n(row.priceMax)}`;
function toggle(row: TrendRow) {
  opened.value = opened.value.includes(row.key)
    ? opened.value.filter(k => k !== row.key)
    : [...opened.value, row.key];
}
function changePage() {
  top.value?.scrollIntoView({ block: "start" });
}
</script>
<template>
  <section ref="top" class="evidence-records" aria-label="量价明细记录">
    <h3>
      {{ grain === "order" ? "逐单量价明细" : "月度量价明细" }}
      <span
        >共{{ rows.length }}{{ grain === "order" ? "次采购" : "个月" }}</span
      >
    </h3>
    <table class="evidence-table">
      <thead>
        <tr>
          <th>
            {{ grain === "order" ? "采购单 / 下单日期" : "月份 / 统计范围" }}
          </th>
          <th class="numeric">采购量<br />采购单位</th>
          <th class="numeric">采购加权价<br />{{ currency }}</th>
          <th class="numeric">金额<br />{{ currency }}</th>
          <th>供应商</th>
          <th>原始采购行</th>
        </tr>
      </thead>
      <tbody>
        <template v-for="row in visible" :key="row.key">
          <tr>
            <td>
              <strong>{{ row.order || row.key }}</strong>
              <div class="muted">{{ row.period }}</div>
              <div v-if="grain === 'month'" class="muted">
                {{ row.orders }}单
              </div>
            </td>
            <td class="numeric">{{ n(row.quantity) }}</td>
            <td class="numeric">
              {{ n(row.price) }}
              <div v-if="showComparable(row)" class="muted">
                {{ comparableLabel(row) }}
              </div>
              <div
                v-if="row.priceQuantity < row.quantity"
                class="price-warning"
              >
                {{
                  row.price == null ? "未取得有效价格" : "仅有价数量参与均价"
                }}
              </div>
              <div v-if="n(row.priceMin) !== n(row.priceMax)" class="muted">
                范围 {{ range(row) }}
              </div>
            </td>
            <td class="numeric">{{ n(row.amount) }}</td>
            <td>
              {{ row.suppliers || (row.orders ? "未填写" : "本月无采购") }}
            </td>
            <td>
              <el-button
                v-if="row.lines.length"
                class="studio-ghost negotiation-action"
                :aria-expanded="opened.includes(row.key)"
                @click="toggle(row)"
                >{{ opened.includes(row.key) ? "收起" : "展开" }}（{{
                  row.lines.length
                }}行）</el-button
              ><span v-else>—</span>
            </td>
          </tr>
          <tr v-if="opened.includes(row.key)" class="raw-row">
            <td colspan="6">
              <PurchaseBatchRows :rows="row.lines" :currency="currency" />
            </td>
          </tr>
        </template>
      </tbody>
    </table>
    <div class="evidence-cards">
      <article v-for="row in visible" :key="row.key" class="evidence-card">
        <strong>{{ row.order || row.key }}</strong>
        <div class="muted">
          {{ row.period
          }}<template v-if="grain === 'month'"> · {{ row.orders }}单</template>
        </div>
        <dl>
          <div>
            <dt>采购量 / 采购单位</dt>
            <dd>{{ n(row.quantity) }}</dd>
          </div>
          <div>
            <dt>采购加权价 / {{ currency }}</dt>
            <dd>{{ n(row.price) }}</dd>
          </div>
          <div>
            <dt>金额 / {{ currency }}</dt>
            <dd>{{ n(row.amount) }}</dd>
          </div>
        </dl>
        <p v-if="showComparable(row)" class="muted">
          {{ comparableLabel(row) }}
        </p>
        <p v-if="row.priceQuantity < row.quantity" class="price-warning">
          {{ row.price == null ? "未取得有效价格" : "仅有价数量参与均价" }}
        </p>
        <p class="muted">
          {{ row.suppliers || (row.orders ? "供方未填写" : "本月无采购")
          }}<template v-if="n(row.priceMin) !== n(row.priceMax)">
            · 同条件价范围 {{ range(row) }} {{ currency }}</template
          >
        </p>
        <el-button
          v-if="row.lines.length"
          class="studio-ghost negotiation-action"
          :aria-expanded="opened.includes(row.key)"
          @click="toggle(row)"
          >{{ opened.includes(row.key) ? "收起" : "展开" }}原始采购行（{{
            row.lines.length
          }}）</el-button
        >
        <PurchaseBatchRows
          v-if="opened.includes(row.key)"
          :rows="row.lines"
          :currency="currency"
        />
      </article>
    </div>
    <p v-if="!rows.length" class="muted">
      当前范围没有可按实际下单日期汇总的采购行；下方保留未参与趋势的原始行，可核对日期、状态和数量。
    </p>
    <div v-if="rows.length > 20" class="evidence-pagination">
      <span>明细每页20条，图表包含完整期间</span
      ><el-pagination
        v-model:current-page="page"
        :page-size="20"
        :total="rows.length"
        layout="prev, pager, next"
        @current-change="changePage"
      />
    </div>
    <div v-if="excluded.length" class="excluded-lines">
      <el-button
        class="studio-ghost negotiation-action"
        :aria-expanded="excludedOpen"
        @click="excludedOpen = !excludedOpen"
        >{{ excludedOpen ? "收起" : "查看" }}未参与趋势的原始行（{{
          excluded.length
        }}）</el-button
      >
      <p v-if="excludedOpen" class="muted">
        下单日期、数量、状态或日期范围不符合上方汇总口径；原行保留，不补零或删掉。
      </p>
      <PurchaseBatchRows
        v-if="excludedOpen"
        :rows="excluded"
        :currency="currency"
      />
    </div>
  </section>
</template>
<style scoped>
.evidence-records {
  min-width: 0;
  scroll-margin-top: 12px;
}
h3 {
  font-size: var(--text-md);
  margin: 16px 0 12px;
}
h3 span,
.muted,
dt,
.evidence-pagination {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  font-weight: 400;
}
.evidence-table {
  width: 100%;
  table-layout: fixed;
  border-collapse: collapse;
  font-size: var(--text-reading);
}
th,
td {
  padding: 10px 12px;
  text-align: left;
  border: 1px solid var(--line);
  vertical-align: top;
  overflow-wrap: anywhere;
}
th {
  background: var(--surface-sunken);
  font-weight: 600;
}
th:first-child {
  width: 24%;
}
th:nth-child(2),
th:nth-child(4) {
  width: 12%;
}
th:nth-child(3) {
  width: 17%;
}
th:last-child {
  width: 15%;
}
.numeric {
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.muted {
  margin-top: 4px;
  line-height: 1.6;
}
.raw-row td {
  background: var(--surface-sunken);
}
.evidence-cards {
  display: none;
}
.evidence-card {
  padding: 14px 0;
  border-bottom: 1px solid var(--line-strong);
  overflow-wrap: anywhere;
}
dl {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  margin: 12px 0 0;
}
dd {
  margin: 4px 0 0;
  font-variant-numeric: tabular-nums;
}
.excluded-lines {
  margin-top: 16px;
}
.price-warning {
  color: var(--warning-ink);
  font-size: var(--text-reading);
}
.evidence-pagination {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  margin: 12px 0;
  padding-inline-end: 64px;
}
@media (max-width: 1000px) {
  .evidence-table {
    display: none;
  }
  .evidence-cards {
    display: block;
  }
}
@media (max-width: 480px) {
  dl {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .evidence-pagination {
    padding-inline-end: 0;
  }
}
</style>
