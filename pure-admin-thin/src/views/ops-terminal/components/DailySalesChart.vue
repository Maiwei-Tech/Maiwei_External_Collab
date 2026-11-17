<script setup lang="ts">
/**
 * 单 offer 逐日销量折线 — 对齐运营日单量明细表的逐日格子。
 *
 * 折线:逐日销量;虚线:7 日均线(客户端算);灰底 markArea:FBA=0 的断货区间
 * (断货期销量 0 ≠ 没需求,是备货判断最易误读的地方,必须画出来)。
 * fba=null(当日无快照)不算断货,与 0 严格区分。
 *
 * 三件套:暗黑 MutationObserver + ResizeObserver + onBeforeUnmount dispose。
 * 视觉走 STYLE.md tokens(cssVar 取真值给 canvas)。
 */
import { onBeforeUnmount, onMounted, nextTick, ref, watch } from "vue";
import echarts from "@/plugins/echarts";
import type { ECharts } from "echarts/core";
import { fetchDailySales, type DailySalesPoint } from "@/api/ops-terminal";

const props = defineProps<{
  sid: string;
  asin: string;
  sellerSku: string;
  /** 容器高度(px),决策面板用 ~140,详情页用 ~240 */
  height?: number;
  /** 取数窗口天数,默认 30 */
  days?: number;
  /** 内部动作记录(竖线标注)。只在详情页大图传;小图放不下标签。 */
  events?: { date: string; label: string }[];
  /** 开启已记录的内部动作竖线。默认关(小图)。 */
  showEvents?: boolean;
}>();

const chartEl = ref<HTMLDivElement | null>(null);
const state = ref<"loading" | "ready" | "empty" | "error">("loading");
let chart: ECharts | null = null;
let resizeOb: ResizeObserver | null = null;
let themeOb: MutationObserver | null = null;
let series: DailySalesPoint[] = [];
let lastYear: { date: string; units: number }[] | null = null;
const hasLastYear = ref(false);
let requestSeq = 0;

function cssVar(name: string, fallback: string): string {
  if (typeof window === "undefined") return fallback;
  const v = getComputedStyle(document.documentElement)
    .getPropertyValue(name)
    .trim();
  return v || fallback;
}

function movingAvg(values: number[], window: number): (number | null)[] {
  return values.map((_, i) => {
    if (i < window - 1) return null;
    let sum = 0;
    for (let j = i - window + 1; j <= i; j++) sum += values[j];
    return Math.round((sum / window) * 100) / 100;
  });
}

/** 连续 fba===0 的日期段(null 不算断货,是快照缺失) */
function stockoutAreas(points: DailySalesPoint[]) {
  const areas: [{ xAxis: string }, { xAxis: string }][] = [];
  let start: string | null = null;
  for (const p of points) {
    if (p.fba === 0) {
      if (!start) start = p.date;
    } else if (start) {
      areas.push([{ xAxis: start }, { xAxis: prevOf(points, p.date) }]);
      start = null;
    }
  }
  if (start) {
    areas.push([{ xAxis: start }, { xAxis: points[points.length - 1].date }]);
  }
  return areas;
}

function prevOf(points: DailySalesPoint[], d: string): string {
  const i = points.findIndex(p => p.date === d);
  return i > 0 ? points[i - 1].date : d;
}

/**
 * 最高 / 最低日标签。
 *
 * 「最低」取**最低有单日**而不是绝对最小值:断货或零销日一多,绝对最小恒为 0,
 * 标出来毫无信息量(零销天已由灰底断货区与折线本身表达)。全期零销售时不标最低。
 */
function extremaMarks(units: number[], hiColor: string, loColor: string) {
  if (!units.length) return [];
  let hi = 0;
  units.forEach((v, i) => {
    if (v > units[hi]) hi = i;
  });
  // 最高点通常顶到 grid 上沿。若它落在右侧,标签挂上方会撞右上角的「含去年同期」
  // 脚注(实测重叠且被裁);此时改挂左侧,垂直方向就腾出来了。
  const hiPosition = hi > units.length * 0.72 ? "left" : "top";
  const marks: any[] = [
    {
      coord: [hi, units[hi]],
      value: `最高 ${units[hi]}`,
      itemStyle: { color: hiColor },
      label: { color: hiColor, position: hiPosition }
    }
  ];
  let lo = -1;
  units.forEach((v, i) => {
    if (v > 0 && (lo === -1 || v < units[lo])) lo = i;
  });
  if (lo !== -1 && units[lo] !== units[hi]) {
    marks.push({
      coord: [lo, units[lo]],
      value: `最低有单日 ${units[lo]}`,
      itemStyle: { color: loColor },
      // 最低点常贴着 0 轴,标签往上挂免得被 x 轴日期压住
      label: { color: loColor, position: "top" }
    });
  }
  return marks;
}

