<script setup lang="ts">
import {
  computed,
  nextTick,
  onActivated,
  onBeforeUnmount,
  onMounted,
  ref,
  watch
} from "vue";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import DeltaBadge from "@/components/portal/DeltaBadge.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import OriginsPanel from "./OriginsPanel.vue";
import SimilarityPanel from "./SimilarityPanel.vue";
import ManagementOverview from "./ManagementOverview.vue";
import InvestmentPanel from "./InvestmentPanel.vue";
import echarts from "@/plugins/echarts";
import type { ECharts } from "echarts/core";
import {
  fetchCompanyOverview,
  fetchShopPortfolio,
  fetchMarketCalendar,
  fetchCrossShop,
  type Overview,
  type Portfolio,
  type Shop,
  type MarketCalendar,
  type CrossShop
} from "@/api/company-insights";

defineOptions({ name: "CompanyInsights" });
const data = ref<Overview | null>(null);
const portfolio = ref<Portfolio | null>(null);
const calendar = ref<MarketCalendar | null>(null);
const loading = ref(false);
const detailLoading = ref(false);
const calendarLoading = ref(false);
const error = ref("");
const detailError = ref("");
const calendarError = ref("");
const site = ref("all");
const business = ref("all");
const appliedScope = ref({ business: "all", site: "all", team: "all" });
const team = ref("all");
const days = ref(28);
const view = ref("shops");
const selectedSid = ref("");
const page = ref(1);
const shopPage = ref(1);
const showShops = ref(false);
const focusedSid = ref("");
const search = ref("");
const shopQuery = ref("");
const shopFocus = ref("all");
const shopSort = ref("revenueCny");
const crossShop = ref<CrossShop | null>(null);
const crossVisible = ref(false);
const crossLoading = ref(false);
const crossError = ref("");
let crossRequest = 0;
const calendarSite = ref("UK");
const productionDays = ref(10);
const transitDays = ref(45);
const bufferDays = ref(14);
const chartEl = ref<HTMLDivElement>();
let chart: ECharts | null = null;
let resize: ResizeObserver | null = null;
let theme: MutationObserver | null = null;
let overviewRequest = 0;
let detailRequest = 0;
let calendarRequest = 0;
const sites: Record<string, string> = {
  UK: "英国",
  US: "美国",
  CA: "加拿大",
  AU: "澳洲",
  DE: "德国",
  FR: "法国",
  IT: "意大利",
  ES: "西班牙",
  NL: "荷兰",
  BE: "比利时",
  PL: "波兰",
  SE: "瑞典",
  IE: "爱尔兰",
  UNKNOWN: "待识别站点"
};
const businessLabel: Record<string, string> = {
  jp: "精铺",
  ph: "铺货",
  unknown: "待确认"
};
const options = [
  { label: "经营概览", value: "shops" },
  { label: "商品货盘", value: "products" },
  { label: "投入费用", value: "investments" },
  { label: "重复开品", value: "similarity" },
  { label: "节日与备货", value: "calendar" },
  { label: "原点产品探索", value: "origins" }
];
const businessOptions = [
  { label: "全部店铺", value: "all" },
  { label: "精铺", value: "jp" },
  { label: "铺货", value: "ph" },
  { label: "归属待确认", value: "unknown" }
];
const selected = computed(() =>
  data.value?.shops.find(shop => shop.sid === selectedSid.value)
);
const rankedShops = computed(() =>
  (data.value?.shops ?? [])
    .filter(shop => {
      const match = `${shop.name} ${shop.operator} ${shop.team}`
        .toLowerCase()
        .includes(shopQuery.value.trim().toLowerCase());
      if (!match || (focusedSid.value && shop.sid !== focusedSid.value))
        return false;
      if (shopFocus.value === "positive")
        return shop.profitCny != null && shop.profitCny > 0;
      if (shopFocus.value === "breakeven") return shop.profitCny === 0;
      if (shopFocus.value === "noProfit") return shop.profitCny == null;
      if (shopFocus.value === "loss")
        return shop.profitCny != null && shop.profitCny < 0;
      if (shopFocus.value === "nosales")
        return shop.offers > 0 && !shop.observedDays;
      if (shopFocus.value === "unbound") return (shop.unbound ?? 0) > 0;
      return true;
    })
    .sort(
      (a, b) =>
        ((b[shopSort.value as keyof Shop] as number | null) ?? -Infinity) -
        ((a[shopSort.value as keyof Shop] as number | null) ?? -Infinity)
    )
);
const visibleShops = computed(() =>
  rankedShops.value.slice((shopPage.value - 1) * 20, shopPage.value * 20)
);
const pendingFilters = computed(
  () =>
    site.value !== appliedScope.value.site ||
    team.value !== appliedScope.value.team ||
    (data.value && days.value !== data.value.periodDays)
);
const money = (value: number | null | undefined) =>
  value == null
    ? "未读到记录"
    : Math.abs(value) >= 10000
      ? `${(value / 10000).toLocaleString("zh-CN", { maximumFractionDigits: 1 })} 万`
      : value.toLocaleString("zh-CN", { maximumFractionDigits: 0 });
