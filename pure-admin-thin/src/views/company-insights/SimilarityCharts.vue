<script setup lang="ts">
import { computed, ref } from "vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import InsightChart, { type ChartFactory } from "./InsightChart.vue";
import type { SimilarityReport } from "@/api/company-insights";
const props = defineProps<{
  report: SimilarityReport;
  mode: string;
  minimum: number;
}>();
const emit = defineEmits<{
  "update:mode": [value: string];
  choose: [id: string, name: string];
  evidence: [];
  ranking: [];
}>();
const metric = ref("count");
const chosen = ref("");
const dimension = computed(() =>
  props.mode === "shops"
    ? "店铺"
    : props.mode === "operators"
      ? "店铺运营"
      : "开品人"
);
const ranks = computed(() =>
  (props.mode === "shops"
    ? props.report.shops
    : props.mode === "operators"
      ? props.report.operators
      : props.report.developers
  )
    .filter(row => row.products >= props.minimum)
    .slice()
    .sort((a, b) =>
      metric.value === "rate"
        ? (b.candidateRate ?? -1) - (a.candidateRate ?? -1)
        : b.candidateProducts - a.candidateProducts
    )
);
const top = computed(() => ranks.value.slice(0, 8));
const ratio = computed(() =>
  props.report.summary.products
    ? props.report.summary.candidateProducts / props.report.summary.products
    : null
);
const count = (v: number) => v.toLocaleString("zh-CN");
const ring = computed<ChartFactory>(() => {
  const { products, candidateProducts } = props.report.summary;
  const percentage =
    ratio.value == null ? "—" : `${(ratio.value * 100).toFixed(1)}%`;
  return token => ({
    tooltip: {
      trigger: "item",
      renderMode: "richText",
      formatter: "{b}\n{c} 款（{d}%）"
    },
    title: {
      text: percentage,
      subtext: "已发现雷同线索",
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
        radius: ["67%", "84%"],
        center: ["50%", "48%"],
        startAngle: 90,
        minAngle: 0,
        label: { show: false },
        emphasis: { scale: false },
        data: [
          {
            name: "已发现雷同线索",
            value: candidateProducts,
            itemStyle: { color: token("--warning") }
          },
          {
            name: "暂未发现线索",
            value: Math.max(0, products - candidateProducts),
            itemStyle: { color: token("--surface-inset") }
          }
        ]
      }
    ]
  });
});
const columns = computed<ChartFactory>(() => {
  const rows = top.value,
    rate = metric.value === "rate";
  return token => ({
    tooltip: {
      trigger: "axis",
      renderMode: "richText",
      formatter: (items: unknown) => {
        const item = (items as { dataIndex: number }[])[0],
          row = rows[item?.dataIndex];
        return row
          ? `${row.name}\n雷同线索 ${count(row.candidateProducts)} / ${count(row.products)} 款\n线索率 ${row.candidateRate == null ? "—" : (row.candidateRate * 100).toFixed(1) + "%"}\n点击查看对应 SKU`
          : "";
      }
    },
    grid: { left: 46, right: 16, top: 38, bottom: 56 },
    xAxis: {
      type: "category",
      data: rows.map(r => r.name),
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: {
        interval: 0,
        color: token("--ink-muted"),
        width: 70,
        overflow: "truncate",
        fontSize: parseFloat(token("--text-reading"))
      }
    },
    yAxis: {
      type: "value",
      min: 0,
      max: rate ? 100 : undefined,
      name: rate ? "线索率 %" : "雷同线索（款）",
      nameTextStyle: { color: token("--ink-muted") },
      axisLabel: {
        color: token("--ink-muted"),
        formatter: rate ? "{value}%" : "{value}"
      },
      splitLine: { lineStyle: { color: token("--line"), type: "dashed" } }
    },
    series: [
      {
        name: "雷同线索",
        type: "bar",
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
          fontSize: parseFloat(token("--text-reading")),
          formatter: (item: { value: unknown }) =>
            item.value == null ? "—" : `${item.value}${rate ? "%" : ""}`
        },
        data: rows.map(row =>
          rate
            ? row.candidateRate == null
              ? null
              : Number((row.candidateRate * 100).toFixed(1))
            : row.candidateProducts
        )
      }
    ]
  });
});
function choose(index: number) {
  const row = top.value[index];
  if (row) emit("choose", "id" in row ? row.id : row.name, row.name);
}
function chooseNamed(value: string) {
  const row = ranks.value.find(r => ("id" in r ? r.id : r.name) === value);
  if (row) emit("choose", value, row.name);
  chosen.value = "";
}
</script>