/** 已记录的内部动作竖线。库存回升不能证明采购或到货，不在这里做归因。 */
function eventMarkLines(inkMuted: string, surface: string, line: string) {
  if (!props.showEvents) return [];
  const dateIndex = new Map(series.map((p, i) => [p.date, i]));
  type Pending = {
    idx: number;
    text: string;
    color: string;
    dashed: boolean;
    labeled: boolean;
  };
  const pending: Pending[] = [];
  for (const e of props.events || []) {
    const idx = dateIndex.get(e.date);
    if (idx == null) continue;
    pending.push({
      idx,
      text: e.label.slice(0, 8),
      color: inkMuted,
      dashed: true,
      labeled: true
    });
  }
  pending.sort((a, b) => a.idx - b.idx);
  return pending.map(p => {
    let position = "end";
    if (p.labeled) {
      position = "end";
    }
    const label = {
      position,
      formatter: p.text,
      color: p.color,
      fontSize: 13.5,
      fontWeight: 600,
      padding: [2, 4],
      backgroundColor: surface,
      borderColor: line,
      borderWidth: 1
    };
    return {
      xAxis: series[p.idx].date,
      lineStyle: {
        color: p.color,
        type: p.dashed ? "dashed" : "solid",
        width: 1,
        opacity: p.dashed ? 1 : 0.65
      },
      label: { ...label, show: p.labeled },
      emphasis: { label: { ...label, show: true } }
    };
  });
}

function buildOption() {
  // 销量固定用 BI 销量色(销售额蓝 / 利润红 / 销量绿,全站同一口径)
  const unitsColor = cssVar("--bi-units", "#10b981");
  const warning = cssVar("--warning", "#e8a93b");
  const inkFaint = cssVar("--ink-faint", "#9aa3b2");
  const inkMuted = cssVar("--ink-muted", "#5b6573");
  const inkStrong = cssVar("--ink-strong", "#18181b");
  const line = cssVar("--line", "#e8eaf0");
  const surface = cssVar("--surface-panel", "#ffffff");
  const mono = "JetBrains Mono, Menlo, monospace";

  const units = series.map(p => p.units);
  return {
    backgroundColor: "transparent",
    animationDuration: 240,
    // top 留 30:最高点标注挂在点上方(距离 8 + 标签约 17px),grid 顶部太窄会被裁掉
    grid: { top: 30, right: 8, bottom: 20, left: 8, containLabel: true },
    tooltip: {
      trigger: "axis",
      backgroundColor: surface,
      borderColor: line,
      borderWidth: 1,
      padding: [8, 12],
      textStyle: { color: inkStrong, fontSize: 12 },
      formatter: (ps: any[]) => {
        if (!ps?.length) return "";
        const idx = ps[0].dataIndex as number;
        const p = series[idx];
        const fbaText =
          p.fba == null ? "无快照" : p.fba === 0 ? "0(断货)" : String(p.fba);
        const lines = [`<b>${p.date}</b>`, `销量 ${p.units} 件`];
        const ma = ps.find(s => s.seriesName === "7日均线");
        if (ma && ma.value != null) lines.push(`7日均 ${ma.value}`);
        if (lastYear?.[idx]) {
          lines.push(
            `去年同期 ${lastYear[idx].units} 件<span style="opacity:.6"> (${lastYear[idx].date})</span>`
          );
        }
        lines.push(`FBA 可售 ${fbaText}`);
        return lines.join("<br/>");
      }
    },
    xAxis: {
      type: "category",
      data: series.map(p => p.date),
      boundaryGap: false,
      axisLine: { lineStyle: { color: line } },
      axisTick: { show: false },
      axisLabel: {
        color: inkFaint,
        fontFamily: mono,
        fontSize: 10,
        formatter: (v: string) => v.slice(5)
      },
      splitLine: { show: false }
    },
    yAxis: {
      type: "value",
      minInterval: 1,
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: inkFaint, fontFamily: mono, fontSize: 10 },
      splitLine: { lineStyle: { color: line, type: "dashed" } }
    },
    series: [
      {
        name: "逐日销量",
        type: "line",
        data: units,
        symbol: "none",
        lineStyle: { color: unitsColor, width: 1.6 },
        itemStyle: { color: unitsColor },
        areaStyle: { color: unitsColor, opacity: 0.07 },
        markArea: {
          silent: true,
          itemStyle: { color: inkFaint, opacity: 0.14 },
          data: stockoutAreas(series)
        },
        markLine: {
          silent: false,
          symbol: "none",
          animation: false,
          data: eventMarkLines(inkMuted, surface, line)
        },
        markPoint: {
          // ★ symbolSize: 0 会把标签一起藏掉(ECharts 对整个 markPoint 生效),
          //   所以这里用可见的小圆点标出极值点,标签挂在点旁边。
          symbol: "circle",
          symbolSize: 7,
          silent: true,
          label: {
            show: true,
            fontFamily: mono,
            fontSize: 11,
            fontWeight: 600,
            backgroundColor: surface,
            borderColor: line,
            borderWidth: 1,
            borderRadius: 3,
            padding: [3, 6],
            distance: 8
          },
          data: extremaMarks(units, unitsColor, inkMuted)
        }
      },
      {
        name: "7日均线",
        type: "line",
        data: movingAvg(units, 7),
        symbol: "none",
        lineStyle: { color: inkMuted, width: 1.1, type: "dashed" },
        itemStyle: { color: inkMuted }
      },
      ...(lastYear
        ? [
            {
              name: "去年同期",
              type: "line",
              data: lastYear.map(p => p.units),
              symbol: "none",
              lineStyle: {
                color: warning,
                width: 1.2,
                type: "dashed",
                opacity: 0.75
              },
              itemStyle: { color: warning }
            }
          ]
        : [])
    ]
  };
}