function focusShops(kind: string) {
  focusedSid.value = "";
  showShops.value = true;
  shopFocus.value = kind;
  shopPage.value = 1;
  void nextTick(() =>
    document
      .getElementById("company-shop-ranking")
      ?.scrollIntoView({ block: "start" })
  );
}
function focusShop(sid: string) {
  focusedSid.value = sid;
  showShops.value = true;
  shopFocus.value = "all";
  shopQuery.value = "";
  shopPage.value = 1;
  void nextTick(() =>
    document
      .getElementById("company-shop-ranking")
      ?.scrollIntoView({ block: "start" })
  );
}
const fmt = (value: number | null | undefined) =>
  value == null
    ? "未知"
    : new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 1 }).format(
        value
      );
const pct = (value: number | null | undefined) =>
  value == null ? "未验证" : `${(value * 100).toFixed(1)}%`;
const planning = () => ({
  production_days: productionDays.value,
  transit_days: transitDays.value,
  buffer_days: bufferDays.value
});

async function loadOverview() {
  const request = ++overviewRequest;
  const scope = {
    business: business.value,
    site: site.value,
    team: team.value
  };
  appliedScope.value = scope;
  showShops.value = false;
  focusedSid.value = "";
  ++detailRequest;
  ++crossRequest;
  chart?.clear();
  detailLoading.value = false;
  detailError.value = "";
  crossVisible.value = false;
  crossShop.value = null;
  portfolio.value = null;
  data.value = null;
  loading.value = true;
  error.value = "";
  try {
    const result = await fetchCompanyOverview({
      ...scope,
      days: days.value
    });
    if (request !== overviewRequest) return;
    data.value = result;
    appliedScope.value = scope;
    shopPage.value = 1;
    if (!result.shops.some(shop => shop.sid === selectedSid.value))
      selectedSid.value = "";
    if (selected.value) void loadPortfolio();
  } catch {
    if (request === overviewRequest)
      error.value = "经营数据暂时不可用，请重试。未将失败作为零销量。";
  } finally {
    if (request === overviewRequest) {
      loading.value = false;
      await nextTick();
      draw();
    }
  }
}
async function loadPortfolio() {
  const request = ++detailRequest;
  portfolio.value = null;
  detailError.value = "";
  if (!selectedSid.value) return;
  detailLoading.value = true;
  try {
    const result = await fetchShopPortfolio(selectedSid.value, {
      page: page.value,
      search: search.value,
      ...planning()
    });
    if (request !== detailRequest) return;
    portfolio.value = result;
  } catch {
    if (request === detailRequest)
      detailError.value = "货盘读取失败，请重试；未显示旧店铺结果。";
  } finally {
    if (request === detailRequest) detailLoading.value = false;
  }
}
async function loadCalendar() {
  const request = ++calendarRequest;
  calendar.value = null;
  calendarError.value = "";
  calendarLoading.value = true;
  try {
    const result = await fetchMarketCalendar({
      site: calendarSite.value,
      ...planning()
    });
    if (request === calendarRequest) calendar.value = result;
  } catch {
    if (request === calendarRequest)
      calendarError.value = "日历读取失败，请重试。";
  } finally {
    if (request === calendarRequest) calendarLoading.value = false;
  }
}
function chooseShop(shop: Shop) {
  selectedSid.value = shop.sid;
  search.value = "";
  page.value = 1;
  calendarSite.value = shop.site;
  view.value = "products";
  void loadPortfolio();
  void loadCalendar();
  void nextTick(draw);
}
function updatePlanning() {
  void loadCalendar();
  if (selectedSid.value) void loadPortfolio();
}
async function inspectProduct(sku: string) {
  const request = ++crossRequest;
  crossShop.value = null;
  crossError.value = "";
  crossVisible.value = true;
  crossLoading.value = true;
  try {
    const result = await fetchCrossShop(sku, appliedScope.value);
    if (request === crossRequest) crossShop.value = result;
  } catch {
    if (request === crossRequest)
      crossError.value = "跨店对照读取失败，请重试。";
  } finally {
    if (request === crossRequest) crossLoading.value = false;
  }
}
function draw() {
  if (!chartEl.value || !data.value) return;
  chart ??= echarts.init(chartEl.value);
  const tokens = getComputedStyle(document.documentElement);
  const token = (name: string) => tokens.getPropertyValue(name).trim();
  const points = selected.value?.history ?? data.value.trend;
  const future = selected.value?.forecast.available
    ? selected.value.forecast.points
    : [];
  chart.setOption(
    {
      animation: false,
      textStyle: {
        color: token("--ink-body"),
        fontFamily: token("--font-sans"),
        fontSize: parseFloat(token("--text-reading"))
      },
      tooltip: { trigger: "axis", renderMode: "richText" },
      grid: { left: 55, right: 24, top: 30, bottom: 40 },
      legend: { textStyle: { color: token("--ink-body") } },
      xAxis: {
        type: "category",
        data: [
          ...points.map(point => point.day),
          ...future.map(point => point.day)
        ],
        axisLabel: {
          color: token("--ink-muted"),
          formatter: (value: string) => value.slice(5)
        }
      },
      yAxis: {
        type: "value",
        name: "件",
        axisLabel: { color: token("--ink-muted") },
        splitLine: { lineStyle: { color: token("--line") } }
      },
      series: [
        {
          name: "已收到的销量记录",
          type: "line",
          showSymbol: false,
          connectNulls: false,
          data: [
            ...points.map(point => point.units),
            ...future.map(() => null)
          ],
          itemStyle: { color: token("--ink-body") }
        },
        {
          name: "条件基线预测",
          type: "line",
          showSymbol: false,
          lineStyle: { type: "dashed" },
          itemStyle: { color: token("--ink-muted") },
          data: [...points.map(() => null), ...future.map(point => point.units)]
        },
        {
          name: "误差参考下界",
          type: "line",
          showSymbol: false,
          lineStyle: { type: "dotted", opacity: 0.6 },
          itemStyle: { color: token("--ink-muted") },
          data: [...points.map(() => null), ...future.map(point => point.lower)]
        },
        {
          name: "误差参考上界",
          type: "line",
          showSymbol: false,
          lineStyle: { type: "dotted", opacity: 0.6 },
          itemStyle: { color: token("--ink-muted") },
          data: [...points.map(() => null), ...future.map(point => point.upper)]
        }
      ]
    },
    true
  );
}
watch(view, () =>
  nextTick(() => {
    draw();
    chart?.resize();
  })
);
watch(selectedSid, () => nextTick(draw));
watch([shopQuery, shopSort, shopFocus], () => {
  shopPage.value = 1;
});
watch(business, () => {
  team.value = "all";
  selectedSid.value = "";
  search.value = "";
  page.value = 1;
  void loadOverview();
});
onMounted(() => {
  void loadOverview();
  void loadCalendar();
  resize = new ResizeObserver(() => chart?.resize());
  if (chartEl.value) resize.observe(chartEl.value);
  theme = new MutationObserver(draw);
  theme.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["class", "style"]
  });
});
onActivated(() => chart?.resize());
onBeforeUnmount(() => {
  ++overviewRequest;
  ++detailRequest;
  ++calendarRequest;
  ++crossRequest;
  resize?.disconnect();
  theme?.disconnect();
  chart?.dispose();
});
</script>

