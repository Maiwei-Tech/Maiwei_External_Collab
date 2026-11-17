<script setup lang="ts">
/**
 * 物流数据分析(云仓管理 › 物流数据分析,2026-09-30)。
 *
 * 数据直接来自两张飞书表(物流表 + 运营表,按货件号合并),后端缓存 10 分钟、不存库。
 * 页面回答的是「发这个国家,走哪种方式、要多久、多少钱」:
 *   · 国家是第一层 —— 不同国家的时效和单价不能放在一张榜上比;
 *   · 每个国家里按运输方式比(空派 / 卡航 / 铁路 / 海派),货代只在同一方式真有第二家时才比;
 *   · 包税和递延分开 —— 同一方式包税每公斤贵 4 元左右,物流表的「渠道」看不出来。
 *
 * 口径:时效 = 签收日 − 发货日,只算已签收的票;「慢的时候」= P90(十票里九票在这个天数内签收);
 * 单价 = Σ实际物流费 ÷ Σ计费重(含附加费)。签收栏只写了字没写日期的票(多为「已上架」)
 * 算不出时效,单独计数,不当在途也不当已签收。
 *
 * 和「物流渠道洞察」(/product-lifecycle/index)是两个页面,那页原样保留。
 * 视觉稿与待拍板见 2026-09-30 会话;本页的局部写法见 docs/ui-page-recipes.md「物流数据分析」。
 */
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import echarts from "@/plugins/echarts";
import type { ECharts } from "echarts/core";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import ListRow from "@/components/portal/ListRow.vue";
import {
  getLogisticsOverview,
  type LaLane,
  type LogisticsOverview
} from "@/api/logistics-analysis";

defineOptions({ name: "WarehouseLogisticsAnalysis" });

const data = ref<LogisticsOverview | null>(null);
const loading = ref(false);
const loadError = ref("");
const countryKey = ref("");
const trendMetric = ref<"days" | "ykg">("days");
const trendOptions = [
  { label: "时效中位", value: "days" as const },
  { label: "单价", value: "ykg" as const }
];

/** 运输方式固定色(style/index.scss 的 --bi-mode-*),图表、圆点、区间条共用 */
const MODE_VAR: Record<string, string> = {
  空派: "--bi-mode-air",
  卡航: "--bi-mode-truck",
  铁路: "--bi-mode-rail",
  海派: "--bi-mode-sea"
};
const modeColor = (mode: string) => `var(${MODE_VAR[mode] ?? "--ink-faint"})`;

const nf0 = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 0 });
const nf1 = new Intl.NumberFormat("zh-CN", {
  minimumFractionDigits: 1,
  maximumFractionDigits: 1
});
const fmt = (v: number | null | undefined, digits: 0 | 1 = 0) =>
  v === null || v === undefined ? "—" : (digits ? nf1 : nf0).format(v);

/** 天数:没有签收样本时只显示「—」,不带「天」 */
const dayText = (v: number | null) => (v === null ? "—" : `${v} 天`);

function errText(e: unknown) {
  const err = e as {
    response?: { data?: { detail?: string } };
    message?: string;
  };
  return err?.response?.data?.detail || err?.message || "读取失败";
}

async function load(refresh = false) {
  loading.value = true;
  loadError.value = "";
  try {
    const d = await getLogisticsOverview(refresh);
    data.value = d;
    if (!d.countries.some(c => c.key === countryKey.value)) {
      countryKey.value = d.countries[0]?.key ?? "";
    }
  } catch (e) {
    loadError.value = errText(e);
    // 手上已有数据时不清空页面,只提示这次没读成
    if (data.value) ElMessage.error(`重新读取失败:${loadError.value}`);
  } finally {
    loading.value = false;
  }
}

const country = computed(
  () => data.value?.countries.find(c => c.key === countryKey.value) ?? null
);
const countryOptions = computed(
  () =>
    data.value?.countries.map(c => ({
      label: c.label,
      value: c.key,
      count: c.shipments
    })) ?? []
);
const thinDays = computed(() => data.value?.thresholds.thin_days ?? 20);

const subtitle = computed(() => {
  const d = data.value;
  if (!d) return "读取飞书「物流发货计划表」与「运营物流发货计划表」";
  const [a, b] = d.sources;
  return `飞书「${a?.title ?? ""}」+「${b?.title ?? ""}」按货件号合并 · ${d.year} 年 1 月 1 日至今`;
});
const hhmm = (iso: string) => iso.slice(11, 16);

