<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import echarts from "@/plugins/echarts";
import type { ECharts, EChartsCoreOption } from "echarts/core";
import {
  getOperatingSeries,
  getOperatingEvents,
  getOperatingEvent,
  getEventComparison,
  type OperatingSeries,
  type OperatingPoint,
  type AdScope,
  type LifecycleEvent,
  type EventComparison
} from "@/api/store-lifecycle";
import SectionCard from "@/components/portal/SectionCard.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import DeltaBadge from "@/components/portal/DeltaBadge.vue";
import StorePicker from "./StorePicker.vue";
import SourceRefresh from "./SourceRefresh.vue";
import CoveragePanel from "./CoveragePanel.vue";
import RecordAttachments from "./RecordAttachments.vue";
import {
  dateText,
  errorText,
  isSourceObservation,
  label,
  numberText,
  payloadFacts,
  quantityText,
  ratioText,
  sourceObservationLabel,
  sourceObservationTime,
  sourceObservationTitle,
  tone
} from "./shared";
const props = defineProps<{ shopId: string }>();
const emit = defineEmits<{ selectShop: [id: string] }>();
const route = useRoute();
const router = useRouter();
const selectedShop = computed({
  get: () => props.shopId,
  set: id => emit("selectShop", id)
});
const range = ref(Number(route.query.cycle_days) === 90 ? 90 : 30);
const adOptions: { label: string; value: AdScope }[] = [
  { label: "商品推广（SP）", value: "SP_PRODUCT" },
  { label: "品牌推广（SB）", value: "SB_CAMPAIGN" },
  { label: "展示型推广（SD）", value: "SD_CAMPAIGN" }
];
const routeAdScope = () =>
  adOptions.find(option => option.value === route.query.cycle_ads)?.value ||
  "SP_PRODUCT";
const adScope = ref<AdScope>(routeAdScope());
const adLabel = computed(
  () => adOptions.find(option => option.value === adScope.value)!.label
);
const adSource = computed(
  () =>
    (
      ({
        SP_PRODUCT: "sp_ads",
        SB_CAMPAIGN: "sb_ads",
        SD_CAMPAIGN: "sd_ads"
      }) as const
    )[adScope.value]
);
const customDates = ref<string[]>(
  route.query.cycle_from && route.query.cycle_to
    ? [String(route.query.cycle_from), String(route.query.cycle_to)]
    : []
);
const series = ref<OperatingSeries>();
const coverageScope = ref<{
  shopId: string;
  first: string;
  last: string;
  ads: boolean;
}>();
const events = ref<LifecycleEvent[]>([]);
const candidates = ref<LifecycleEvent[]>([]);
const candidatesHaveMore = ref(false);
const cursor = ref<string | null>(null);
const loading = ref(false);
const eventLoading = ref(false);
const error = ref("");
const eventError = ref("");
const selectedEvent = ref<LifecycleEvent>();
const selectedPoint = ref(String(route.query.cycle_point || ""));
const detailLoading = ref(false);
const dayRows = ref<OperatingPoint[]>([]);
const dayLoading = ref(false);
const dayError = ref("");
const windowDays = ref(Number(route.query.cycle_window) === 14 ? 14 : 7);
const comparison = ref<EventComparison>();
const compareLoading = ref(false);
const compareError = ref("");
const showAllMetrics = ref(false);
const chartEl = ref<HTMLDivElement>();
let chart: ECharts | undefined;
let resizeObserver: ResizeObserver;
let themeObserver: MutationObserver;
let requestSequence = 0;
let compareSequence = 0;
let daySequence = 0;
let eventSequence = 0;
const point = computed(() =>
  series.value?.points.find(x => x.date === selectedPoint.value)
);
const pointEvents = computed(() =>
  events.value.filter(
    event =>
      point.value &&
      event.date_aligned !== false &&
      event.occurred_date &&
      event.occurred_date >= point.value.date &&
      event.occurred_date <= point.value.through
  )
);
const selectedEventId = computed({
  get: () => selectedEvent.value?.id || "",
  set: id => {
    const event = events.value.find(item => item.id === id);
    if (event) selectEvent(event);
  }
});
const sourceNames = computed<Record<string, string>>(() => ({
  sales: "销量",
  ads: adLabel.value
}));
const visibleSources = computed(() => ({
  sales: series.value?.sources.sales,
  ads: series.value?.permissions.ads ? series.value.sources.ads : undefined
}));
const timezoneNames: Record<string, string> = {
  "Europe/London": "英国站时间",
  "Europe/Berlin": "德国站时间",
  "Europe/Paris": "法国站时间",
  "Europe/Madrid": "西班牙站时间",
  "Europe/Rome": "意大利站时间",
  "Australia/Sydney": "澳大利亚东部时间（悉尼）",
  "Asia/Tokyo": "日本站时间",
  "Asia/Singapore": "新加坡站时间",
  "Asia/Shanghai": "北京时间",
  "America/Los_Angeles": "美国西部时间",
  "America/New_York": "美国东部时间",
  "America/Toronto": "加拿大东部时间"
};
const timezoneText = (zone?: string | null) =>
  zone ? timezoneNames[zone] || `站点时间（${zone}）` : "站点时区未记录";
