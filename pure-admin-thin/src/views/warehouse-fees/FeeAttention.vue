<script setup lang="ts">
import { computed, ref, watch } from "vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import {
  ownerOptions,
  ownerMatches,
  ownerScopeLabel,
  type OwnerScope
} from "./ownerScope";
import {
  sortAttention,
  type FeeSortKey,
  type FeeSortOrder
} from "./attentionSort";
type Row = Record<string, any>;
const props = defineProps<{
  owners?: string[];
  ownerScope?: OwnerScope;
  data?: {
    items: Row[];
    owners: Row[];
    counts: Record<string, number>;
    warning: string;
    note: string;
  };
}>();
const emit = defineEmits<{
  drill: [filters: Record<string, string | boolean>];
}>();
const owner = defineModel<string>("owner", { default: "" });
const category = ref("");
const page = ref(1);
const sortKey = ref<FeeSortKey>("amount");
const sortOrder = ref<FeeSortOrder>("descending");
function changeSort({ prop, order }: { prop: string; order: FeeSortOrder }) {
  sortKey.value = prop === "maxRatio" ? "maxRatio" : "amount";
  sortOrder.value = order || "descending";
}
const labels: Record<string, string> = {
  ratio: "高费用占比",
  storage: "延长在仓费",
  abnormal: "来货异常费",
  activity: "作业差异",
  reconcile: "汇总差异",
  evidence: "计费依据缺失",
  price: "采购价待核对"
};
const scoped = computed(() =>
  (props.data?.items || []).filter(r => ownerMatches(r, owner.value))
);
const counts = computed(() => {
  const result: Record<string, number> = { all: scoped.value.length };
  for (const row of scoped.value)
    for (const key of row.categories) result[key] = (result[key] || 0) + 1;
  return result;
});
const rows = computed(() =>
  sortAttention(
    scoped.value.filter(
      r => !category.value || r.categories.includes(category.value)
    ),
    sortKey.value,
    sortOrder.value
  )
);
const icons: Record<string, string> = {
  ratio: "ri/money-cny-circle-line",
  storage: "ri/time-line",
  abnormal: "ri/error-warning-line",
  activity: "ri/exchange-dollar-line",
  reconcile: "ri/file-list-2-line",
  evidence: "ri/inbox-line",
  price: "ri/price-tag-line"
};
const leaders = computed(() =>
  (props.data?.owners || [])
    .filter(r => people.value.includes(r.owner))
    .slice(0, 5)
);
const allOwnerLabel = computed(() => ownerScopeLabel(props.ownerScope));
const skuCount = computed(() => new Set(scoped.value.map(r => r.sku)).size);
function brief(row: Row) {
  if (row.categories.includes("ratio"))
    return Number(row.maxRatio) >= 100
      ? "先核对套/件单价、数量和固定单费"
      : "核对包装工序，评估简化包装或合并作业";
  if (row.categories.includes("storage"))
    return "核对库龄，落实促销、退供或清理计划";
  if (row.categories.includes("abnormal"))
    return "核对异常单据与责任，评估整改或追偿";
  if (row.categories.includes("activity"))
    return "核对单号、工序及固定单费，排查重复";
  if (row.categories.includes("reconcile"))
    return "协同核对SKU归属、原表金额和数量";
  if (row.categories.includes("evidence"))
    return "补齐原始费用、数量和计费单据";
  return "核对采购单、SKU、价格和币种";
}
const shown = computed(() =>
  rows.value.slice((page.value - 1) * 8, page.value * 8)
);
const people = computed(() =>
  ownerOptions(props.ownerScope, [
    ...(props.owners || []),
    ...(props.data?.owners || []).flatMap(r => [
      String(r.owner),
      ...String(r.owner).split(/[、,，;；]+/)
    ])
  ])
);
const money = (n: unknown) =>
  n == null
    ? "未提供完整费用"
    : Number(n).toLocaleString("zh-CN", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2
      });
