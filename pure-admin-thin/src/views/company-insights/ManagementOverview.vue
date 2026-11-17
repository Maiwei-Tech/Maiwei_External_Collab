<script setup lang="ts">
import { computed, ref } from "vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import InsightChart, { type ChartFactory } from "./InsightChart.vue";
import type { Overview } from "@/api/company-insights";
const props = defineProps<{ data: Overview }>();
const emit = defineEmits<{
  choose: [sid: string];
  focus: [kind: string];
  similarity: [];
}>();
const metric = ref("revenueCny");
const chosen = ref("");
const amount = (v: number | null | undefined) =>
  v == null
    ? "未收到记录"
    : `${(v / 10000).toLocaleString("zh-CN", { maximumFractionDigits: 1 })} 万元`;
const ranked = computed(() =>
  props.data.shops
    .filter(s => s[metric.value as "revenueCny" | "profitCny"] != null)
    .sort(
      (a, b) =>
        b[metric.value as "revenueCny" | "profitCny"]! -
        a[metric.value as "revenueCny" | "profitCny"]!
    )
    .slice(0, 8)
);
const profitGroups = computed(() => [
  {
    name: "毛利为正",
    key: "positive",
    count: props.data.shops.filter(s => s.profitCny != null && s.profitCny > 0)
      .length,
    token: "--success"
  },
  {
    name: "毛利为负",
    key: "loss",
    count: props.data.shops.filter(s => s.profitCny != null && s.profitCny < 0)
      .length,
    token: "--danger"
  },
  {
    name: "毛利为零",
    key: "breakeven",
    count: props.data.shops.filter(s => s.profitCny === 0).length,
    token: "--ink-muted"
  },
  {
    name: "未收到毛利",
    key: "noProfit",
    count: props.data.shops.filter(s => s.profitCny == null).length,
    token: "--surface-inset"
  }
]);
const sales = computed<ChartFactory>(() => {
  const rows = ranked.value,
    revenue = metric.value === "revenueCny";
  return token => ({
    grid: { left: 48, right: 16, top: 38, bottom: 46 },
    tooltip: {
      trigger: "axis",
      renderMode: "richText",
      formatter: (value: unknown) => {
        const item = (value as { dataIndex: number }[])[0],
          row = rows[item?.dataIndex];
        return row
          ? `${row.name}\n销售额：${amount(row.revenueCny)}\n毛利：${amount(row.profitCny)}\n点击展开店铺明细`
          : "";
      }
    },
    xAxis: {
      type: "category",
      data: rows.map(s => s.name),
      axisTick: { show: false },
      axisLine: { show: false },
      axisLabel: {
        color: token("--ink-muted"),
        interval: 0,
        fontSize: parseFloat(token("--text-reading"))
      }
    },
    yAxis: {
      type: "value",
      name: "万元",
      nameTextStyle: { color: token("--ink-muted") },
      axisLabel: { color: token("--ink-muted") },
      splitLine: { lineStyle: { color: token("--line"), type: "dashed" } }
    },
    series: [
      {
        type: "bar",
        name: revenue ? "销售额" : "毛利",
        barMaxWidth: 40,
        cursor: "pointer",
        itemStyle: {
          color: token("--ink-muted"),
          borderRadius: [
            parseFloat(token("--radius-control")),
            parseFloat(token("--radius-control")),
            0,
            0
          ]
        },
        emphasis: { itemStyle: { color: token("--brand-600") } },
        label: {
          show: true,
          position: "top",
          color: token("--ink-body"),
          fontSize: parseFloat(token("--text-reading"))
        },
        data: rows.map(s => ({
          value: Number(
            ((revenue ? s.revenueCny! : s.profitCny!) / 10000).toFixed(2)
          ),
          itemStyle:
            !revenue && s.profitCny! < 0
              ? { color: token("--danger") }
              : undefined
        }))
      }
    ]
  });
});
const profit = computed<ChartFactory>(() => {
  const groups = profitGroups.value,
    total = props.data.shops.length;
  return token => ({
    tooltip: {
      trigger: "item",
      renderMode: "richText",
      formatter: "{b}\n{c} 家（{d}%）"
    },
    title: {
      text: `${total} 家`,
      subtext: "当前可见店铺",
      left: "center",
      top: "37%",
      itemGap: 8,
      textStyle: {
        color: token("--ink-strong"),
        fontSize: parseFloat(token("--text-2xl")),
        fontWeight: 600
      },
      subtextStyle: {
        color: token("--ink-muted"),
        fontSize: parseFloat(token("--text-base"))
      }
    },
    series: [
      {
        type: "pie",
        radius: ["66%", "84%"],
        center: ["50%", "48%"],
        label: { show: false },
        emphasis: { scale: false },
        data: groups.map(g => ({
          name: g.name,
          value: g.count,
          itemStyle: { color: token(g.token) }
        }))
      }
    ]
  });
});
</script>