const adCurrencies = computed(
  () =>
    new Set(
      series.value?.points
        .filter(point => point.ads?.cost != null)
        .map(point => point.ads?.currency || "币种未提供") || []
    )
);
const currency = computed(() =>
  adCurrencies.value.size > 1
    ? "币种不一致"
    : [...adCurrencies.value][0] || "币种未提供"
);
const metricNames: Record<string, string> = {
  "sales.units": "销量 · 件",
  "sales.revenue": "销售额",
  "ads.cost": "广告花费",
  "ads.attributed_sales": "广告归因销售额",
  "ads.acos": "广告销售成本比（ACOS）",
  "ads.roas": "广告投入产出比（ROAS）",
  "ads.orders": "广告归因订单 · 单",
  "ads.units": "广告归因销量 · 件",
  "ads.impressions": "广告展示 · 次",
  "ads.clicks": "广告点击 · 次"
};
const ratioKeys = new Set(["ads.acos"]);
const moneyKeys = new Set([
  "sales.revenue",
  "ads.cost",
  "ads.attributed_sales"
]);
const mainMetrics = new Set(["sales.units", "ads.cost", "ads.acos"]);
const allMetrics = computed(() =>
  Object.entries(comparison.value?.metrics || {}).filter(
    ([key]) =>
      !key.startsWith("sp_ads.") &&
      (!key.startsWith("ads.") || comparison.value?.permissions.ads)
  )
);
const visibleMetrics = computed(() =>
  allMetrics.value.filter(
    ([key]) => showAllMetrics.value || mainMetrics.has(key)
  )
);
const hasExtraMetrics = computed(() =>
  allMetrics.value.some(([key]) => !mainMetrics.has(key))
);
function eventQuantityText(event: LifecycleEvent) {
  if (event.quantity != null)
    return `${numberText(event.quantity)} ${event.unit || ""}`.trim();
  if (["FIRST_SHIPMENT", "CORRECT_FIRST_SHIPMENT"].includes(event.type))
    return "数量见已核验批次";
  return event.type === "SHIPMENT_DISPATCHED" ? "发出数量未提供" : "";
}
function saveQuery() {
  return router.replace({
    query: {
      ...route.query,
      cycle_days: range.value,
      cycle_ads: adScope.value,
      cycle_window: windowDays.value,
      cycle_event: selectedEvent.value?.id,
      cycle_point: selectedPoint.value || undefined,
      cycle_from: customDates.value?.[0],
      cycle_to: customDates.value?.[1]
    }
  });
}
async function load() {
  const seq = ++requestSequence;
  const rememberedPoint = String(route.query.cycle_point || "");
  const rememberedEvent = String(route.query.cycle_event || "");
  if (coverageScope.value?.shopId !== props.shopId)
    coverageScope.value = undefined;
  ++compareSequence;
  ++daySequence;
  ++eventSequence;
  series.value = undefined;
  events.value = [];
  cursor.value = null;
  eventLoading.value = false;
  candidates.value = [];
  candidatesHaveMore.value = false;
  selectedEvent.value = undefined;
  comparison.value = undefined;
  dayRows.value = [];
  selectedPoint.value = "";
  error.value = "";
  eventError.value = "";
  compareError.value = "";
  dayError.value = "";
  detailLoading.value = false;
  chart?.clear();
  loading.value = false;
  compareLoading.value = false;
  dayLoading.value = false;
  if (!props.shopId) return;
  loading.value = true;
  try {
    const data = await getOperatingSeries(props.shopId, {
      range_days: range.value,
      granularity: range.value === 90 ? "week" : "day",
      ad_scope: adScope.value,
      ...(customDates.value?.length === 2
        ? { from: customDates.value[0], to: customDates.value[1] }
        : {})
    });
    if (seq !== requestSequence) return;
    series.value = data;
    coverageScope.value = {
      shopId: props.shopId,
      first: data.from,
      last: data.to,
      ads: data.permissions.ads
    };
    selectedPoint.value =
      data.points.find(
        item => item.date <= rememberedPoint && rememberedPoint <= item.through
      )?.date ||
      data.points.at(-1)?.date ||
      "";
    await nextTick();
    draw();
    try {
      const rows = await getOperatingEvents(props.shopId, {
        from: data.from,
        to: data.to,
        size: 50
      });
      if (seq !== requestSequence) return;
      events.value = rows.items;
      candidates.value = rows.candidates;
      candidatesHaveMore.value = rows.candidates_has_more === true;
      cursor.value = rows.next_cursor;
      const previous = rows.items.find(x => x.id === rememberedEvent);
      if (previous) await selectEvent(previous);
      else if (rememberedEvent) {
        const detail = await getOperatingEvent(props.shopId, rememberedEvent);
        if (seq !== requestSequence) return;
        if (
          detail.occurred_date &&
          detail.occurred_date >= data.from &&
          detail.occurred_date <= data.to
        ) {
          events.value.push(detail);
          await selectEvent(detail, true);
        }
      }
    } catch (e) {
      if (seq === requestSequence) eventError.value = errorText(e);
    }
  } catch (e) {
    if (seq === requestSequence) error.value = errorText(e);
  } finally {
    if (seq === requestSequence) loading.value = false;
  }
}
async function moreEvents() {
  if (loading.value || eventLoading.value || !cursor.value || !series.value)
    return;
  const seq = requestSequence;
  eventError.value = "";
  eventLoading.value = true;
  const shop = props.shopId;
  try {
    const result = await getOperatingEvents(shop, {
      from: series.value.from,
      to: series.value.to,
      cursor: cursor.value,
      size: 50
    });
    if (seq !== requestSequence || shop !== props.shopId) return;
    const existing = new Set(events.value.map(event => event.id));
    events.value.push(...result.items.filter(event => !existing.has(event.id)));
    cursor.value = result.next_cursor;
  } catch (e) {
    if (seq === requestSequence) eventError.value = errorText(e);
  } finally {
    if (seq === requestSequence) eventLoading.value = false;
  }
}
function clearEvent() {
  ++eventSequence;
  ++compareSequence;
  selectedEvent.value = undefined;
  comparison.value = undefined;
  compareError.value = "";
  detailLoading.value = false;
  compareLoading.value = false;
}
function selectPoint(date: string) {
  selectedPoint.value = date;
  clearEvent();
  dayRows.value = [];
  dayError.value = "";
  ++daySequence;
  dayLoading.value = false;
  saveQuery();
  draw();
}
function stepPoint(offset: number) {
  const points = series.value?.points;
  if (!points?.length) return;
  const current = points.findIndex(item => item.date === selectedPoint.value);
  const index = Math.min(points.length - 1, Math.max(0, current + offset));
  selectPoint(points[index].date);
}
async function selectEvent(event: LifecycleEvent, alreadyLoaded = false) {
  const seq = ++eventSequence;
  ++compareSequence;
  compareLoading.value = false;
  selectedEvent.value = event;
  comparison.value = undefined;
  compareError.value = "";
  eventError.value = "";
  dayRows.value = [];
  dayError.value = "";
  ++daySequence;
  dayLoading.value = false;
  const eventPoint = series.value?.points.find(
    item =>
      event.date_aligned !== false &&
      event.occurred_date &&
      item.date <= event.occurred_date &&
      event.occurred_date <= item.through
  );
  if (eventPoint) selectedPoint.value = eventPoint.date;
  detailLoading.value = !alreadyLoaded;
  saveQuery();
  draw();
  try {
    const detail = alreadyLoaded
      ? event
      : await getOperatingEvent(props.shopId, event.id);
    if (seq !== eventSequence) return;
    selectedEvent.value = detail;
    await compare();
  } catch (e) {
    if (seq === eventSequence) eventError.value = errorText(e);
  } finally {
    if (seq === eventSequence) detailLoading.value = false;
  }
}
async function compare() {
  const event = selectedEvent.value;
  if (!event) return;
  const seq = ++compareSequence;
  comparison.value = undefined;
  compareError.value = "";
  compareLoading.value = true;
  try {
    const result = await getEventComparison(
      props.shopId,
      event.id,
      windowDays.value,
      adScope.value
    );
    if (seq === compareSequence) comparison.value = result;
  } catch (e) {
    if (seq === compareSequence) compareError.value = errorText(e);
  } finally {
    if (seq === compareSequence) compareLoading.value = false;
  }
}
async function expandWeek() {
  if (!point.value || !series.value) return;
  const seq = ++daySequence;
  dayRows.value = [];
  dayError.value = "";
  if (series.value.granularity === "day") {
    dayRows.value = [point.value];
    return;
  }
  dayLoading.value = true;
  try {
    const data = await getOperatingSeries(props.shopId, {
      from: point.value.date,
      to: point.value.through,
      granularity: "day",
      ad_scope: adScope.value
    });
    if (seq === daySequence) dayRows.value = data.points;
  } catch (e) {
    if (seq === daySequence) dayError.value = errorText(e);
  } finally {
    if (seq === daySequence) dayLoading.value = false;
  }
}
async function changeDates() {
  clearEvent();
  await saveQuery();
  load();
}
const metricValue = (key: string, value: unknown) =>
  ratioKeys.has(key)
    ? value == null
      ? "—"
      : `${numberText(Number(value) * 100, 2)}%`
    : numberText(
        value,
        ["units", "orders", "impressions", "clicks"].includes(key.split(".")[1])
          ? 0
          : 2
      );