/** 国家切换旁的一句提醒:只说真正影响读数的事 */
const countryHint = computed(() => {
  const c = country.value;
  if (!c) return "";
  if (c.key === "其它") {
    return `不到 ${data.value?.thresholds.min_country} 票的国家放在这里,每个「国家·方式」单独算`;
  }
  const hurt = c.lanes.find(
    ln => ln.sign_text >= 10 && ln.days_n < thinDays.value * 2
  );
  return hurt
    ? `${c.label}${hurt.mode} ${hurt.sign_text} 票签收栏只写了字、没有日期,时效只有 ${hurt.days_n} 票撑着`
    : "";
});

const unsignedCaption = computed(() => {
  const c = country.value;
  if (!c) return "";
  return c.sign_text
    ? `其中 ${c.sign_text} 票签收栏写了字、没有日期`
    : "多是最近发的在途货";
});

// ── 运输方式对比:时效区间条 ──
const rangeMax = computed(() => {
  const p90s = country.value?.lanes.map(ln => ln.p90 ?? 0) ?? [];
  return Math.max(20, Math.ceil(Math.max(0, ...p90s) / 10) * 10);
});
const ticks = computed(() => {
  const out: number[] = [];
  for (let t = 0; t <= rangeMax.value; t += 10) out.push(t);
  return out;
});
const pos = (v: number) => `${(v / rangeMax.value) * 100}%`;
/**
 * 时效标签放哪:默认在 P90 竖线右边;P90 超过刻度六成放不下时挪到中位圆点左边;
 * 圆点也太靠左(左边不到四成刻度)、两边都放不下时,放到轨道下方。
 */
const labelPlace = (ln: LaLane): "after" | "before" | "below" => {
  if (ln.p50 === null || ln.p90 === null || ln.p90 / rangeMax.value <= 0.62)
    return "after";
  return ln.p50 / rangeMax.value >= 0.4 ? "before" : "below";
};

// ── 同一种方式里的货代:只列真有第二家的 ──
const multiCarrierLanes = computed(
  () => country.value?.lanes.filter(ln => ln.carriers.length > 1) ?? []
);

// ── 包税 / 递延 ──
const MIN_TAX_SAMPLES = 5;
const taxRows = computed(() =>
  (country.value?.lanes ?? []).map(ln => {
    const d = ln.taxes.find(t => t.tax === "递延");
    const b = ln.taxes.find(t => t.tax === "包税");
    const ok = (t?: { shipments: number }) =>
      !!t && t.shipments >= MIN_TAX_SAMPLES;
    return {
      label: ln.label,
      mode: ln.mode,
      deferred: d,
      taxed: b,
      diff:
        ok(d) && ok(b) && d!.ykg !== null && b!.ykg !== null
          ? b!.ykg - d!.ykg
          : null
    };
  })
);
/** 带正负号的差价:包税贵是正数,包税反而便宜是负数 */
const signed = (v: number | null) =>
  v === null ? "—" : `${v > 0 ? "+" : v < 0 ? "−" : ""}${fmt(Math.abs(v), 1)}`;
const taxNote = computed(() => {
  const diffs = taxRows.value
    .map(r => r.diff)
    .filter((v): v is number => v !== null);
  if (!diffs.length) return "这个国家基本只有一种口径,没有可比的。";
  const lo = Math.min(...diffs);
  const hi = Math.max(...diffs);
  if (lo > 0)
    return lo === hi
      ? `同一方式包税每公斤贵 ${fmt(lo, 1)} 元。`
      : `同一方式包税每公斤贵 ${fmt(lo, 1)}–${fmt(hi, 1)} 元。`;
  return `同一方式包税比递延每公斤差 ${signed(lo)} 到 ${signed(hi)} 元(正数 = 包税贵)。`;
});

// ── 月度走势(ECharts)──
const trendEl = ref<HTMLDivElement | null>(null);
let trendChart: ECharts | null = null;
let resizeOb: ResizeObserver | null = null;
let themeOb: MutationObserver | null = null;
const MIN_MONTH_DAYS = 3; // 签收不到 3 票的月份不画时效点
const INCOMPLETE = 0.8; // 签收不到八成的月份画空心点:数字还会变

