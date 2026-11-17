<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import echarts from "@/plugins/echarts";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import { type TrendOperator, type WatchRow } from "@/api/puhuo-weekly-trend";
import { assessmentTargetText, cohortSummary } from "./target-display";

const props = defineProps<{ row: TrendOperator; watchRow?: WatchRow }>();
const watchRow = computed(() => props.watchRow ?? null);
const chartEl = ref<HTMLDivElement>();
let chart: echarts.ECharts | null = null;
let resizeObserver: ResizeObserver | null = null;
let themeObserver: MutationObserver | null = null;

// 状态与负责人看板同源(同一预警接口);拿不到时才回退本页自然周计算。
const governance = computed(
  () => watchRow.value?.governance ?? props.row.governance
);
const mtdText = computed(() => {
  const a = watchRow.value?.absolute;
  if (a?.mtd == null) return "—";
  return `¥${Math.round(a.mtd).toLocaleString()}`;
});
const mtdCaption = computed(() => {
  const a = watchRow.value?.absolute;
  if (!watchRow.value) return "加载中";
  const target =
    a?.current_target != null
      ? `考核下限 ¥${Math.round(a.current_target).toLocaleString()}${a.current_target_upper == null ? "" : ` · 上限（头部）¥${Math.round(a.current_target_upper).toLocaleString()}`}`
      : assessmentTargetText(a, props.row.assess_month);
  const personal =
    a?.personal_goal == null
      ? "个人规划未设置"
      : `个人规划 ¥${Math.round(a.personal_goal).toLocaleString()}`;
  return `${personal} · ${target}`;
});

function cssVar(name: string, fallback: string) {
  return (
    getComputedStyle(document.documentElement).getPropertyValue(name).trim() ||
    fallback
  );
}

function render() {
  if (!chartEl.value) return;
  const ink = cssVar("--ink-muted", "#5e6472");
  // 顺序固定「销量 → 销售额 → 利润」(图例、提示框都按这个排);指标固定色:单量(销量)绿 / 利润红。「有效下降」的周用实色 + ▼ 标出,其余周用浅色,
  // 不再另用红绿表示好坏(否则红色在同一张图里既是「利润」又是「下滑」)。
  const profit = cssVar("--bi-profit", "#ef4444");
  const units = cssVar("--bi-units", "#10b981");
  const bad = cssVar("--danger", "#e0433c");
  if (chart) chart.dispose();
  chart = echarts.init(chartEl.value);
  const weeks = props.row.weeks;
  chart.setOption({
    grid: { left: 56, right: 48, top: 28, bottom: 28 },
    tooltip: { trigger: "axis", textStyle: { fontSize: 13.5 } },
    legend: { top: 0, textStyle: { color: ink, fontSize: 13.5 } },
    xAxis: {
      type: "category",
      data: weeks.map(w => w.period),
      axisLabel: { color: ink, fontSize: 13 }
    },
    yAxis: [
      {
        type: "value",
        name: "利润¥",
        nameTextStyle: { fontSize: 13 },
        axisLabel: { color: ink, fontSize: 13 }
      },
      {
        type: "value",
        name: "单量",
        nameTextStyle: { fontSize: 13 },
        axisLabel: { color: ink, fontSize: 13 },
        splitLine: { show: false }
      }
    ],
    series: [
      {
        name: "单量",
        type: "line",
        yAxisIndex: 1,
        z: 3, // 排在利润柱前面(图例 / 提示框顺序),但仍画在柱子上层
        data: weeks.map(w => w.sales),
        itemStyle: { color: units },
        lineStyle: { color: units }
      },
      {
        name: "利润",
        type: "bar",
        color: profit,
        data: weeks.map(w => ({
          value: w.profit,
          itemStyle: {
            color: profit,
            opacity: w.profit_effective_decline ? 1 : 0.4
          },
          label: w.profit_effective_decline
            ? {
                show: true,
                position: "top",
                formatter: "▼",
                color: bad,
                fontSize: 13
              }
            : { show: false }
        }))
      }
    ]
  });
}

onMounted(async () => {
  render();
  resizeObserver = new ResizeObserver(() => chart?.resize());
  if (chartEl.value) resizeObserver.observe(chartEl.value);
  themeObserver = new MutationObserver(render);
  themeObserver.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["class"]
  });
});
watch(() => props.row, render);
onUnmounted(() => {
  chart?.dispose();
  resizeObserver?.disconnect();
  themeObserver?.disconnect();
});
</script>

<template>
  <section class="personal" aria-label="个人经营概览">
    <MetricGrid>
      <MetricCard
        label="当前状态"
        :value="governance.label"
        :tone="
          governance.tone === 'danger'
            ? 'danger'
            : governance.tone === 'warning'
              ? 'warning'
              : governance.tone === 'positive'
                ? 'success'
                : 'default'
        "
        :caption="governance.action"
      />
      <MetricCard
        class="is-profit"
        label="本月利润进度"
        :value="mtdText"
        :caption="mtdCaption"
      />
      <MetricCard
        label="考核月"
        :value="
          watchRow?.absolute?.site_assessments?.length
            ? watchRow.absolute.site_assessments
                .map(s => `${s.site} M${s.current.month ?? '—'}`)
                .join(' / ')
            : row.assess_month
              ? `M${row.assess_month}`
              : '—'
        "
        :caption="
          watchRow?.absolute?.site_assessments?.length
            ? `下月：${assessmentTargetText(watchRow.absolute, row.assess_month, 'next')}`
            : watchRow?.absolute?.next_target
              ? `下月 M${watchRow.absolute.next_assess_month} 目标 ¥${Math.round(watchRow.absolute.next_target).toLocaleString()}${watchRow.absolute.next_at_risk ? ' · 有撞墙风险' : ''}`
              : ''
        "
        :tone="watchRow?.absolute?.next_at_risk ? 'warning' : 'default'"
      />
      <MetricCard
        label="同批利润位次"
        :value="cohortSummary(watchRow).main"
        :caption="cohortSummary(watchRow).sub"
      />
    </MetricGrid>
    <div ref="chartEl" class="chart" />
    <p class="chart-note">
      绿线 = 每周单量；红柱 = 每周利润，实色带 ▼ =
      该周利润较上一周有效下降（≥2%，计入连降），浅色 = 上涨、持平或降幅不足
      2%。
    </p>
  </section>
</template>

<style scoped lang="scss">
.personal {
  margin: 16px 0;
}

/* BI 组规则:利润数字本身用利润红(深一档,浅底可读、暗色自动提亮) */
.is-profit :deep(.pm-num) {
  color: color-mix(in srgb, var(--bi-profit) 72%, var(--ink-strong));
}

.chart {
  height: 260px;
  margin: 16px 0 4px;
}
.chart-note {
  font-size: 13.5px;
  color: var(--ink-muted);
  margin: 0 0 8px;
}
.advice {
  font-size: var(--text-base);
  color: var(--ink-body);
  line-height: 1.8;
  background: var(--surface-sunken);
  border-radius: 8px;
  padding: 10px 14px;
  margin: 8px 0 0;
}
</style>