watch([owner, category, sortKey, sortOrder], () => {
  page.value = 1;
});
watch(
  () => props.data,
  () => {
    page.value = 1;
    if (!people.value.includes(owner.value)) owner.value = "";
  }
);
</script>
<template>
  <SectionCard
    title="负责人待处理问题"
    subtitle="选负责人，看问题商品，直接追溯明细"
  >
    <el-alert
      v-if="data?.warning"
      :title="data.warning"
      type="warning"
      :closable="false"
    />
    <div class="attention-toolbar">
      <el-select
        v-model="owner"
        filterable
        :placeholder="allOwnerLabel"
        :clearable="ownerScope?.kind !== 'self'"
        aria-label="待处理负责人"
        ><el-option
          v-if="ownerScope?.kind !== 'self'"
          :label="allOwnerLabel"
          value="" /><el-option
          v-for="name in people"
          :key="name"
          :value="name"
          :label="name"
      /></el-select>
      <span class="attention-note"
        >{{ owner || allOwnerLabel }} · {{ skuCount }} 个商品 ·
        {{ scoped.length }} 项核查</span
      >
      <el-popover trigger="hover" width="360"
        ><template #reference><el-button link>口径说明</el-button></template>
        <p>{{ data?.note }}</p></el-popover
      >
    </div>
    <div class="attention-cards" aria-label="当前负责人提醒数量">
      <MetricCard
        label="全部问题"
        :value="counts.all"
        icon="ri/file-list-3-line"
        clickable
        :active="category === ''"
        @click="category = ''"
      />
      <MetricCard
        v-for="(label, key) in labels"
        :key="key"
        :label="label"
        :value="counts[key] || 0"
        :icon="icons[key]"
        clickable
        :active="category === key"
        @click="category = category === key ? '' : key"
      />
    </div>
    <div v-if="!owner" class="attention-people">
      <IconifyIconOffline icon="ri/team-line" /><span class="attention-note"
        >优先关注</span
      ><el-button
        v-for="person in leaders"
        :key="person.owner"
        link
        @click="owner = person.owner"
        >{{ person.owner }} <strong>{{ person.tasks }}</strong></el-button
      >
    </div>
    <div class="attention-ranking" aria-live="polite">
      <strong>费用排名</strong>
      <span class="attention-note"
        >{{ sortKey === "amount" ? "费用金额" : "费用占比"
        }}{{ sortOrder === "descending" ? "从高到低" : "从低到高" }} ·
        点击金额或占比表头切换</span
      >
      <span class="attention-note"
        >当前负责人及类别全部 {{ rows.length }} 项核查；缺失值排末尾</span
      >
    </div>
    <el-table
      :data="shown"
      :default-sort="{ prop: 'amount', order: 'descending' }"
      class="studio-table"
      empty-text="当前负责人在此类别暂无待核查商品"
      @sort-change="changeSort"
    >
      <el-table-column label="排名" width="70" align="right">
        <template #default="{ $index }">{{
          (page - 1) * 8 + $index + 1
        }}</template>
      </el-table-column>
      <el-table-column label="商品 / 负责人 / 组别" min-width="180"
        ><template #default="{ row }"
          ><strong>{{ row.sku }}</strong>
          <div class="attention-note">
            {{ row.owner || "待确认负责人" }} · {{ row.group || "待确认组别" }}
          </div></template
        ></el-table-column
      >
      <el-table-column
        label="涉及费用（元）"
        prop="amount"
        sortable="custom"
        :sort-orders="['descending', 'ascending']"
        width="175"
        align="right"
        ><template #default="{ row }"
          ><strong
            >{{ money(row.amount)
            }}{{ row.amount == null ? "" : " 元" }}</strong
          >
          <div class="attention-note">{{ row.feeName }}</div></template
        ></el-table-column
      >
      <el-table-column
        label="费用占比：入库费 ÷ 采购货值"
        prop="maxRatio"
        sortable="custom"
        :sort-orders="['descending', 'ascending']"
        min-width="275"
        align="right"
        ><template #default="{ row }"
          ><span :class="{ 'ratio-high': row.categories.includes('ratio') }">{{
            row.maxRatio == null ? "—" : `${row.maxRatio}%`
          }}</span>
          <template v-if="row.ratioBasis">
            <div>
              {{ money(row.ratioBasis.fee) }} ÷
              {{ money(row.ratioBasis.purchaseValue) }} 元
            </div>
            <div class="attention-note">
              货值：单价{{ row.ratioBasis.purchasePriceApprox ? "约" : "" }}
              {{ money(row.ratioBasis.purchasePrice) }} × 数量
              {{ row.ratioBasis.quantity }}
            </div>
            <el-tooltip
              :content="`采购单 ${row.ratioBasis.purchaseOrder || '未提供'}，来源行 ${row.ratioBasis.sourceRow}；采购原单价 ${row.ratioBasis.purchasePriceBasis || row.ratioBasis.purchasePrice} 元；占比按原始精度计算，金额显示两位。达到20%为核查参考线。`"
              ><span class="attention-note">最高占比对应作业</span></el-tooltip
            >
          </template></template
        ></el-table-column
      >
      <el-table-column label="问题 / 下一步" min-width="240"
        ><template #default="{ row }"
          ><div class="attention-tags">
            <el-tooltip
              v-for="reason in row.reasons"
              :key="reason.key"
              :content="reason.action"
              placement="top"
              ><span class="attention-tag"
                ><IconifyIconOffline :icon="icons[reason.key]" />{{
                  labels[reason.key]
                }}</span
              ></el-tooltip
            >
          </div>
          <div>{{ brief(row) }}</div></template
        ></el-table-column
      >
      <el-table-column label="依据" width="100" fixed="right"
        ><template #default="{ row }"
          ><el-button link @click="emit('drill', row.drill)"
            >查看明细</el-button
          ></template
        ></el-table-column
      >
    </el-table>
    <div class="attention-footer">
      <span class="attention-note"
        >{{ rows.length }} 项 ·
        悬停标签查看完整建议；提醒可重叠，金额不是损失。</span
      ><el-pagination
        v-if="rows.length > 8"
        v-model:current-page="page"
        :page-size="8"
        :total="rows.length"
        layout="prev, pager, next"
      />
    </div>
  </SectionCard>
</template>
<style scoped>
.attention-toolbar,
.attention-ranking,
.attention-people,
.attention-footer,
.attention-tags {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}
.attention-toolbar {
  margin-bottom: 16px;
}
.attention-ranking {
  margin-bottom: 12px;
}
.attention-toolbar .el-select {
  width: min(100%, 260px);
}
.attention-cards {
  display: grid;
  grid-template-columns: repeat(8, minmax(0, 1fr));
  gap: 8px;
  margin-bottom: 16px;
}
.attention-people {
  margin-bottom: 12px;
}
.attention-people .el-button {
  margin-left: 0;
}
.attention-note {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.7;
}
.attention-tags {
  gap: 8px;
  margin-bottom: 4px;
}
.attention-tag {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: var(--warning-ink);
  font-size: var(--text-reading);
}
.ratio-high {
  color: var(--warning-ink);
  font-weight: 600;
}
.attention-footer {
  margin-top: 12px;
  justify-content: space-between;
}
@media (max-width: 1500px) {
  .attention-cards {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}
@media (max-width: 650px) {
  .attention-cards {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