const chartLanes = computed(() => {
  const current = series.value;
  if (!current?.points.length) return [];
  const points = current.points;
  const lanes = [
    {
      key: "listings",
      title: "核验新建链接",
      unit: "个",
      digits: 0,
      data: points.map(x => x.listings.verified_new),
      type: "bar",
      color: "--bi-opening-records",
      reason: ""
    },
    {
      key: "shipments",
      title: "实际发出",
      unit: "件",
      digits: 0,
      data: points.map(x => x.shipments.verified_units),
      type: "bar",
      color: "--bi-mode-sea",
      reason: ""
    },
    {
      key: "sales",
      title: "销量",
      unit: "件",
      digits: 0,
      data: points.map(x => x.sales.units),
      type: "line",
      color: "--bi-units",
      reason: ""
    }
  ];
  if (current.permissions.ads) {
    const mixedCurrency = adCurrencies.value.size > 1;
    lanes.push({
      key: "ads",
      title: `${adLabel.value}花费`,
      unit: currency.value,
      digits: 2,
      data: points.map(point => {
        if (mixedCurrency || point.ads?.cost == null) return null;
        const cost = Number(point.ads.cost);
        return Number.isFinite(cost) ? cost : null;
      }),
      type: "line",
      color: "--bi-opening-target",
      reason: mixedCurrency
        ? "所选日期包含多种币种，请按日期查看原币金额"
        : ""
    });
  }
  return lanes;
});
const visibleChartLanes = computed(() =>
  chartLanes.value.filter(lane => lane.data.some(value => value != null))
);
const missingChartLanes = computed(() =>
  chartLanes.value.filter(lane => lane.data.every(value => value == null))
);
const unavailableChartMetrics = computed(() =>
  missingChartLanes.value.filter(lane => !lane.reason).map(lane => lane.title)
);
const dayMetrics = computed(() => {
  const plotted = new Set(visibleChartLanes.value.map(lane => lane.key));
  const ads = series.value?.permissions.ads ? point.value?.ads : null;
  return {
    listings: plotted.has("listings"),
    shipments: plotted.has("shipments") || point.value?.shipments.verified_batches != null,
    sales: plotted.has("sales"),
    adCost: plotted.has("ads") || ads?.cost != null,
    adImpressions: ads?.impressions != null,
    adClicks: ads?.clicks != null
  };
});
const chartLaneHeight = 120;
const chartHeight = computed(() =>
  visibleChartLanes.value.length
    ? 20 + chartLaneHeight * visibleChartLanes.value.length
    : 0
);
function draw() {
  const current = series.value;
  const lanes = visibleChartLanes.value;
  if (!chartEl.value || !current || !lanes.length) return;
  if (!chart) {
    chart = echarts.init(chartEl.value);
    chart.getZr().on("click", params => {
      if (!chart || !series.value?.points.length || !chartEl.value) return;
      const left = chartEl.value.clientWidth < 500 ? 52 : 64;
      const right = chartEl.value.clientWidth - 24;
      // All lanes share this date range, including gaps and date-axis labels.
      // Ignore the y-axis labels and outer margins rather than snapping them.
      if (params.offsetX < left || params.offsetX > right) return;
      const coordinate = chart.convertFromPixel({ gridIndex: 0 }, [
        params.offsetX,
        38
      ]) as number[];
      const index = Math.min(
        series.value.points.length - 1,
        Math.max(0, Math.round(coordinate[0]))
      );
      const row = series.value.points[index];
      if (row) selectPoint(row.date);
    });
  }
  const css = getComputedStyle(document.documentElement);
  const color = (key: string) => css.getPropertyValue(key).trim();
  const font = parseFloat(css.getPropertyValue("--text-base")) || 14;
  const points = current.points;
  const labels = points.map(x =>
    x.date === x.through ? x.date : `${x.date} – ${x.through}`
  );
  const selectedIndex = points.findIndex(p => p.date === selectedPoint.value);
  const left = chartEl.value.clientWidth < 500 ? 52 : 64;
  const tickInterval = Math.max(
    0,
    Math.ceil(points.length / (chartEl.value.clientWidth < 500 ? 3 : 6)) - 1
  );
  const option: EChartsCoreOption = {
    animation: false,
    textStyle: {
      fontFamily: css.getPropertyValue("--font-sans").trim(),
      fontSize: font,
      color: color("--ink-body")
    },
    title: lanes.map((lane, i) => ({
      text: `${lane.title} · ${lane.unit}`,
      top: 8 + i * chartLaneHeight,
      left: 16,
      textStyle: { fontSize: font, fontWeight: 500, color: color("--ink-body") }
    })),
    grid: lanes.map((_, i) => ({
      left,
      right: 24,
      top: 38 + i * chartLaneHeight,
      height: 60
    })),
    tooltip: {
      trigger: "axis",
      renderMode: "richText",
      confine: true,
      textStyle: { fontSize: font, color: color("--ink-strong") },
      backgroundColor: color("--surface-panel"),
      borderColor: color("--line"),
      formatter: (params: { dataIndex: number } | { dataIndex: number }[]) => {
        const index = (Array.isArray(params) ? params[0] : params)?.dataIndex;
        if (index == null || !labels[index]) return "";
        const values = lanes.flatMap(lane => {
          const value = lane.data[index];
          return value == null
            ? []
            : [`${lane.title}  ${numberText(value, lane.digits)} ${lane.unit}`];
        });
        return [
          labels[index],
          ...(values.length ? values : ["该时段暂无数据"])
        ].join("\n");
      }
    },
    axisPointer: { link: [{ xAxisIndex: "all" }], label: { show: false } },
    xAxis: lanes.map((_, i) => ({
      type: "category",
      gridIndex: i,
      data: labels,
      boundaryGap: true,
      axisTick: { show: false },
      axisLine: { lineStyle: { color: color("--line") } },
      axisLabel: {
        color: color("--ink-muted"),
        fontSize: font,
        interval: tickInterval,
        formatter: (value: string) => value.slice(5, 10),
        hideOverlap: true
      }
    })),
    yAxis: lanes.map((lane, i) => ({
      type: "value",
      gridIndex: i,
      min: lane.data.some(value => value != null && value < 0) ? undefined : 0,
      splitNumber: 2,
      minInterval: lane.digits === 0 ? 1 : undefined,
      axisLabel: {
        color: color("--ink-muted"),
        fontSize: font
      },
      splitLine: { lineStyle: { color: color("--line") } }
    })),
    series: lanes.map((lane, i) => ({
      name: lane.title,
      type: lane.type,
      xAxisIndex: i,
      yAxisIndex: i,
      data: lane.data,
      connectNulls: false,
      barMaxWidth: 16,
      showSymbol: lane.type === "line",
      showAllSymbol: true,
      symbolSize: (_value: unknown, { dataIndex }: { dataIndex: number }) =>
        lane.data[dataIndex - 1] == null && lane.data[dataIndex + 1] == null
          ? 6
          : 0,
      lineStyle: { width: 2 },
      itemStyle: { color: color(lane.color) || color("--ink-muted") },
      markLine: selectedIndex >= 0
        ? {
            silent: true,
            symbol: "none",
            label: { show: false },
            lineStyle: { color: color("--brand-600"), width: 1, type: "solid" },
            data: [{ xAxis: selectedIndex }]
          }
        : undefined
    }))
  };
  chart.setOption(option, { notMerge: true });
}
let restoringRoute = false;
watch(
  () => [
    props.shopId,
    route.query.cycle_days,
    route.query.cycle_from,
    route.query.cycle_to,
    route.query.cycle_window,
    route.query.cycle_ads
  ],
  (current, previous) => {
    const nextRange = Number(route.query.cycle_days) === 90 ? 90 : 30;
    const nextDates =
      route.query.cycle_from && route.query.cycle_to
        ? [String(route.query.cycle_from), String(route.query.cycle_to)]
        : [];
    const nextWindow = Number(route.query.cycle_window) === 14 ? 14 : 7;
    const nextAdScope = routeAdScope();
    const reload =
      !previous ||
      current[0] !== previous[0] ||
      nextRange !== range.value ||
      nextAdScope !== adScope.value ||
      nextDates.join() !== (customDates.value || []).join();
    const compareAgain = nextWindow !== windowDays.value;
    restoringRoute = true;
    range.value = nextRange;
    customDates.value = nextDates;
    windowDays.value = nextWindow;
    adScope.value = nextAdScope;
    restoringRoute = false;
    if (reload) load();
    else if (compareAgain) compare();
  },
  { immediate: true }
);
watch(
  adScope,
  async () => {
    if (restoringRoute) return;
    // Clear the old type immediately, before asynchronous route/API work.
    const query = { ...route.query, cycle_ads: adScope.value };
    const pending = load();
    await router.replace({ query });
    await pending;
  },
  { flush: "sync" }
);
watch(
  range,
  async () => {
    if (restoringRoute) return;
    customDates.value = [];
    clearEvent();
    await saveQuery();
    load();
  },
  { flush: "sync" }
);
watch(
  windowDays,
  () => {
    if (restoringRoute) return;
    saveQuery();
    compare();
  },
  { flush: "sync" }
);
onMounted(() => {
  resizeObserver = new ResizeObserver(() => {
    chart?.resize();
    draw();
  });
  if (chartEl.value) resizeObserver.observe(chartEl.value);
  themeObserver = new MutationObserver(draw);
  themeObserver.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["class", "style"]
  });
});
watch(chartEl, (el, old) => {
  if (old !== el) {
    chart?.dispose();
    chart = undefined;
    if (old) resizeObserver?.unobserve(old);
  }
  if (el) {
    resizeObserver?.observe(el);
    nextTick(draw);
  }
});
onUnmounted(() => {
  ++requestSequence;
  ++compareSequence;
  ++daySequence;
  ++eventSequence;
  resizeObserver?.disconnect();
  themeObserver?.disconnect();
  chart?.dispose();
});
</script>
<template>
  <div class="sl-stack">
    <SectionCard
      title="经营周期"
      subtitle="按日期查看店铺经营趋势和经营事件。"
    >
      <div class="sl-actions">
        <StorePicker v-model="selectedShop" /><SegmentedControl
          v-model="range"
          :options="[
            { label: '近30天 · 日', value: 30 },
            { label: '近90天 · 周', value: 90 }
          ]"
          aria-label="经营时间范围"
        /><el-date-picker
          v-model="customDates"
          type="daterange"
          value-format="YYYY-MM-DD"
          start-placeholder="开始日期"
          end-placeholder="结束日期"
          aria-label="经营日期范围"
          @change="changeDates"
        /><el-button
          class="studio-ghost"
          :loading="loading"
          :disabled="!shopId"
          @click="load"
          >重新读取结果</el-button
        >
      </div>
      <div v-if="coverageScope?.ads" class="sl-actions sl-cycle-range">
        <span class="sl-muted">广告类型</span>
        <SegmentedControl
          v-model="adScope"
          :options="adOptions"
          aria-label="经营周期广告类型"
        />
      </div>
      <p v-if="series" class="sl-muted sl-cycle-range">
        {{ series.from }} 至 {{ series.to }} ·
        <span :title="series.site_timezone || undefined">{{
          series.date_warning
            ? "按 UTC 日期查询，暂不能按站点日期对比"
            : timezoneText(series.site_timezone)
        }}</span>
        <template v-if="series.site_timezone && series.closed_through">
          · 已结束的站点日期截至 {{ series.closed_through }}
        </template>
        ·
        {{
          series.granularity === "week" ? "周一分周，边界按实际区间" : "逐日"
        }}
      </p>
      <p v-if="series" class="sl-muted">
        销量数据截至：{{
          series.sources.sales?.latest_data_date ||
          series.sources.sales?.source_as_of ||
          "未提供"
        }}
        <span v-if="series.permissions.ads">
          · 广告数据截至：{{
            series.sources.ads?.latest_data_date ||
            series.sources.ads?.source_as_of ||
            "未提供"
          }}
        </span>
      </p>
      <p
        v-if="
          series?.permissions.ads &&
          series.sources.ads &&
          (series.sources.ads.timezone_status !== 'VERIFIED' ||
            !series.sources.ads.attribution_window_days)
        "
        class="sl-muted"
      >
        广告按原始报表日期展示。统计日期或归因周期无法对齐时，页面省略精确对比。
      </p>
      <div v-if="series" class="sl-actions">
        <span class="sl-muted">同步所选期间历史：</span>
        <SourceRefresh
          :shop-id="shopId"
          source="sales"
          :first="series.from"
          :last="series.to"
          @completed="load"
        />
        <SourceRefresh
          v-if="series.permissions.ads"
          :shop-id="shopId"
          :source="adSource"
          :first="series.from"
          :last="series.to"
          @completed="load"
        />
        <SourceRefresh
          :shop-id="shopId"
          source="events"
          :first="series.from"
          :last="series.to"
          @completed="load"
        />
      </div>
    </SectionCard>
    <EmptyState v-if="!shopId" title="先选择一家店铺" />
    <NoticeBar
      v-if="error"
      tone="danger"
      title="经营数据暂不可用"
      :description="error"
    />
    <SectionCard
      v-if="shopId && (loading || series)"
      title="经营趋势"
      subtitle="选择日期，查看当天或当周的经营数据。"
    >
      <div
        v-loading="loading"
        :inert="loading"
        class="sl-cycle-workspace"
        :class="{ 'sl-cycle-workspace--compact': visibleChartLanes.length <= 1 }"
      >
        <div class="sl-cycle-main">
          <p v-if="loading && !series" role="status" class="sl-muted">
            正在读取经营数据…
          </p>
          <div
            v-if="visibleChartLanes.length"
            ref="chartEl"
            class="sl-cycle-chart"
            :style="{ height: `${chartHeight}px` }"
            role="group"
            tabindex="0"
            aria-keyshortcuts="ArrowLeft ArrowRight"
            :aria-label="`经营趋势图：${visibleChartLanes.map(lane => lane.title).join('、')}。点击或按左右方向键选择日期`"
            @keydown.left.prevent="stepPoint(-1)"
            @keydown.right.prevent="stepPoint(1)"
          />
          <span v-if="point" class="sr-only" aria-live="polite">
            已选择 {{ point.date
            }}{{
              point.through === point.date ? "" : ` 至 ${point.through}`
            }}，可查看该日期的数值与依据。
          </span>
          <EmptyState
            v-if="!loading && !visibleChartLanes.length"
            size="compact"
            title="暂无数据"
          />
          <p v-if="missingChartLanes.length" class="sl-muted sl-cycle-missing">
            <template v-if="unavailableChartMetrics.length">
              所选期间暂无{{ unavailableChartMetrics.join('、') }}数据。
            </template>
            <template v-for="lane in missingChartLanes" :key="lane.key">
              <template v-if="lane.reason">{{ lane.title }}：{{ lane.reason }}。</template>
            </template>
          </p>
        </div>
        <aside
          v-if="series?.points.length"
          class="sl-cycle-day"
          aria-label="所选日期的数值与依据"
        >
          <div class="sl-cycle-line">
            <strong>{{
              series.granularity === "week"
                ? "本周记录与依据"
                : "当日记录与依据"
            }}</strong>
            <el-select
              :model-value="selectedPoint"
              aria-label="选择日期或周"
              @change="selectPoint"
            >
              <el-option
                v-for="p in series.points"
                :key="p.date"
                :value="p.date"
                :label="
                  p.date === p.through ? p.date : `${p.date} 至 ${p.through}`
                "
              />
            </el-select>
          </div>
          <dl v-if="point && Object.values(dayMetrics).some(Boolean)" class="sl-cycle-metrics">
            <div v-if="dayMetrics.listings">
              <dt>核验新建链接</dt>
              <dd v-if="point.listings.verified_new != null">
                {{ numberText(point.listings.verified_new) }} <small>个</small>
              </dd>
              <dd v-else><small>暂无数据</small></dd>
            </div>
            <div v-if="dayMetrics.shipments">
              <dt>实际发出</dt>
              <dd>
                <template v-if="point.shipments.verified_units != null">
                  {{ numberText(point.shipments.verified_units) }}
                  <small>件</small>
                  <small v-if="point.shipments.verified_batches != null">
                    / {{ quantityText(point.shipments.verified_batches, "批") }}
                  </small>
                </template>
                <small v-else-if="point.shipments.verified_batches != null">
                  {{ quantityText(point.shipments.verified_batches, "批") }}
                  · 件数未提供
                </small>
                <small v-else>暂无数据</small>
              </dd>
            </div>
            <div v-if="dayMetrics.sales">
              <dt>销量</dt>
              <dd v-if="point.sales.units != null">
                {{ numberText(point.sales.units) }} <small>件</small>
              </dd>
              <dd v-else><small>暂无数据</small></dd>
            </div>
            <div v-if="dayMetrics.adCost">
              <dt>{{ adLabel }}花费</dt>
              <dd v-if="point.ads?.cost != null">
                {{ numberText(point.ads?.cost, 2) }}
                <small>{{ point.ads?.currency || "币种未提供" }}</small>
              </dd>
              <dd v-else><small>暂无数据</small></dd>
            </div>
            <div v-if="dayMetrics.adImpressions">
              <dt>广告展示</dt>
              <dd>
                {{ numberText(point.ads?.impressions) }} <small>次</small>
              </dd>
            </div>
            <div v-if="dayMetrics.adClicks">
              <dt>广告点击</dt>
              <dd>{{ numberText(point.ads?.clicks) }} <small>次</small></dd>
            </div>
          </dl>
          <p v-if="!series.permissions.ads" class="sl-muted">
            广告数据：{{
              label(series.unavailable_domains?.ads || "FORBIDDEN")
            }}
          </p>
          <details v-if="point" class="sl-cycle-disclosure">
            <summary>数据覆盖与其他数值</summary>
            <dl class="sl-facts sl-cycle-range">
              <dt>历史链接候选</dt>
              <dd>{{ quantityText(point.listings.historical_candidates, "个") }}</dd>
              <dt>首次观察链接</dt>
              <dd>{{ quantityText(point.listings.first_observed, "个") }}</dd>
              <dt>链接记录</dt>
              <dd>{{ point.listings.coverage_status === "UNKNOWN" ? "暂无来源记录" : label(point.listings.coverage_status) }}</dd>
              <dt>实际发出</dt>
              <dd>{{ point.shipments.coverage_status === "UNKNOWN" ? "暂无来源记录" : label(point.shipments.coverage_status) }}</dd>
              <dt>销量覆盖</dt>
              <dd>
                {{ label(point.sales.coverage_status) }}
                <template v-if="point.sales.valid_days != null">
                  · 有效 {{ point.sales.valid_days }}/{{ point.expected_days }} 天
                </template>
              </dd>
              <template v-if="series.permissions.ads">
                <dt>广告归因销售额</dt>
                <dd>
                  {{
                    quantityText(
                      point.ads?.attributed_sales,
                      point.ads?.currency || "币种未提供",
                      2
                    )
                  }}
                </dd>
                <dt>广告归因订单 / 销量</dt>
                <dd v-if="point.ads?.orders != null || point.ads?.units != null">
                  {{ quantityText(point.ads?.orders, "单") }} /
                  {{ quantityText(point.ads?.units, "件") }}
                </dd>
                <dd v-else>暂无数据</dd>
                <dt>广告销售成本比（ACOS）</dt>
                <dd>{{ ratioText(point.ads?.acos) }}</dd>
                <dt>广告投入产出比（ROAS）</dt>
                <dd>{{ numberText(point.ads?.roas, 2) }}</dd>
                <dt>广告覆盖</dt>
                <dd>
                  {{ label(point.ads?.coverage_status) }}
                  <template v-if="point.ads?.valid_days != null">
                    · 有效 {{ point.ads.valid_days }}/{{ point.expected_days }} 天
                  </template>
                </dd>
              </template>
            </dl>
            <p class="sl-muted">
              核验新建、历史候选和首次观察分别统计，不能相加当作新建。
            </p>
          </details>
          <div v-if="pointEvents.length || cursor" class="sl-cycle-day-events">
            <strong
              >{{ series.granularity === "week" ? "所选周" : "当日" }}已加载事件
              · {{ pointEvents.length }} 条</strong
            >
            <button
              v-for="event in pointEvents"
              :key="event.id"
              type="button"
              class="sl-cycle-event sl-cycle-day-event"
              :class="{ 'is-selected': selectedEvent?.id === event.id }"
              :aria-pressed="selectedEvent?.id === event.id"
              @click="selectEvent(event)"
            >
              <span>{{ event.occurred_date }} · {{ label(event.type) }}</span>
              <span>{{
                [eventQuantityText(event), label(event.evidence_status)]
                  .filter(Boolean)
                  .join(" · ")
              }}</span>
            </button>
            <p v-if="!pointEvents.length" class="sl-muted">
              {{
                cursor
                  ? "当前已加载记录中没有该日期的事件，可加载更多。"
                  : "暂无数据"
              }}
            </p>
          </div>
        </aside>
      </div>
      <section v-if="series && !loading" class="sl-cycle-events" aria-label="经营事件">
        <div class="sl-cycle-line sl-cycle-event-picker">
          <strong>经营事件</strong>
          <el-select
            v-if="events.length"
            v-model="selectedEventId"
            filterable
            placeholder="选择经营事件，查看前后变化"
            aria-label="选择对比事件"
          >
            <el-option
              v-for="event in events"
              :key="event.id"
              :value="event.id"
              :label="[event.occurred_date || '日期未提供', label(event.type), eventQuantityText(event)].filter(Boolean).join(' · ')"
            />
          </el-select>
          <el-button
            v-if="cursor"
            class="studio-ghost"
            :loading="eventLoading"
            @click="moreEvents"
            >加载更多事件</el-button
          >
          <span v-if="!events.length && !eventError" class="sl-muted">
            暂无数据
          </span>
        </div>
        <div v-if="eventError" class="sl-actions">
          <span role="alert" class="sl-error">{{ eventError }}</span>
          <el-button class="studio-ghost" @click="load"
            >重新读取事件</el-button
          >
        </div>
        <div
          v-if="selectedEvent"
          v-loading="detailLoading"
          :inert="detailLoading"
          class="sl-cycle-evidence"
        >
          <div class="sl-cycle-line">
            <strong>{{ label(selectedEvent.type) }}</strong>
            <StatusBadge :tone="tone(selectedEvent.evidence_status)">{{
              label(selectedEvent.evidence_status)
            }}</StatusBadge>
          </div>
          <p class="sl-muted">
            {{ selectedEvent.occurred_date || "日期未提供" }} ·
            {{ selectedEvent.source === "manual" ? "人工登记" : sourceObservationLabel(selectedEvent) }}
          </p>
          <details>
            <summary>查看原始记录与凭证</summary>
            <dl class="sl-facts sl-cycle-range">
              <dt>事实来源</dt>
              <dd>
                {{ selectedEvent.source === "manual" ? "人工登记" : sourceObservationLabel(selectedEvent) }} /
                {{ selectedEvent.source_event_id || "无来源编号" }}
              </dd>
              <template v-if="eventQuantityText(selectedEvent)">
                <dt>数量</dt>
                <dd>{{ eventQuantityText(selectedEvent) }}</dd>
              </template>
              <dt>记录时间</dt>
              <dd>{{ dateText(selectedEvent.recorded_at) }}</dd>
              <template
                v-for="fact in payloadFacts(selectedEvent.payload)"
                :key="fact.name"
                ><dt>{{ fact.name }}</dt>
                <dd>{{ fact.value }}</dd></template
              >
            </dl>
            <RecordAttachments
              v-if="selectedEvent.evidence?.length"
              :model-value="selectedEvent.evidence"
              object-type="event"
              :object-id="selectedEvent.id"
              :version="1"
              read-only
            />
          </details>
        </div>
      </section>
      <details
        v-if="series?.granularity === 'week' && point"
        :key="point.date"
        class="sl-cycle-disclosure sl-cycle-week"
      >
        <summary @click="!dayRows.length && !dayLoading && expandWeek()">
          查看所选周的逐日明细 · {{ point.date }} 至 {{ point.through }}
        </summary>
        <p v-if="dayLoading" class="sl-muted">正在读取逐日数据…</p>
        <p v-if="dayError" class="sl-error">
          {{ dayError }} <el-button text @click="expandWeek">重试</el-button>
        </p>
        <div class="sl-table-region">
          <table class="sl-data-table">
            <thead>
              <tr>
                <th>日期</th>
                <th>核验新建 / 历史候选 / 首次观察（个）</th>
                <th>实际发出</th>
                <th>销量</th>
                <th v-if="series.permissions.ads">
                  {{ adLabel }}花费 / 归因销售额
                </th>
                <th v-if="series.permissions.ads">广告展示 / 点击（次）</th>
                <th>覆盖</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="p in dayRows" :key="p.date">
                <td>
                  {{ p.date }}
                  <div v-if="p.through !== p.date" class="sl-muted">
                    至 {{ p.through }}
                  </div>
                </td>
                <td>
                  <template
                    v-if="
                      p.listings.verified_new != null ||
                      p.listings.historical_candidates != null ||
                      p.listings.first_observed != null
                    "
                  >
                    {{ quantityText(p.listings.verified_new) }} /
                    {{ quantityText(p.listings.historical_candidates) }} /
                    {{ quantityText(p.listings.first_observed) }}
                  </template>
                  <template v-else>暂无数据</template>
                </td>
                <td>
                  <template
                    v-if="
                      p.shipments.verified_batches != null ||
                      p.shipments.verified_units != null
                    "
                  >
                    {{ quantityText(p.shipments.verified_batches, "批") }} /
                    {{ quantityText(p.shipments.verified_units, "件") }}
                  </template>
                  <template v-else>暂无数据</template>
                </td>
                <td>{{ quantityText(p.sales.units, "件") }}</td>
                <td v-if="series.permissions.ads">
                  {{ p.ads?.currency || "币种未提供" }}
                  {{ numberText(p.ads?.cost, 2) }} /
                  {{ numberText(p.ads?.attributed_sales, 2) }}
                </td>
                <td v-if="series.permissions.ads">
                  <template v-if="p.ads?.impressions != null || p.ads?.clicks != null">
                    {{ quantityText(p.ads?.impressions) }} /
                    {{ quantityText(p.ads?.clicks) }}
                  </template>
                  <template v-else>暂无数据</template>
                </td>
                <td>
                  销量：{{ label(p.sales.coverage_status) }}
                  <div v-if="p.sales.valid_days != null" class="sl-muted">
                    有效 {{ p.sales.valid_days }}/{{ p.expected_days }}
                    天
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </details>
      <section
        v-if="selectedEvent"
        class="sl-cycle-comparison"
        aria-label="事件前后变化"
      >
        <div class="sl-cycle-line">
          <strong>事件前后变化</strong>
          <SegmentedControl
            v-model="windowDays"
            :options="[
              { label: '前后各 7 天', value: 7 },
              { label: '前后各 14 天', value: 14 }
            ]"
            aria-label="对比窗口"
          />
        </div>
        <p class="sl-muted">
          对比事件：{{ selectedEvent.occurred_date || "日期未提供" }} ·
          {{ label(selectedEvent.type) }}
        </p>
        <NoticeBar
          v-if="compareError"
          title="该事件暂不能完整比较"
          :description="compareError"
        />
        <template v-if="selectedEvent">
          <div
            v-loading="compareLoading"
            :inert="compareLoading"
            class="sl-table-region"
          >
            <table v-if="comparison" class="sl-data-table">
              <caption>
                排除事件当天
                {{
                  comparison.event_date
                }}；销量为区间合计。
                <template v-if="comparison.permissions.ads"
                  >广告花费为区间合计，使用来源原币。当前广告类型：{{ adLabel }}。</template
                >
              </caption>
              <thead>
                <tr>
                  <th>指标</th>
                  <th>事件前 {{ comparison.window_days }} 天</th>
                  <th>事件后 {{ comparison.window_days }} 天</th>
                  <th>较事件前变化</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="[key, metric] in visibleMetrics" :key="key">
                  <td>{{ metricNames[key] || key }}</td>
                  <td>
                    {{ metricValue(key, metric.before.sum) }}
                    <span v-if="moneyKeys.has(key)" class="sl-muted">{{
                      metric.before.currency || "币种未提供"
                    }}</span>
                    <div class="sl-muted">
                      {{ metric.before.from }}—{{ metric.before.to }}
                    </div>
                    <div class="sl-muted">
                      有效 {{ metric.before.valid_days }}/{{
                        metric.before.expected_days
                      }}
                      天
                    </div>
                  </td>
                  <td>
                    {{ metricValue(key, metric.after.sum) }}
                    <span v-if="moneyKeys.has(key)" class="sl-muted">{{
                      metric.after.currency || "币种未提供"
                    }}</span>
                    <div class="sl-muted">
                      {{ metric.after.from }}—{{ metric.after.to }}
                    </div>
                    <div class="sl-muted">
                      有效 {{ metric.after.valid_days }}/{{
                        metric.after.expected_days
                      }}
                      天
                    </div>
                  </td>
                  <td>
                    {{ label(metric.comparison_status)
                    }}<template
                      v-if="
                        ['COMPLETE', 'PROVISIONAL'].includes(
                          metric.comparison_status
                        )
                      "
                      ><div v-if="ratioKeys.has(key)">
                        <span
                          v-if="
                            metric.delta_pp != null &&
                            Number(metric.delta_pp) !== 0 &&
                            Math.abs(Number(metric.delta_pp)) < 0.01
                          "
                          :title="`实际差值 ${metric.delta_pp} 个百分点`"
                          >{{
                            Number(metric.delta_pp) > 0 ? "上升" : "下降"
                          }}不足 0.01 个百分点</span
                        >
                        <DeltaBadge
                          v-else-if="
                            key === 'ads.acos' && metric.delta_pp != null
                          "
                          :value="Number(metric.delta_pp)"
                          unit="个百分点"
                          better="down"
                          :digits="2"
                        />
                        <template v-else>
                          差值 {{ quantityText(metric.delta_pp, "个百分点", 2) }}
                        </template>
                      </div>
                      <div v-else>
                        差值
                        {{
                          numberText(
                            metric.delta,
                            key === "sales.units" ? 0 : 2
                          )
                        }}
                        ·
                        <DeltaBadge
                          v-if="
                            ['sales.units', 'ads.roas'].includes(key) &&
                            metric.change_rate != null
                          "
                          :value="Number(metric.change_rate) * 100"
                        />
                        <template v-else>{{
                          ratioText(metric.change_rate)
                        }}</template>
                      </div></template
                    >
                    <div v-else class="sl-muted">
                      两段数据不完整或统计方式不同，暂不计算变化。
                    </div>
                    <details
                      v-if="
                        metric.reasons.length ||
                        metric.before.missing_dates.length ||
                        metric.after.missing_dates.length
                      "
                    >
                      <summary>查看限制 / 缺失日期</summary>
                      <div>{{ metric.reasons.map(label).join("；") }}</div>
                      <div>
                        {{
                          [
                            ...metric.before.missing_dates,
                            ...metric.after.missing_dates
                          ].join("、")
                        }}
                      </div>
                    </details>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <div v-if="comparison" class="sl-cycle-range">
            <el-button
              v-if="hasExtraMetrics"
              text
              :aria-expanded="showAllMetrics"
              @click="showAllMetrics = !showAllMetrics"
              >{{
                showAllMetrics ? "收起其他指标" : "展开销售额、归因订单等指标"
              }}</el-button
            >
            <details>
              <summary>
                同期其他事件 {{ comparison.other_events.length }} 项
              </summary>
              <div v-for="other in comparison.other_events" :key="other.id">
                {{ other.occurred_date || dateText(other.occurred_at) }} ·
                {{ label(other.type) }}
              </div>
            </details>
            <p class="sl-muted">
              未纳入分析：{{
                comparison.unaccounted_factors.join("、") || "以来源披露为准"
              }}
            </p>
          </div>
          <NoticeBar
            v-if="series?.permissions.ads"
            title="前后变化，不能直接证明广告带来增量"
            description="广告销售成本比（ACOS）等于广告花费除以归因销售额，广告投入产出比（ROAS）用归因销售额除以广告花费。币种、归因周期或统计日期无法对齐时，页面省略变化值。"
          />
        </template>
      </section>
      <details v-if="candidates.length" class="sl-cycle-disclosure">
        <summary>
          无法对应到查询日期的来源记录
          {{ candidatesHaveMore ? `（最新 ${candidates.length} 条）` : `（${candidates.length} 条）` }}
        </summary>
        <div v-for="event in candidates" :key="event.id" class="sl-list-row">
          <template v-if="isSourceObservation(event)">
            {{ sourceObservationTitle(event) }} ·
            {{ sourceObservationTime(event) }}
            <div class="sl-muted">{{ sourceObservationLabel(event) }}</div>
          </template>
          <template v-else>
            {{ label(event.type) }} · {{ label(event.evidence_status) }} ·
            {{ event.source || "来源未提供" }}
            <div class="sl-muted">
              来源日期
              {{ event.source_date || event.occurred_date || "未知" }} ·
              {{ timezoneText(event.source_timezone)
              }}<span v-if="event.date_aligned === false">
                · 无法换算为站点日期</span
              >
            </div>
          </template>
        </div>
      </details>
      <div v-if="series" class="sl-cycle-sources">
        <details class="sl-cycle-disclosure">
          <summary>查看来源覆盖与归因口径</summary>
          <div class="sl-table-region">
            <table class="sl-data-table">
              <thead>
                <tr>
                  <th>来源</th>
                  <th>覆盖日 / 数据截至</th>
                  <th>日期基准</th>
                  <th>覆盖 / 成熟度</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(source, key) in visibleSources" :key="key">
                  <template v-if="source"
                    ><td>
                      {{ sourceNames[key] || key }}
                      <div v-if="key === 'ads'" class="sl-muted">
                        归因窗口：{{
                          source.attribution_window_days
                            ? `${source.attribution_window_days}天`
                            : "未提供，暂无效率指标"
                        }}
                      </div>
                    </td>
                    <td>
                      {{ source.covered_from || "未知" }} 至
                      {{ source.covered_to || "未知" }}
                      <div class="sl-muted">
                        {{ source.source_as_of || "来源时间未知" }}
                      </div>
                      <div class="sl-muted">
                        上次读取：{{ dateText(source.synced_at) }}
                      </div>
                    </td>
                    <td>
                      {{
                        source.date_basis === "SITE_DAY"
                          ? "按站点日统计"
                          : "按来源日期展示"
                      }}
                      ·
                      {{ timezoneText(source.timezone) }}
                      <div>{{ label(source.timezone_status) }}</div>
                    </td>
                    <td>
                      {{ label(source.coverage_status) }}
                      <div>{{ label(source.maturity_status) }}</div>
                    </td></template
                  >
                </tr>
              </tbody>
            </table>
          </div>
        </details>

        <CoveragePanel
          v-if="coverageScope"
          :shop-id="coverageScope.shopId"
          :first="coverageScope.first"
          :last="coverageScope.last"
          :ads="coverageScope.ads"
          @verified="load"
        />
      </div>
    </SectionCard>
  </div>