<template>
  <div class="company-insights">
    <PageHeader
      title="公司经营全景"
      subtitle="看经营差异、查重复开品、安排备货"
      icon="ph/chart-line-up"
    >
      <SegmentedControl
        v-model="business"
        :options="businessOptions"
        aria-label="经营模式切换"
      />
      <el-button
        v-if="view !== 'investments'"
        class="studio-primary"
        :loading="loading"
        @click="loadOverview"
        >刷新经营数据</el-button
      >
    </PageHeader>
    <SectionCard>
      <details class="scope-filters">
        <summary>
          筛选国家、小组{{
            ["similarity", "origins", "investments"].includes(view)
              ? ""
              : "与时间"
          }}
          ·
          {{
            view === "investments"
              ? "投入费用 · 独立月份"
              : view === "similarity" || view === "origins"
                ? "店铺商品资料"
                : `近${data?.periodDays ?? days}天`
          }}
        </summary>
        <div class="filters">
          <label
            >国家 / 站点<el-select v-model="site" aria-label="国家站点"
              ><el-option label="全部可见站点" value="all" /><el-option
                v-for="code in data?.filters.sites ?? Object.keys(sites)"
                :key="code"
                :label="sites[code] ?? code"
                :value="code" /></el-select
          ></label>
          <label
            >小组<el-select v-model="team" aria-label="小组"
              ><el-option label="全部可见小组" value="all" /><el-option
                v-for="item in data?.filters.teams ?? []"
                :key="item"
                :label="item"
                :value="item" /></el-select
          ></label>
          <label v-if="!['similarity', 'origins', 'investments'].includes(view)"
            >统计窗口<el-select v-model="days" aria-label="统计窗口"
              ><el-option
                v-for="day in [7, 28, 90]"
                :key="day"
                :label="`近${day}天`"
                :value="day" /></el-select
          ></label>
          <el-button
            v-if="view !== 'investments'"
            class="studio-ghost"
            :loading="loading"
            @click="loadOverview"
            >应用筛选</el-button
          >
          <span v-if="pendingFilters && view !== 'investments'" class="note"
            >筛选有改动，应用后更新结果</span
          >
        </div>
        <p class="note">
          {{ data?.scopeLabel ?? "按当前账号店铺权限展示" }} ·
          <template v-if="view === 'investments'"
            >投入费用按国家、小组即时筛选，月份在下方独立选择</template
          >
          <template v-else-if="view === 'similarity' || view === 'origins'"
            >店铺商品资料，独立于销售统计窗口</template
          >
          <template v-else
            >统计区间 {{ data?.periodStart ?? "待读取" }} —
            {{ data?.asOf ?? "待读取" }} · 金额按当月汇率折算人民币</template
          >
        </p>
      </details>
    </SectionCard>

    <EmptyState
      v-if="error && !['similarity', 'investments'].includes(view)"
      title="经营数据读取失败"
      :description="error"
      ><el-button @click="loadOverview">重试</el-button></EmptyState
    >
    <MetricGrid v-if="data && view === 'products'">
      <MetricCard
        label="销售额 · 有记录部分"
        :value="money(data.summary.revenueCny)"
        unit="元"
        :caption="`有销售记录 ${fmt(data.summary.salesReportingShops)} / ${fmt(data.summary.shops)} 家`"
      />
      <MetricCard
        label="毛利 · 已收到记录"
        :value="money(data.summary.profitCny)"
        unit="元"
        :caption="`有毛利记录 ${fmt(data.summary.profitReportingShops)} / ${fmt(data.summary.shops)} 家；成本可能回补`"
      />
      <MetricCard
        label="公司去重产品"
        :value="fmt(data.summary.products)"
        unit="款"
        :caption="`当前在售链接 ${fmt(data.summary.offers)} 条`"
      />
      <MetricCard
        label="有在售链接的店铺"
        :value="
          fmt(
            data.summary.listedShops ??
              data.shops.filter(s => s.offers > 0).length
          )
        "
        unit="家"
        :caption="`目录 ${fmt(data.summary.shops)} 家 · 正常授权 ${fmt(data.summary.normalShops)} 家`"
      />
    </MetricGrid>
    <details
      v-if="data && view === 'shops'"
      class="coverage-note"
      style="order: 8"
    >
      <summary>
        数据覆盖：销售 {{ data.summary.salesReportingShops }} 家 · 毛利
        {{ data.summary.profitReportingShops }} 家。展开查看口径
      </summary>
      <p>
        两个来源的店铺范围可能不同，不能直接相除作为公司毛利率。统计截止日不是同步完成时间；缺记录与零销量分开显示。
      </p>
    </details>
    <SegmentedControl
      v-model="view"
      :options="options"
      aria-label="经营全景视图"
    />

    <ManagementOverview
      v-if="data && view === 'shops'"
      :data="data"
      @choose="focusShop"
      @focus="focusShops"
      @similarity="view = 'similarity'"
    />
    <InvestmentPanel
      v-if="view === 'investments'"
      :scope="{ business, site, team }"
    />
    <SimilarityPanel v-if="view === 'similarity'" :scope="appliedScope" />

    <OriginsPanel
      v-if="view === 'origins' && data"
      :scope="appliedScope"
      :site-labels="sites"
      @inspect="inspectProduct"
    />

    <details v-if="data?.matrix && view === 'shops'" class="category-breakdown">
      <summary>展开店铺品类构成 · 同义类目已归并</summary>
      <SectionCard
        title="店铺品类构成"
        subtitle="当前在售链接最多的8个展示类目，按链接数统计；中文展示名只作报表归并，不改产品原分类。"
        flush
      >
        <el-table :data="visibleShops" class="studio-table" row-key="sid">
          <el-table-column prop="name" label="店铺" width="140" fixed />
          <el-table-column
            v-for="category in data.matrix.categories"
            :key="category"
            :label="category"
            min-width="145"
            show-overflow-tooltip
          >
            <template #default="{ row }">{{
              data.matrix.cells[row.sid]?.[category] ?? 0
            }}</template>
          </el-table-column>
        </el-table>
      </SectionCard>
    </details>

    <details
      v-show="view === 'shops'"
      id="company-shop-ranking"
      class="shop-breakdown"
      :open="showShops"
      @toggle="showShops = ($event.target as HTMLDetailsElement).open"
    >
      <summary>
        展开店铺经营明细{{
          focusedSid
            ? " · " + data?.shops.find(s => s.sid === focusedSid)?.name
            : ""
        }}
      </summary>
      <SectionCard
        title="店铺经营排行"
        subtitle="先比较经营表现，再查看具体商品；默认按已收到销售额排序。"
        flush
      >
        <div class="filters inset">
          <el-button
            v-if="focusedSid"
            class="studio-ghost"
            @click="focusedSid = ''"
            >查看全部店铺</el-button
          >
          <el-input
            v-model="shopQuery"
            clearable
            placeholder="店铺 / 运营 / 小组"
            aria-label="搜索经营店铺"
          />
          <el-select v-model="shopSort" aria-label="经营排行排序"
            ><el-option label="销售额从高到低" value="revenueCny" /><el-option
              label="毛利从高到低"
              value="profitCny" /><el-option
              label="销量环比从高到低"
              value="growth" /><el-option
              label="产品数从多到少"
              value="products"
          /></el-select>
          <el-select v-model="shopFocus" aria-label="经营关注筛选"
            ><el-option label="全部店铺" value="all" /><el-option
              label="毛利为正"
              value="positive" /><el-option
              label="毛利为零"
              value="breakeven" /><el-option
              label="未收到毛利"
              value="noProfit" /><el-option
              label="毛利为负"
              value="loss" /><el-option
              label="有链接但无销售记录"
              value="nosales" /><el-option
              label="存在未绑定SKU"
              value="unbound"
          /></el-select>
        </div>
        <el-table
          v-loading="loading"
          :data="visibleShops"
          class="studio-table"
          row-key="sid"
          highlight-current-row
        >
          <el-table-column label="店铺 / 运营" min-width="210"
            ><template #default="{ row }"
              ><strong>{{ row.name }}</strong>
              <div class="note">
                {{ row.operator || "未登记运营" }} ·
                {{ sites[row.site] ?? row.site }} ·
                {{ businessLabel[row.business] }}
              </div></template
            ></el-table-column
          >
          <el-table-column label="产品 / 链接" min-width="110" align="right"
            ><template #default="{ row }"
              >{{ row.products }} / {{ row.offers }}</template
            ></el-table-column
          >
          <el-table-column label="销量 / 记录天数" min-width="150" align="right"
            ><template #default="{ row }"
              >{{ fmt(row.units) }} / {{ row.observedDays }}天</template
            ></el-table-column
          >
          <el-table-column label="销售额（元）" min-width="140" align="right"
            ><template #default="{ row }">{{
              fmt(row.revenueCny)
            }}</template></el-table-column
          >
          <el-table-column label="毛利（元）" min-width="140" align="right"
            ><template #default="{ row }">{{
              fmt(row.profitCny)
            }}</template></el-table-column
          >
          <el-table-column label="销量环比" min-width="110"
            ><template #default="{ row }"
              ><DeltaBadge
                v-if="row.growth != null"
                :value="row.growth * 100"
              /><span v-else>不可比</span></template
            ></el-table-column
          >
          <el-table-column label="货盘" width="110" fixed="right"
            ><template #default="{ row }"
              ><el-button class="studio-ghost" @click="chooseShop(row)"
                >查看货盘</el-button
              ></template
            ></el-table-column
          >
        </el-table>
        <el-pagination
          v-model:current-page="shopPage"
          :page-size="20"
          :total="rankedShops.length"
          layout="prev, pager, next, total"
        />
      </SectionCard>
    </details>

    <SectionCard
      v-show="view === 'products'"
      :title="selected ? `${selected.name} · 商品货盘` : '先选择一家店铺'"
      :subtitle="
        selected
          ? `${selected.context.hemisphere} · ${selected.context.season}；${selected.context.note}`
          : '在店铺全景点击查看货盘，或从下方选择。'
      "
      flush
    >
      <div class="filters inset">
        <label
          >当前店铺<el-select
            :model-value="selectedSid"
            filterable
            aria-label="当前店铺"
            @change="
              sid => {
                const shop = data?.shops.find(item => item.sid === sid);
                if (shop) chooseShop(shop);
              }
            "
            ><el-option
              v-for="shop in data?.shops ?? []"
              :key="shop.sid"
              :value="shop.sid"
              :label="shop.name" /></el-select
        ></label>
        <label
          >搜索商品<el-input
            v-model="search"
            placeholder="本地SKU / ASIN / 品名"
            aria-label="搜索商品"
            @keyup.enter="
              page = 1;
              loadPortfolio();
            "
        /></label>
        <el-button
          :disabled="!selectedSid"
          :loading="detailLoading"
          @click="
            page = 1;
            loadPortfolio();
          "
          >搜索货盘</el-button
        >
      </div>
      <NoticeBar v-if="detailError" tone="danger" :title="detailError" />
      <el-table
        v-if="selectedSid"
        v-loading="detailLoading"
        :data="portfolio?.products ?? []"
        class="studio-table"
        row-key="listing_id"
      >
        <el-table-column label="商品 / 链接身份" min-width="260"
          ><template #default="{ row }"
            ><div>{{ row.name }}</div>
            <div class="note">
              {{ row.local_sku || "本地SKU未绑定" }} · {{ row.asin }} ·
              {{ row.seller_sku }}
            </div>
            <el-button
              v-if="row.local_sku"
              link
              type="primary"
              @click="inspectProduct(row.local_sku)"
              >查看跨店分布</el-button
            ></template
          ></el-table-column
        >
        <el-table-column prop="category" label="品类" min-width="130" />
        <el-table-column label="近28天销量" min-width="110"
          ><template #default="{ row }">{{
            fmt(row.units28)
          }}</template></el-table-column
        >
        <el-table-column label="销售额 CNY" min-width="125"
          ><template #default="{ row }">{{
            fmt(row.revenueCny)
          }}</template></el-table-column
        >
        <el-table-column label="毛利 CNY" min-width="110"
          ><template #default="{ row }">{{
            fmt(row.profitCny)
          }}</template></el-table-column
        >
        <el-table-column label="当前FBA可售" min-width="120"
          ><template #default="{ row }">{{
            fmt(row.inventory)
          }}</template></el-table-column
        >
      </el-table>
      <el-pagination
        v-if="selectedSid"
        v-model:current-page="page"
        :page-size="50"
        :total="portfolio?.total ?? 0"
        layout="prev, pager, next, total"
        @current-change="loadPortfolio"
      />
    </SectionCard>

    <SectionCard
      v-show="view === 'calendar'"
      title="各国节日与备货倒排"
      subtitle="节日当天与准备期分别展示；提前期为可修改的情景假设。"
    >
      <div class="filters">
        <label
          >日历站点<el-select
            v-model="calendarSite"
            aria-label="日历站点"
            @change="loadCalendar"
            ><el-option
              v-for="(label, code) in sites"
              :key="code"
              :label="label"
              :value="code" /></el-select
        ></label>
        <label
          >生产 / 采购（天）<el-input-number
            v-model="productionDays"
            :min="0"
            :max="180"
            aria-label="生产采购天数"
        /></label>
        <label
          >运输（天）<el-input-number
            v-model="transitDays"
            :min="0"
            :max="180"
            aria-label="运输天数"
        /></label>
        <label
          >提前到仓（天）<el-input-number
            v-model="bufferDays"
            :min="0"
            :max="90"
            aria-label="提前到仓天数"
        /></label>
        <el-button :loading="calendarLoading" @click="updatePlanning"
          >更新备货情景</el-button
        >
      </div>
      <p v-if="calendar" class="note">
        {{ sites[calendar.site] }} · {{ calendar.context.hemisphere }} ·
        {{ calendar.context.season }}。{{ calendar.context.note }}
      </p>
      <NoticeBar v-if="calendarError" tone="danger" :title="calendarError" />
      <el-table
        v-loading="calendarLoading"
        :data="calendar?.events ?? []"
        class="studio-table"
        row-key="id"
      >
        <el-table-column prop="title" label="节点" min-width="240" />
        <el-table-column label="日期 / 季节窗口" min-width="160"
          ><template #default="{ row }"
            >{{ row.date
            }}<span v-if="row.endDate"> 至 {{ row.endDate }}</span></template
          ></el-table-column
        >
        <el-table-column prop="prepareBy" label="建议开始准备" width="130" />
        <el-table-column prop="dispatchBy" label="情景发货截止" width="130" />
        <el-table-column prop="arrivalBy" label="情景到仓截止" width="130" />
        <el-table-column
          prop="planningStatus"
          label="准备状态"
          min-width="220"
        />
        <el-table-column label="日期依据" min-width="150"
          ><template #default="{ row }"
            ><a :href="row.source" target="_blank" rel="noopener noreferrer">{{
              row.dateStatus
            }}</a></template
          ></el-table-column
        >
      </el-table>
      <ul class="notes">
        <li v-for="notice in calendar?.notices ?? []" :key="notice">
          {{ notice }}
        </li>
      </ul>
    </SectionCard>

    <SectionCard
      v-show="view === 'calendar'"
      title="节日适配候选"
      :subtitle="
        portfolio?.opportunityScope ??
        '选择店铺后，根据本页货盘与当地日历匹配。'
      "
      flush
    >
      <NoticeBar
        tone="info"
        title="当前为内容匹配与备货提醒"
        description="未训练协同过滤模型；关键词命中不代表真实增量需求。精铺和铺货分开筛选，不自动建Listing或采购。"
      />
      <el-table :data="portfolio?.opportunities ?? []" class="studio-table">
        <el-table-column prop="sku" label="本地SKU" min-width="130" />
        <el-table-column prop="name" label="商品" min-width="190" />
        <el-table-column prop="event" label="匹配节点" min-width="160" />
        <el-table-column prop="prepareBy" label="情景准备日期" width="130" />
        <el-table-column prop="status" label="当前阶段" min-width="210" />
        <el-table-column prop="risk" label="判断前需核实" min-width="260" />
      </el-table>
    </SectionCard>
    <SectionCard
      v-show="view === 'shops' || view === 'products'"
      :title="
        selected
          ? `${selected.name} · 销量与未来28天`
          : '连续有记录店铺 · 可比销量走势'
      "
      :subtitle="`公司曲线固定比较逐日有记录的 ${data?.trendCoverage?.cohortShops ?? '—'} 家店铺，当前可见 ${data?.summary.shops ?? '—'} 家；选择店铺后查看其预测。`"
    >
      <div
        ref="chartEl"
        class="trend-chart"
        role="img"
        aria-label="历史销量及条件基线预测曲线"
      />
      <NoticeBar
        v-if="selected"
        :title="
          selected.forecast.available
            ? `${selected.forecast.methodLabel}：未来28天 ${fmt(selected.forecast.predictedUnits)} 件`
            : '当前店铺暂不生成预测'
        "
        :description="
          selected.forecast.available
            ? `历史滚动回测误差 WAPE ${pct(selected.forecast.backtestWape)}。${selected.forecast.note} ${selected.forecast.intervalLabel}`
            : selected.forecast.reason
        "
      />
    </SectionCard>
    <details v-if="data && view !== 'similarity'" class="coverage-note">
      <summary>更多数据口径与可用性</summary>
      <ul class="notes">
        <li v-for="warning in data.warnings" :key="warning">{{ warning }}</li>
      </ul>
    </details>
    <el-drawer
      v-model="crossVisible"
      class="studio-drawer"
      title="同款产品跨店对照"
      size="min(850px, 96vw)"
      append-to-body
    >
      <NoticeBar v-if="crossError" tone="danger" :title="crossError" />
      <p class="note">{{ crossShop?.sku }} · {{ crossShop?.note }}</p>
      <el-table
        v-loading="crossLoading"
        :data="crossShop?.offers ?? []"
        class="studio-table"
      >
        <el-table-column prop="shop" label="店铺" min-width="130" />
        <el-table-column prop="asin" label="ASIN" min-width="130" />
        <el-table-column prop="seller_sku" label="Seller SKU" min-width="160" />
        <el-table-column label="状态" width="90"
          ><template #default="{ row }">{{
            row.status === 1 ? "在售" : "非在售"
          }}</template></el-table-column
        >
        <el-table-column label="缓存30天销量" min-width="130"
          ><template #default="{ row }">{{
            fmt(row.cachedUnits30)
          }}</template></el-table-column
        >
        <el-table-column
          prop="updatedAt"
          label="缓存更新时间"
          min-width="180"
        />
      </el-table>
      <NoticeBar
        v-if="crossShop?.truncated"
        title="超过500条链接，仅展示前500条。"
      />
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
.company-insights {
  display: grid;
  gap: 16px;
  min-width: 0;
  font-size: var(--text-base);
  color: var(--ink-body);
}
:deep(.portal-page-header) {
  margin-bottom: 0;
}
.scope-filters > summary,
.shop-breakdown > summary {
  cursor: pointer;
  color: var(--ink-body);
  font-size: var(--text-base);
  padding: 8px 0;
}
.scope-filters[open] > summary {
  margin-bottom: 12px;
}
.shop-breakdown {
  scroll-margin-top: 24px;
  min-width: 0;
}
.filters {
  display: flex;
  flex-wrap: wrap;
  align-items: end;
  gap: 12px;
}
:deep(.pph-actions) {
  flex-wrap: wrap;
  max-width: 100%;
  min-width: 0;
}
.filters label {
  display: grid;
  gap: 6px;
  min-width: 150px;
  font-size: var(--text-reading);
}
.filters :deep(.el-select) {
  width: 180px;
}
.filters :deep(.el-input) {
  min-width: 180px;
  max-width: 260px;
}
.filters label :deep(.el-input) {
  max-width: none;
}
.coverage-note,
.category-breakdown {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.7;
}
.coverage-note summary,
.category-breakdown summary {
  cursor: pointer;
  color: var(--ink-body);
  padding: 8px 2px;
}
.coverage-note p {
  margin: 8px 0;
}
.inset {
  padding: 14px;
}
.note {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  margin: 8px 0;
  overflow-wrap: anywhere;
}
.notes {
  margin: 0;
  padding: 0 0 0 20px;
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.8;
}
.trend-chart {
  height: 320px;
  width: 100%;
  min-width: 0;
}
:deep(.el-pagination) {
  padding: 14px;
  justify-content: end;
  flex-wrap: wrap;
}
:deep(.el-table) {
  font-size: var(--text-reading);
}
a {
  color: var(--ink-body);
  text-decoration: underline;
}
@media (max-width: 640px) {
  .filters label {
    flex: 1;
    min-width: 140px;
  }
  .filters :deep(.el-select),
  .filters :deep(.el-input-number) {
    width: 100%;
  }
  .trend-chart {
    height: 280px;
  }
}
</style>