function render() {
  if (!chart || state.value !== "ready") return;
  chart.setOption(buildOption(), { notMerge: true });
}

async function load() {
  const seq = ++requestSeq;
  if (!props.sid || !props.asin || !props.sellerSku) {
    state.value = "empty";
    hasLastYear.value = false;
    return;
  }
  state.value = "loading";
  try {
    const payload = await fetchDailySales(
      { asin: props.asin, sid: props.sid, sellerSku: props.sellerSku },
      props.days ?? 30
    );
    if (seq !== requestSeq) return;
    series = payload?.series || [];
    // null = 该 offer 去年不存在(不画);数组 = 当时在架,可比
    lastYear = payload?.lastYear?.length ? payload.lastYear : null;
    hasLastYear.value = Boolean(lastYear);
    state.value = series.length ? "ready" : "empty";
    await nextTick();
    render();
  } catch {
    if (seq !== requestSeq) return;
    lastYear = null;
    hasLastYear.value = false;
    state.value = "error";
  }
}

onMounted(async () => {
  await nextTick();
  if (chartEl.value) {
    chart = echarts.init(chartEl.value);
    if (typeof ResizeObserver !== "undefined") {
      resizeOb = new ResizeObserver(() => chart?.resize());
      resizeOb.observe(chartEl.value);
    }
    themeOb = new MutationObserver(() => render());
    themeOb.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["class"]
    });
  }
  load();
});

onBeforeUnmount(() => {
  resizeOb?.disconnect();
  themeOb?.disconnect();
  chart?.dispose();
  chart = null;
});

watch(
  () => `${props.sid}|${props.asin}|${props.sellerSku}|${props.days ?? 30}`,
  () => load()
);

// 动作日志是异步另取的,晚于图表首渲染到达时要重画事件竖线
watch(
  () => props.events?.length,
  () => render()
);
</script>

<template>
  <div class="daily-sales-chart" :style="{ height: (height ?? 200) + 'px' }">
    <span v-if="state === 'ready'" class="dsc-yoy mono">{{
      hasLastYear ? "含去年同期(按周对齐)" : "无去年同期数据"
    }}</span>
    <div ref="chartEl" class="dsc-canvas" />
    <div v-if="state === 'loading'" class="dsc-note mono">加载趋势…</div>
    <div v-else-if="state === 'empty'" class="dsc-note mono">
      近期无销量记录
    </div>
    <div v-else-if="state === 'error'" class="dsc-note mono">
      趋势未获取到,不代表没有销量
    </div>
  </div>
</template>

<style scoped lang="scss">
.daily-sales-chart {
  position: relative;
  width: 100%;
}

.dsc-canvas {
  width: 100%;
  height: 100%;
}

.dsc-yoy {
  position: absolute;
  top: 0;
  right: 2px;
  z-index: 1;
  font-size: 10px;
  color: var(--ink-faint);
  pointer-events: none;
}

.dsc-note {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 11px;
  color: var(--ink-faint);
  letter-spacing: 0.12em;
  pointer-events: none;
}

.mono {
  font-family: var(--font-mono);
}
</style>