<template>
  <div class="similarity-visuals">
    <SectionCard
      title="雷同有多少"
      :subtitle="`当前在售 ${count(report.summary.products)} 款，每款只计一次`"
    >
      <InsightChart
        v-if="report.summary.products"
        :factory="ring"
        label="不同SKU雷同线索占比圆环图，点击展开证据"
        @choose="emit('evidence')"
      />
      <EmptyState
        v-else
        size="compact"
        title="当前范围没有可分析商品"
        description="请切换店铺范围。"
      />
      <button class="ring-legend" @click="emit('evidence')">
        <i class="clue-dot" /><span>已发现雷同线索</span
        ><strong>{{ count(report.summary.candidateProducts) }} 款</strong
        ><span>查看 →</span>
      </button>
      <p class="coverage">
        图片识别 {{ count(report.summary.imageChecked) }} /
        {{ count(report.summary.withImage) }} 款；暂未发现线索的商品仍可能重复。
      </p>
    </SectionCard>
    <SectionCard
      :title="`${dimension}重复对比`"
      subtitle="比较前8名，点击柱子查看具体产品。"
    >
      <template #extra
        ><SegmentedControl
          :model-value="mode"
          :options="[
            { label: '店铺', value: 'shops' },
            { label: '运营', value: 'operators' },
            { label: '开品人', value: 'developers' }
          ]"
          aria-label="图形排行维度"
          @update:model-value="emit('update:mode', String($event))"
      /></template>
      <div class="chart-toolbar">
        <span
          >{{ minimum }} 款及以上，按{{
            metric === "rate" ? "线索率" : "线索款数"
          }}排序</span
        ><SegmentedControl
          v-model="metric"
          :options="[
            { label: '看款数', value: 'count' },
            { label: '看比例', value: 'rate' }
          ]"
          aria-label="柱状图指标"
        />
      </div>
      <InsightChart
        v-if="top.length"
        :factory="columns"
        :label="`${dimension}雷同${metric === 'rate' ? '比例' : '款数'}柱状图，点击柱子查看SKU`"
        @choose="choose"
      />
      <EmptyState
        v-else
        size="compact"
        title="当前范围没有符合样本量的对象"
        description="可展开排行明细，调整最少商品数。"
      />
      <div class="chart-actions">
        <el-select
          v-model="chosen"
          clearable
          filterable
          :placeholder="`选择${dimension}看SKU`"
          aria-label="选择图中对象查看SKU"
          @change="chooseNamed"
          ><el-option
            v-for="r in ranks"
            :key="'id' in r ? r.id : r.name"
            :value="'id' in r ? r.id : r.name"
            :label="r.name" /></el-select
        ><el-button class="studio-ghost" @click="emit('ranking')"
          >展开排行明细</el-button
        >
      </div>
    </SectionCard>
  </div>
</template>

<style scoped>
.similarity-visuals {
  display: grid;
  grid-template-columns: minmax(0, 0.8fr) minmax(0, 1.5fr);
  gap: 16px;
}
.chart-toolbar,
.chart-actions,
.ring-legend {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  font-size: var(--text-reading);
}
.chart-toolbar {
  justify-content: space-between;
  color: var(--ink-muted);
}
.chart-actions :deep(.el-select) {
  flex: 1;
  min-width: 160px;
}
.ring-legend {
  width: 100%;
  background: transparent;
  border: none;
  color: var(--ink-body);
  padding: 8px 0;
  cursor: pointer;
  text-align: left;
}
.ring-legend strong {
  margin-left: auto;
  font-variant-numeric: tabular-nums;
}
.ring-legend:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 2px;
}
.clue-dot {
  width: 10px;
  height: 10px;
  background: var(--warning);
  border-radius: var(--radius-pill);
}
.coverage {
  margin: 8px 0 0;
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.6;
}
@media (max-width: 960px) {
  .similarity-visuals {
    grid-template-columns: minmax(0, 1fr);
  }
}
@media (max-width: 640px) {
  .chart-actions > * {
    width: 100%;
  }
}
</style>