type TipItem = {
  axisValueLabel?: string;
  marker?: string;
  seriesName?: string;
  data: { value: number; meta: LaLane["monthly"][number] } | null;
};

const cssVar = (name: string) =>
  getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const esc = (s: string) =>
  s.replace(
    /[&<>"]/g,
    c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!
  );

function trendOption() {
  const d = data.value;
  const c = country.value;
  if (!d || !c) return {};
  const days = trendMetric.value === "days";
  const muted = cssVar("--ink-muted");
  const faint = cssVar("--ink-faint");
  const line = cssVar("--line");
  const panel = cssVar("--surface-panel");
  const mono = cssVar("--font-mono");
  const small = parseFloat(cssVar("--text-sm")) || 13;
  const seenMode: Record<string, number> = {};
  const series = c.lanes.map(ln => {
    const color = cssVar(MODE_VAR[ln.mode] ?? "--ink-faint");
    // 「其它」里同一方式会有好几个国家:同色,线型区分
    const nth = (seenMode[ln.mode] = (seenMode[ln.mode] ?? -1) + 1);
    return {
      name: ln.label,
      type: "line" as const,
      connectNulls: false,
      symbolSize: 8,
      lineStyle: {
        width: 2,
        color,
        type: ["solid", "dashed", "dotted"][nth % 3]
      },
      itemStyle: { color, borderColor: color, borderWidth: 2 },
      data: ln.monthly.map(m => {
        if (days) {
          if (m.p50 === null || m.days_n < MIN_MONTH_DAYS) return null;
          const open = m.shipments > 0 && m.signed / m.shipments < INCOMPLETE;
          return {
            value: m.p50,
            // 空心 = 底色填充 + 方式色描边(emptyCircle 描边吃的是 color,会跟着变成底色、整点隐形)
            symbol: "circle",
            itemStyle: open
              ? { color: panel, borderColor: color, borderWidth: 2 }
              : undefined,
            meta: m
          };
        }
        return m.ykg === null
          ? null
          : { value: m.ykg, symbol: "circle", meta: m };
      })
    };
  });
  return {
    animationDuration: parseFloat(cssVar("--motion-base")) || 240,
    grid: { left: 44, right: 16, top: 16, bottom: 48 },
    legend: {
      bottom: 0,
      icon: "circle",
      itemWidth: 9,
      itemHeight: 9,
      textStyle: { color: muted, fontSize: small }
    },
    tooltip: {
      trigger: "axis",
      backgroundColor: panel,
      borderColor: line,
      textStyle: { color: cssVar("--ink-body"), fontSize: small },
      extraCssText:
        "border-radius: var(--radius-control); box-shadow: var(--studio-soft-shadow);",
      formatter: (items: TipItem[]) => {
        const head = esc(items[0]?.axisValueLabel ?? "");
        const rows = items
          .filter(it => it.data)
          .map(it => {
            const m = it.data!.meta;
            const v = days
              ? `${it.data!.value} 天`
              : `${fmt(it.data!.value, 1)} 元/kg`;
            const extra = days
              ? `${m.shipments} 票,已签收 ${m.signed}`
              : `${m.shipments} 票`;
            return `${it.marker}${esc(it.seriesName ?? "")}:<b>${v}</b> <span style="color:${muted}">${extra}</span>`;
          });
        return [head, ...rows].join("<br/>");
      }
    },
    xAxis: {
      type: "category",
      data: d.months.map(m => `${Number(m.slice(5))}月`),
      axisLine: { lineStyle: { color: line } },
      axisTick: { show: false },
      axisLabel: { color: faint, fontSize: small }
    },
    yAxis: {
      type: "value",
      name: days ? "天" : "元/kg",
      nameTextStyle: { color: faint, fontSize: small },
      splitLine: { lineStyle: { color: line } },
      axisLabel: { color: faint, fontFamily: mono, fontSize: small - 1 }
    },
    series
  };
}

function renderTrend() {
  if (!trendEl.value) return;
  // 容器被 v-if 重建过的话,旧实例还挂在已经脱离文档的节点上:换新的
  if (trendChart && trendChart.getDom() !== trendEl.value) {
    resizeOb?.disconnect();
    trendChart.dispose();
    trendChart = null;
  }
  if (!trendChart) {
    trendChart = echarts.init(trendEl.value);
    resizeOb = new ResizeObserver(() => trendChart?.resize());
    resizeOb.observe(trendEl.value);
  }
  trendChart.setOption(trendOption(), { notMerge: true });
}

watch([data, countryKey, trendMetric], () => nextTick(renderTrend));

onMounted(() => {
  load();
  // 暗色切换:html 的 class 变了就按新 token 重画
  themeOb = new MutationObserver(ms => {
    if (ms.some(m => m.attributeName === "class")) renderTrend();
  });
  themeOb.observe(document.documentElement, { attributes: true });
});
onUnmounted(() => {
  themeOb?.disconnect();
  resizeOb?.disconnect();
  trendChart?.dispose();
  trendChart = null;
});
</script>

<template>
  <div class="la-page">
    <PageHeader title="物流数据分析" :subtitle="subtitle" icon="ph/truck">
      <span v-if="data" class="la-stamp"
        >读取于 {{ hhmm(data.fetched_at) }}</span
      >
      <el-button class="studio-ghost" :loading="loading" @click="load(true)">
        重新读取
      </el-button>
    </PageHeader>

    <SectionCard v-if="!data">
      <EmptyState
        v-if="loading"
        icon="ph/hourglass-medium"
        title="正在读取飞书表"
        description="要读两张表,大约 5 秒。"
      />
      <EmptyState
        v-else
        icon="ph/info"
        title="没读到飞书表"
        :description="loadError || '还没有数据'"
      >
        <el-button class="studio-primary" @click="load(true)">重试</el-button>
      </EmptyState>
    </SectionCard>

    <template v-else>
      <NoticeBar
        v-if="data.stale"
        :title="`飞书这次没读成功,下面是 ${hhmm(data.fetched_at)} 读到的数据`"
        :description="data.error ?? ''"
      />

      <div class="la-toolbar">
        <SegmentedControl
          v-model="countryKey"
          :options="countryOptions"
          aria-label="目的国"
        />
        <span v-if="countryHint" class="la-hint">{{ countryHint }}</span>
      </div>

      <template v-if="country">
        <MetricGrid>
          <MetricCard
            label="发货票数"
            :value="fmt(country.shipments)"
            unit="票"
            caption="今年至今"
          />
          <MetricCard label="计费重合计" :value="fmt(country.kg)" unit="kg" />
          <MetricCard
            label="实际物流费"
            :value="fmt(country.fee / 10000, 1)"
            unit="万元"
          />
          <MetricCard
            label="平均单价"
            :value="fmt(country.ykg, 1)"
            unit="元/kg"
            caption="所有方式混在一起,只看总账"
          />
          <MetricCard
            label="未签收"
            :value="fmt(country.unsigned + country.sign_text)"
            unit="票"
            :caption="unsignedCaption"
          />
        </MetricGrid>

        <SectionCard
          variant="strong"
          title="运输方式对比"
          subtitle="同一个国家里比。圆点是时效中位数,色条延伸到「慢的时候」(十票里九票在这个天数内签收)。单价 = 实际物流费 ÷ 计费重,含附加费。"
        >
          <div class="la-ranges">
            <div v-for="ln in country.lanes" :key="ln.label" class="la-rrow">
              <div class="la-rname">
                <i class="la-dot" :style="{ background: modeColor(ln.mode) }" />
                <div class="la-rname-text">
                  <b>{{ ln.label }}</b>
                  <span
                    >{{ ln.carriers[0]?.name }} {{ ln.carriers[0]?.share }}% ·
                    {{ ln.shipments }} 票</span
                  >
                </div>
              </div>
              <div
                :class="[
                  'la-track',
                  { 'has-below': labelPlace(ln) === 'below' }
                ]"
              >
                <i
                  v-for="t in ticks"
                  :key="t"
                  class="la-grid"
                  :style="{ left: pos(t) }"
                />
                <template v-if="ln.p50 !== null && ln.p90 !== null">
                  <i
                    class="la-bar"
                    :style="{
                      left: pos(ln.p50),
                      width: pos(ln.p90 - ln.p50),
                      background: modeColor(ln.mode)
                    }"
                  />
                  <i
                    class="la-p90"
                    :style="{
                      left: pos(ln.p90),
                      background: modeColor(ln.mode)
                    }"
                  />
                  <i
                    class="la-p50"
                    :style="{
                      left: pos(ln.p50),
                      background: modeColor(ln.mode)
                    }"
                  />
                  <span
                    :class="['la-lab', `is-${labelPlace(ln)}`]"
                    :style="{
                      left:
                        labelPlace(ln) === 'after' ? pos(ln.p90) : pos(ln.p50)
                    }"
                  >
                    {{ ln.p50 }} 天 · 慢时 {{ ln.p90 }} 天
                  </span>
                </template>
                <span v-else class="la-lab la-lab--none">没有签收样本</span>
              </div>
              <div class="la-price">
                <b>{{ fmt(ln.ykg, 1) }}</b>
                <span>元/kg</span>
              </div>
            </div>
            <div class="la-axis" aria-hidden="true">
              <span class="la-axis-unit">时效(天)</span>
              <div class="la-ticks">
                <span v-for="t in ticks" :key="t" :style="{ left: pos(t) }">
                  {{ t }}
                </span>
              </div>
              <span />
            </div>
          </div>
          <p class="la-foot">
            只算已签收的票;还在路上的慢件没进来,实际只会更慢。时效样本少于
            {{ thinDays }} 票的在下表标「样本少」。
          </p>
        </SectionCard>

        <SectionCard
          title="各方式明细"
          subtitle="单价按计费重分三段:同一条线小票每公斤贵得多。每段取每票单价的中位数。"
          flush
        >
          <el-table :data="country.lanes" class="studio-table" row-key="label">
            <el-table-column label="方式" min-width="130">
              <template #default="{ row }">
                <span class="la-mode">
                  <i
                    class="la-dot"
                    :style="{ background: modeColor(row.mode) }"
                  />
                  {{ row.label }}
                </span>
              </template>
            </el-table-column>
            <el-table-column label="主力货代" min-width="120">
              <template #default="{ row }">
                {{ row.carriers[0]?.name }}
                <span class="la-muted">{{ row.carriers[0]?.share }}%</span>
              </template>
            </el-table-column>
            <el-table-column label="票数" align="right" min-width="70">
              <template #default="{ row }">
                <span class="la-num">{{ row.shipments }}</span>
              </template>
            </el-table-column>
            <el-table-column label="时效中位" align="right" min-width="90">
              <template #default="{ row }">
                <span class="la-num">{{ dayText(row.p50) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="慢的时候" align="right" min-width="90">
              <template #default="{ row }">
                <span class="la-num">{{ dayText(row.p90) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="时效样本" align="right" min-width="120">
              <template #default="{ row }">
                <StatusBadge
                  v-if="row.days_n < thinDays"
                  tone="warning"
                  class="la-inline-badge"
                  >样本少</StatusBadge
                >
                <span class="la-num">{{ row.days_n }}</span>
              </template>
            </el-table-column>
            <el-table-column
              v-for="(tier, i) in country.lanes[0]?.tiers ?? []"
              :key="tier.label"
              :label="tier.label"
              align="right"
              min-width="104"
            >
              <template #default="{ row }">
                <span v-if="row.tiers[i].ykg !== null" class="la-num">
                  {{ fmt(row.tiers[i].ykg, 1) }}
                </span>
                <span v-else class="la-muted">没发过</span>
              </template>
            </el-table-column>
            <el-table-column label="未签收" align="right" min-width="80">
              <template #default="{ row }">
                <span class="la-num">{{ row.unsigned + row.sign_text }}</span>
              </template>
            </el-table-column>
          </el-table>
        </SectionCard>

        <div class="la-two">
          <SectionCard
            title="同一种方式里的货代"
            subtitle="只列真有第二家在走的方式。票数少的只看个大概。"
          >
            <EmptyState
              v-if="!multiCarrierLanes.length"
              size="compact"
              icon="ph/tray"
              title="每种方式都只有一家在走"
              description="这个国家没有可比的货代。"
            />
            <div
              v-for="ln in multiCarrierLanes"
              :key="ln.label"
              class="la-cgroup"
            >
              <div class="la-cgroup-head">
                <i class="la-dot" :style="{ background: modeColor(ln.mode) }" />
                {{ ln.label }} · {{ ln.shipments }} 票
              </div>
              <ListRow
                v-for="c in ln.carriers"
                :key="c.name"
                :meta="
                  `${c.shipments} 票(${c.share}%) · ` +
                  (c.p50 === null
                    ? '没有签收样本'
                    : `时效中位 ${c.p50} 天,慢时 ${c.p90} 天`) +
                  (Object.keys(c.merged_from).length
                    ? ` · 含旧名 ${Object.entries(c.merged_from)
                        .map(([k, n]) => `「${k}」${n} 票`)
                        .join('、')}`
                    : '')
                "
              >
                <template #title>
                  <span class="la-ctitle">
                    {{ c.name }}
                    <StatusBadge v-if="c.price_flag" tone="danger"
                      >单价待核</StatusBadge
                    >
                    <StatusBadge v-else-if="c.days_n < 5" tone="warning"
                      >样本少</StatusBadge
                    >
                  </span>
                </template>
                <template #trailing>
                  <span class="la-cprice">
                    <b>{{ fmt(c.ykg, 1) }}</b> 元/kg
                  </span>
                </template>
              </ListRow>
            </div>
          </SectionCard>

          <SectionCard
            title="包税和递延的差价"
            subtitle="口径来自运营表:渠道写了 PVA 算递延,否则看「是否包税」。"
            flush
          >
            <el-table :data="taxRows" class="studio-table" row-key="label">
              <el-table-column label="方式" min-width="110">
                <template #default="{ row }">
                  <span class="la-mode">
                    <i
                      class="la-dot"
                      :style="{ background: modeColor(row.mode) }"
                    />
                    {{ row.label }}
                  </span>
                </template>
              </el-table-column>
              <el-table-column
                v-for="col in [
                  { key: 'deferred', label: '递延 元/kg' },
                  { key: 'taxed', label: '包税 元/kg' }
                ]"
                :key="col.key"
                :label="col.label"
                align="right"
                min-width="120"
              >
                <template #default="{ row }">
                  <template
                    v-if="
                      row[col.key] && row[col.key].shipments >= MIN_TAX_SAMPLES
                    "
                  >
                    <span class="la-num">{{ fmt(row[col.key].ykg, 1) }}</span>
                    <span class="la-muted la-count"
                      >{{ row[col.key].shipments }} 票</span
                    >
                  </template>
                  <span v-else class="la-muted">{{
                    row[col.key] ? `${row[col.key].shipments} 票,太少` : "没有"
                  }}</span>
                </template>
              </el-table-column>
              <el-table-column label="包税比递延" align="right" min-width="96">
                <template #default="{ row }">
                  <span class="la-num">{{ signed(row.diff) }}</span>
                </template>
              </el-table-column>
            </el-table>
            <template #footer>
              <span class="la-foot">{{ taxNote }}</span>
            </template>
          </SectionCard>
        </div>

        <SectionCard
          title="月度走势"
          :subtitle="
            trendMetric === 'days'
              ? '按发货月份。空心点 = 这个月还有两成以上的票没签收,数字还会变;签收不到 3 票的月份不画点。'
              : '按发货月份,每月的 Σ运费 ÷ Σ计费重。'
          "
        >
          <template #extra>
            <SegmentedControl
              v-model="trendMetric"
              :options="trendOptions"
              aria-label="走势指标"
            />
          </template>
          <div ref="trendEl" class="la-chart" />
        </SectionCard>
      </template>

      <SectionCard
        title="数据待补"
        subtitle="两张飞书表里需要回源头改的地方,改完下次读表自动生效。和上面选的国家无关。"
      >
        <EmptyState
          v-if="!data.issues.length"
          size="compact"
          icon="ph/check-circle"
          title="没有要补的"
          description="两张表这次读下来没发现问题。"
        />
        <ListRow
          v-for="it in data.issues"
          :key="it.code"
          tone="warning"
          :title="it.title"
          :meta="`${it.detail}。${it.impact}`"
        >
          <template #trailing>
            <StatusBadge tone="warning" :dot="false">
              {{ it.count }} {{ it.unit }}
            </StatusBadge>
          </template>
        </ListRow>
      </SectionCard>
    </template>
  </div>
</template>

<style scoped lang="scss">
.la-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
}

.la-stamp {
  font-size: var(--text-sm);
  color: var(--ink-muted);
}

.la-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 16px;
  align-items: center;
}

.la-hint {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.la-dot {
  display: inline-block;
  flex: none;
  width: 10px;
  height: 10px;
  border-radius: 50%;
}

.la-num {
  font-family: var(--font-mono);
  font-variant-numeric: tabular-nums;
}

.la-muted {
  color: var(--ink-faint);
}

/* 数字后面跟的票数:间距用 margin,别靠模板里的空格(格式化一换行就被编译掉了) */
.la-count {
  margin-left: 6px;
}

.la-foot {
  margin: 12px 0 0;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

/* ── 时效区间条:一行 = 方式名 | 0~N 天的轨道(圆点 = 中位,色条到 P90)| 单价 ── */
.la-ranges {
  display: flex;
  flex-direction: column;
}

.la-rrow,
.la-axis {
  display: grid;
  grid-template-columns: 172px minmax(0, 1fr) 96px;
  gap: 14px;
  align-items: center;
}

.la-rrow {
  padding: 8px 0;
  border-bottom: 1px solid var(--line);
}

.la-rname {
  display: flex;
  gap: 10px;
  align-items: center;
  min-width: 0;
}

.la-rname-text {
  min-width: 0;

  b {
    display: block;
    font-size: var(--text-base);
    color: var(--ink-strong);
  }

  span {
    display: block;
    overflow: hidden;
    text-overflow: ellipsis;
    font-size: var(--text-reading);
    color: var(--ink-muted);
    white-space: nowrap;
  }
}

.la-track {
  position: relative;
  height: 30px;

  &.has-below {
    height: 52px;
  }
}

.la-grid {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 1px;
  background: var(--line);
}

.la-bar {
  position: absolute;
  top: 9px;
  height: 12px;
  border-radius: var(--radius-pill);
  opacity: 0.28;
}

.la-p90 {
  position: absolute;
  top: 8px;
  width: 3px;
  height: 14px;
  margin-left: -1.5px;
  border-radius: var(--radius-pill);
}

.la-p50 {
  position: absolute;
  top: 6px;
  width: 18px;
  height: 18px;
  margin-left: -9px;
  border: 3px solid var(--surface-panel);
  border-radius: 50%;
}

.la-lab {
  position: absolute;
  top: 5px;
  margin-left: 10px;
  font-size: var(--text-reading);
  font-variant-numeric: tabular-nums;
  color: var(--ink-body);
  white-space: nowrap;

  &.is-before {
    margin-left: -14px;
    transform: translateX(-100%);
  }

  /* 左右都放不下:挪到轨道下方,从中位圆点下面起 */
  &.is-below {
    top: 30px;
    margin-left: -9px;
  }

  &--none {
    left: 0;
    margin-left: 0;
    color: var(--ink-faint);
  }
}

.la-price {
  text-align: right;

  b {
    font-family: var(--font-mono);
    font-size: var(--text-md);
    font-variant-numeric: tabular-nums;
    color: var(--ink-strong);
  }

  span {
    display: block;
    font-size: var(--text-sm);
    color: var(--ink-muted);
  }
}

.la-axis {
  padding-top: 4px;
}

.la-axis-unit {
  font-size: var(--text-sm);
  color: var(--ink-faint);
  text-align: right;
}

.la-ticks {
  position: relative;
  height: 16px;

  span {
    position: absolute;
    font-family: var(--font-mono);
    font-size: var(--text-xs);
    color: var(--ink-faint);
    white-space: nowrap;
    transform: translateX(-50%);
  }
}

/* ── 表格 ── */
.la-mode {
  display: inline-flex;
  gap: 8px;
  align-items: center;
}

.la-inline-badge {
  margin-right: 8px;
}

/* ── 两栏 ── */
.la-two {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
  align-items: start;
}

.la-cgroup + .la-cgroup {
  margin-top: 12px;
}

.la-cgroup-head {
  display: flex;
  gap: 8px;
  align-items: center;
  padding-bottom: 2px;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.la-ctitle {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.la-cprice {
  font-size: var(--text-sm);
  color: var(--ink-muted);
  white-space: nowrap;

  b {
    font-family: var(--font-mono);
    font-size: var(--text-base);
    font-variant-numeric: tabular-nums;
    color: var(--ink-strong);
  }
}

.la-chart {
  width: 100%;
  height: 300px;
}

@media (width <= 1100px) {
  .la-two {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (width <= 640px) {
  .la-rrow,
  .la-axis {
    grid-template-columns: minmax(0, 1fr) 84px;
  }

  .la-rrow .la-track,
  .la-axis .la-ticks {
    grid-column: 1 / -1;
  }

  .la-rrow .la-track {
    grid-row: 2;
  }

  .la-axis > span {
    display: none;
  }
}
</style>