<template>
  <div class="management-grid">
    <SectionCard
      title="店铺经营对比"
      subtitle="有记录的店铺前8名，点击柱子展开明细。"
    >
      <template #extra
        ><SegmentedControl
          v-model="metric"
          :options="[
            { label: '销售额', value: 'revenueCny' },
            { label: '毛利', value: 'profitCny' }
          ]"
          aria-label="店铺对比指标"
      /></template>
      <div class="headline">
        <strong>{{
          amount(
            metric === "revenueCny"
              ? data.summary.revenueCny
              : data.summary.profitCny
          )
        }}</strong
        ><span
          >已收到的{{ metric === "revenueCny" ? "销售额" : "毛利" }}合计</span
        >
      </div>
      <InsightChart
        v-if="ranked.length"
        :factory="sales"
        label="店铺经营圆角柱状对比图，单位万元"
        @choose="i => ranked[i] && emit('choose', ranked[i].sid)"
      />
      <EmptyState
        v-else
        size="compact"
        title="当前没有可用记录"
        description="未收到记录的店铺没有按零计入排行。"
      />
      <div class="chart-bottom">
        <span
          >{{
            metric === "revenueCny"
              ? data.summary.salesReportingShops
              : data.summary.profitReportingShops
          }}
          / {{ data.shops.length }} 家有记录</span
        ><el-select
          v-model="chosen"
          filterable
          clearable
          placeholder="选择店铺看明细"
          aria-label="选择经营店铺看明细"
          @change="
            value => {
              if (value) emit('choose', value);
              chosen = '';
            }
          "
          ><el-option
            v-for="shop in data.shops"
            :key="shop.sid"
            :label="shop.name"
            :value="shop.sid"
        /></el-select>
      </div>
    </SectionCard>
    <SectionCard
      title="哪些店需要关注"
      subtitle="按已收到的毛利分组，点击扇区或图例查看。"
    >
      <InsightChart
        v-if="data.shops.length"
        :factory="profit"
        label="店铺毛利状态占比圆环图"
        @choose="i => profitGroups[i] && emit('focus', profitGroups[i].key)"
      />
      <div class="profit-legend">
        <button
          v-for="group in profitGroups"
          :key="group.key"
          @click="emit('focus', group.key)"
        >
          <i :style="{ background: `var(${group.token})` }" /><span>{{
            group.name
          }}</span
          ><strong>{{ group.count }} 家</strong>
        </button>
      </div>
      <div class="secondary-actions">
        <el-button class="studio-ghost" @click="emit('focus', 'nosales')"
          >缺销售记录</el-button
        ><el-button class="studio-ghost" @click="emit('focus', 'unbound')"
          >未绑定 SKU</el-button
        ><el-button class="studio-ghost" @click="emit('similarity')"
          >查看重复开品 →</el-button
        >
      </div>
    </SectionCard>
  </div>
</template>

<style scoped lang="scss">
@use "@/style/studio-mixins" as studio;
.management-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr);
  gap: 16px;
}
.headline {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 12px;
}
.headline strong {
  font-size: var(--text-xl);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.headline span,
.chart-bottom {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.chart-bottom {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}
.chart-bottom :deep(.el-select) {
  width: 210px;
}
.profit-legend {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 4px 16px;
}
.profit-legend button {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 0;
  border: 0;
  border-bottom: 1px solid var(--line);
  background: transparent;
  color: var(--ink-body);
  font-size: var(--text-reading);
  cursor: pointer;
  @include studio.row-hover;
}
.profit-legend button:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 2px;
}
.profit-legend i {
  width: 10px;
  height: 10px;
  border-radius: var(--radius-pill);
  flex-shrink: 0;
}
.profit-legend strong {
  margin-left: auto;
  font-variant-numeric: tabular-nums;
}
.secondary-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 16px;
}
.secondary-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}
@media (max-width: 960px) {
  .management-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
@media (max-width: 640px) {
  .chart-bottom :deep(.el-select) {
    width: 100%;
  }
}
</style>