</template>
<style scoped lang="scss">
.sl-cycle-workspace {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(300px, 0.46fr);
  gap: 20px;
  min-width: 0;
}
.sl-cycle-workspace--compact {
  grid-template-columns: minmax(0, 1fr);
  gap: 12px;
}
.sl-cycle-workspace--compact .sl-cycle-day {
  padding: 12px 0 0;
  border-left: 0;
  border-top: 1px solid var(--line);
}
.sl-cycle-workspace--compact .sl-cycle-day .el-select {
  width: min(100%, 300px);
}
.sl-cycle-workspace--compact .sl-cycle-metrics {
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 140px), 1fr));
}
.sl-cycle-main,
.sl-cycle-day {
  min-width: 0;
}
.sl-cycle-chart {
  width: 100%;
  min-width: 0;
}
.sl-cycle-missing {
  margin-top: 8px;
}
.sl-cycle-chart:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 2px;
}
.sl-cycle-day {
  padding-left: 20px;
  border-left: 1px solid var(--line);
}
.sl-cycle-line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 12px;
}
.sl-cycle-line > strong {
  color: var(--ink-strong);
}
.sl-cycle-day .el-select {
  width: 100%;
}
.sl-cycle-metrics {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  margin: 16px 0;
}
.sl-cycle-metrics > div {
  padding: 12px 8px 12px 0;
  border-bottom: 1px solid var(--line);
}
.sl-cycle-metrics dt {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.sl-cycle-metrics dd {
  margin: 8px 0 0;
  color: var(--ink-strong);
  font-size: var(--text-lg);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
.sl-cycle-metrics small {
  font-size: var(--text-reading);
  font-weight: 400;
}
.sl-cycle-events {
  margin-top: 16px;
  border-top: 1px solid var(--line);
  padding-top: 12px;
}
.sl-cycle-event {
  appearance: none;
  background: transparent;
  border: 0;
  border-radius: var(--radius-control);
  color: var(--ink-body);
  cursor: pointer;
  font: inherit;
  font-size: var(--text-reading);
  padding: 8px;
  text-align: start;
  overflow-wrap: anywhere;
}
.sl-cycle-event:hover {
  background: var(--surface-sunken);
}
.sl-cycle-event.is-selected {
  background: color-mix(in srgb, var(--brand-600) 10%, transparent);
  color: var(--brand-ink);
}
.sl-cycle-event:focus-visible,
summary:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 2px;
}
.sl-cycle-event-picker .el-select {
  flex: 1 1 260px;
  min-width: 0;
  max-width: 460px;
}
.sl-cycle-day-events {
  display: grid;
  gap: 8px;
  margin-top: 16px;
}
.sl-cycle-day-event {
  display: grid;
  gap: 4px;
  border-bottom: 1px solid var(--line);
}
.sl-cycle-evidence {
  border-top: 1px solid var(--line);
  margin-top: 16px;
  padding-top: 16px;
}
.sl-cycle-disclosure {
  padding: 12px 0;
}
.sl-cycle-comparison,
.sl-cycle-sources,
.sl-cycle-week {
  border-top: 1px solid var(--line);
  margin-top: 16px;
  padding-top: 16px;
}
.sl-cycle-comparison > .sl-cycle-line {
  justify-content: space-between;
}
.sl-cycle-range {
  margin-top: 16px;
}
summary {
  color: var(--ink-muted);
  font-size: var(--text-base);
  cursor: pointer;
}
@media (max-width: 1050px) {
  .sl-cycle-workspace {
    grid-template-columns: minmax(0, 1fr);
  }
  .sl-cycle-day {
    padding: 16px 0 0;
    border-left: 0;
    border-top: 1px solid var(--line);
  }
  .sl-cycle-day .el-select {
    width: min(100%, 300px);
  }
}
</style>
