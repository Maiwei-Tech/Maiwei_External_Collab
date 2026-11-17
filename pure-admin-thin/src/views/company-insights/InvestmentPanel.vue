<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import { localProductImage } from "@/utils/imageDisplay";
import InsightChart, { type ChartFactory } from "./InsightChart.vue";
import {
  fetchInvestments,
  fetchInvestmentEntry,
  refreshInvestments,
  reviewInvestment,
  createInvestment,
  type InvestmentReport,
  type InvestmentEntry,
  type InvestmentDecision
} from "@/api/company-insights";

const props = defineProps<{
  scope: { business: string; site: string; team: string };
}>();
const today = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Shanghai",
  year: "numeric",
  month: "2-digit",
  day: "2-digit"
}).format(new Date());
const period = ref(today.slice(0, 7));
const cumulative = ref("month");
const report = ref<InvestmentReport | null>(null);
const details = ref<InvestmentReport | null>(null);
const loading = ref(false),
  refreshing = ref(false),
  detailLoading = ref(false),
  saving = ref(false);
const error = ref(""),
  detailError = ref(""),
  message = ref(""),
  saveError = ref("");
const chosenSid = ref("");
const chosenSku = ref("");
const state = ref("all"),
  page = ref(1),
  productPage = ref(1);
const linesOpen = ref(false),
  productsOpen = ref(false);
const detailRequested = ref(false);
const drawer = ref(false),
  selected = ref<InvestmentEntry | null>(null),
  uncertain = ref(false);
const manualOpen = ref(false),
  manualBusy = ref(false),
  manualError = ref("");
const manual = ref({
  requestKey: "",
  reference: "",
  amount: "",
  currency: "CNY",
  occurredOn: today
});
const draft = ref<InvestmentDecision>({
  expectedVersion: 1,
  state: "pending",
  category: "unknown",
  currency: "",
  occurredOn: today,
  allocations: [],
  paymentState: "unverified",
  paymentReference: "",
  independentExpenseConfirmed: false,
  note: ""
});
let generation = 0,
  detailGeneration = 0,
  editGeneration = 0;
const categories = [
  { value: "purchase", label: "采购" },
  { value: "freight", label: "头程" },
  { value: "advertising", label: "广告" },
  { value: "store", label: "店铺费用" }
];
const categoryNames: Record<string, string> = {
  ...Object.fromEntries(categories.map(x => [x.value, x.label])),
  unknown: "待分类"
};
const states = [
  { value: "all", label: "全部记录" },
  { value: "confirmed", label: "已确认费用" },
  { value: "pending", label: "待核实" },
  { value: "funding", label: "充值 / 资金流" },
  { value: "linked", label: "已关联去重" },
  { value: "excluded", label: "已排除" }
];
const stateNames = Object.fromEntries(states.map(x => [x.value, x.label]));
const sourceNames: Record<string, string> = {
  purchase: "采购单",
  payment: "飞书申请",
  advertising: "广告消耗",
  freight: "物流计划",
  manual: "人工补录"
};
const auditNames: Record<string, string> = {
  source_import: "采集来源",
  source_changed: "来源变化，重新核对",
  source_absent: "来源已移除",
  review: "人工核实"
};
const money = (value: unknown) =>
  value == null || value === ""
    ? "—"
    : Number(value).toLocaleString("zh-CN", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2
      });
const localTime = (value: string) =>
  new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    dateStyle: "short",
    timeStyle: "medium",
    hour12: false
  }).format(new Date(value));
const reason = (e: unknown) =>
  (e as { response?: { data?: { detail?: string } } })?.response?.data
    ?.detail || "读取或提交未收到明确结果，请核对最新状态后重试";
const params = () => ({
  ...props.scope,
  month: cumulative.value === "all" ? "all" : period.value
});
const effective = computed(() =>
  detailRequested.value ? details.value : report.value
);
const selectedShop = computed(() =>
  report.value?.shops.find(s => s.sid === chosenSid.value)
);
const ranked = computed(() =>
  (report.value?.shops ?? [])
    .filter(s => s.knownCny !== 0)
    .sort((a, b) => b.knownCny - a.knownCny)
    .slice(0, 8)
);
const colorTokens = [
  "--bi-opening-records",
  "--bi-opening-target",
  "--ink-strong",
  "--ink-muted"
];
const bars = computed<ChartFactory>(() => token => ({
  grid: { left: 64, right: 16, top: 28, bottom: 50 },
  legend: { bottom: 0, textStyle: { color: token("--ink-muted") } },
  tooltip: {
    trigger: "axis",
    renderMode: "richText",
    valueFormatter: value => `${money(value)} 元`
  },
  xAxis: {
    type: "category",
    data: ranked.value.map(s => s.name),
    axisLabel: { color: token("--ink-muted") },
    axisTick: { show: false }
  },
  yAxis: {
    type: "value",
    name: "元",
    axisLabel: { color: token("--ink-muted") },
    splitLine: { lineStyle: { color: token("--line") } }
  },
  series: categories.map((c, index) => ({
    name: c.label,
    type: "bar",
    stack: "investment",
    barMaxWidth: 44,
    itemStyle: { color: token(colorTokens[index]) || token("--ink-muted") },
    data: ranked.value.map(s => s.categories[c.value] || 0)
  }))
}));
const composition = computed<ChartFactory>(() => token => ({
  tooltip: {
    trigger: "item",
    renderMode: "richText",
    formatter: "{b}：{c} 元"
  },
  legend: { bottom: 0, textStyle: { color: token("--ink-muted") } },
  series: [
    {
      type: "pie",
      radius: ["50%", "73%"],
      center: ["50%", "43%"],
      label: { show: false },
      data: (report.value?.categories ?? []).map((c, index) => ({
        name: c.label,
        value: c.knownCny > 0 ? c.knownCny : 0,
        itemStyle: { color: token(colorTokens[index]) || token("--ink-muted") }
      }))
    }
  ]
}));
const shopGroups = computed(() => {
  const groups = new Map<string, { sid: string; name: string }[]>();
  for (const shop of report.value?.availableShops ?? []) {
    const key = shop.team || "未登记小组";
    groups.set(key, [...(groups.get(key) || []), shop]);
  }
  return [...groups].map(([name, shops]) => ({ name, shops }));
});

async function load() {
  const id = ++generation;
  ++detailGeneration;
  ++editGeneration;
  loading.value = true;
  detailRequested.value = false;
  detailLoading.value = false;
  detailError.value = "";
  report.value = null;
  details.value = null;
  error.value = "";
  chosenSid.value = "";
  chosenSku.value = "";
  drawer.value = false;
  selected.value = null;
  state.value = "all";
  page.value = productPage.value = 1;
  try {
    const result = await fetchInvestments(params());
    if (id === generation) report.value = result;
  } catch (e) {
    if (id === generation) error.value = reason(e);
  } finally {
    if (id === generation) loading.value = false;
  }
}
async function inspect(sid = chosenSid.value, sku = chosenSku.value) {
  detailRequested.value = true;
  chosenSid.value = sid;
  chosenSku.value = sku;
  const id = ++detailGeneration,
    context = generation;
  detailLoading.value = true;
  details.value = null;
  detailError.value = "";
  try {
    const result = await fetchInvestments({
      ...params(),
      sid,
      sku,
      state: state.value,
      page: page.value,
      product_page: productPage.value
    });
    if (id === detailGeneration && context === generation)
      details.value = result;
  } catch (e) {
    if (id === detailGeneration && context === generation)
      detailError.value = reason(e);
  } finally {
    if (id === detailGeneration && context === generation)
      detailLoading.value = false;
  }
}
async function choose(index: number) {
  const shop = ranked.value[index];
  if (shop) {
    page.value = productPage.value = 1;
    productsOpen.value = true;
    await inspect(shop.sid, "");
  }
}
async function collect() {
  if (!period.value || refreshing.value) return;
  const context = generation;
  refreshing.value = true;
  message.value = "";
  try {
    const result = await refreshInvestments({
      ...props.scope,
      month: period.value
    });
    if (context !== generation) return;
    message.value = result.results.some(r => r.status === "error")
      ? "部分来源读取失败，成功来源已更新，失败来源保留上次记录。"
      : "费用资料已采集，待核实记录可在下方逐项确认。";
    await load();
  } catch (e) {
    if (context === generation)
      message.value = `${reason(e)}；请刷新查看原采集结果，未自动重试。`;
  } finally {
    refreshing.value = false;
  }
}
function setDraft(item: InvestmentEntry) {
  draft.value = {
    expectedVersion: item.version,
    state: item.state as InvestmentDecision["state"],
    category: item.category as InvestmentDecision["category"],
    currency: item.currency || "",
    occurredOn: item.occurredOn,
    allocations: item.allocations.map(a => ({ ...a })),
    linkedTo: item.linkedTo,
    paymentState: item.paymentState as InvestmentDecision["paymentState"],
    paymentReference: item.paymentReference,
    independentExpenseConfirmed: false,
    note: item.note
  };
}
async function openEntry(item: InvestmentEntry) {
  const id = ++editGeneration;
  drawer.value = true;
  selected.value = null;
  saveError.value = "";
  uncertain.value = false;
  try {
    const result = await fetchInvestmentEntry(item.id);
    if (id === editGeneration && drawer.value) {
      selected.value = result;
      setDraft(result);
    }
  } catch (e) {
    if (id === editGeneration) saveError.value = reason(e);
  }
}
async function recover() {
  if (!selected.value) return;
  await openEntry(selected.value);
}
async function save() {
  if (!selected.value || saving.value || uncertain.value) return;
  const id = editGeneration,
    item = selected.value;
  saving.value = true;
  saveError.value = "";
  try {
    const result = await reviewInvestment(item.id, draft.value);
    if (id !== editGeneration) return;
    selected.value = result;
    setDraft(result);
    message.value = "费用归属已保存，操作记录已保留。";
    drawer.value = false;
    await load();
  } catch (e) {
    if (id !== editGeneration) return;
    const status = (e as { response?: { status?: number } })?.response?.status;
    uncertain.value = !status || status >= 500 || status === 409;
    saveError.value = reason(e);
  } finally {
    saving.value = false;
  }
}
function newManual() {
  manual.value = {
    requestKey: crypto.randomUUID(),
    reference: "",
    amount: "",
    currency: "CNY",
    occurredOn: today
  };
  manualError.value = "";
  manualOpen.value = true;
}
async function addManual() {
  if (manualBusy.value) return;
  manualBusy.value = true;
  manualError.value = "";
  try {
    const result = await createInvestment(manual.value);
    manualOpen.value = false;
    await load();
    await openEntry({ id: result.id } as InvestmentEntry);
  } catch (e) {
    manualError.value = `${reason(e)}；重试会沿用原单据编号，避免重复登记。`;
  } finally {
    manualBusy.value = false;
  }
}
function addAllocation() {
  draft.value.allocations.push({
    sid: selected.value?.shopHints[0] || "",
    sku: selected.value?.skuHint || "",
    amount: "",
    basis: "直接归属"
  });
}
watch(
  () =>
    JSON.stringify([
      draft.value.state,
      draft.value.category,
      draft.value.currency,
      draft.value.occurredOn,
      draft.value.allocations,
      draft.value.paymentState,
      draft.value.paymentReference,
      draft.value.linkedTo,
      draft.value.note
    ]),
  () => {
    draft.value.independentExpenseConfirmed = false;
  }
);
watch(
  () => [
    props.scope.business,
    props.scope.site,
    props.scope.team,
    period.value,
    cumulative.value
  ],
  () => {
    message.value = "";
    void load();
  },
  { immediate: true }
);
onBeforeUnmount(() => {
  ++generation;
  ++detailGeneration;
  ++editGeneration;
});
</script>

<template>
  <div class="investment-panel">
    <SectionCard
      title="投入费用"
      subtitle="先看钱投在哪些店和产品，点击图形查看费用单据"
    >
      <div class="investment-toolbar">
        <SegmentedControl
          v-model="cumulative"
          :options="[
            { label: '按月', value: 'month' },
            { label: '累计已采集', value: 'all' }
          ]"
          aria-label="投入费用统计范围"
        />
        <el-date-picker
          v-model="period"
          type="month"
          value-format="YYYY-MM"
          :clearable="false"
          aria-label="投入费用月份"
        />
        <el-button class="studio-ghost" :loading="loading" @click="load"
          >刷新显示</el-button
        >
        <template v-if="report?.canManage">
          <el-button
            class="studio-primary"
            :loading="refreshing"
            @click="collect"
            >采集所选月份费用</el-button
          >
          <el-button class="studio-ghost" @click="newManual"
            >补录费用</el-button
          >
        </template>
      </div>
      <p class="investment-note">
        {{
          report?.lastRefresh
            ? `最近采集 ${report.lastRefresh.period} · ${localTime(report.lastRefresh.at)}（北京时间）`
            : "当前范围尚无覆盖全部店铺的采集记录"
        }}
        · 金额按费用所属月汇率折算人民币
      </p>
      <p v-if="refreshing" role="status">
        正在逐项读取已有来源并保存费用快照，请勿重复点击。
      </p>
    </SectionCard>
    <NoticeBar v-if="message" :description="message" />
    <EmptyState v-if="error" title="投入费用读取失败" :description="error"
      ><el-button @click="load">重试</el-button></EmptyState
    >
    <div v-else-if="loading" class="investment-note" role="status">
      正在读取投入费用…
    </div>
    <template v-if="report">
      <MetricGrid>
        <MetricCard
          label="已确认投入 · 已知部分"
          :value="
            report.lastRefresh?.results.some(r => r.status === 'complete') ||
            report.summary.counts.confirmed
              ? money(report.summary.knownCny)
              : '—'
          "
          unit="元"
          :caption="`缺汇率 ${report.summary.unknownFx} 条；不含充值和待核实费用`"
        />
        <MetricCard
          label="待核实"
          :value="report.summary.counts.pending || 0"
          unit="条"
          clickable
          @click="
            state = 'pending';
            linesOpen = true;
            page = 1;
            inspect();
          "
          caption="审批通过不代表已付款"
        />
        <MetricCard
          label="充值 / 资金流"
          :value="report.summary.counts.funding || 0"
          unit="条"
          clickable
          @click="
            state = 'funding';
            linesOpen = true;
            page = 1;
            inspect();
          "
          caption="不与广告消耗重复计费"
        />
        <MetricCard
          v-if="
            report.canManage &&
            scope.business === 'all' &&
            scope.site === 'all' &&
            scope.team === 'all'
          "
          label="公司公共投入 · 已知部分"
          :value="money(report.summary.unallocatedCny)"
          unit="元"
          caption="尚未分配到店铺，不平均摊到每个SKU"
        />
      </MetricGrid>
      <NoticeBar
        v-if="report.summary.unknownFx"
        :description="`有 ${report.summary.unknownFx} 条已确认费用缺少币种或当月汇率；图表仅展示已知金额。`"
      />
      <NoticeBar
        v-if="report.lastRefresh?.results.some(r => r.status === 'error')"
        description="最近采集中有来源读取失败，相关金额仍是上次成功记录，请展开计算口径查看。"
      />
      <div class="investment-charts">
        <SectionCard
          title="各店投入"
          subtitle="采购、头程、广告、店铺费用堆叠展示；点击柱子看产品"
        >
          <InsightChart
            v-if="ranked.length"
            :factory="bars"
            label="各店铺已确认投入费用柱状图"
            @choose="choose"
          />
          <EmptyState
            v-else
            title="暂无可绘制的店铺投入"
            description="已采集费用需先核实归属；没有记录不代表没有投入。"
          />
          <label class="investment-select-label"
            >选择店铺查看<el-select
              v-model="chosenSid"
              clearable
              filterable
              aria-label="选择投入店铺"
              @change="
                page = productPage = 1;
                productsOpen = true;
                inspect(chosenSid, '');
              "
            >
              <el-option-group
                v-for="group in shopGroups"
                :key="group.name"
                :label="`${group.name} (${group.shops.length})`"
                ><el-option
                  v-for="s in group.shops"
                  :key="s.sid"
                  :label="s.name"
                  :value="s.sid"
              /></el-option-group> </el-select
          ></label>
        </SectionCard>
        <SectionCard
          title="投入构成"
          subtitle="圆环展示正向金额；退款和冲回在下方保留负数"
        >
          <InsightChart
            v-if="report.categories.some(c => c.knownCny > 0)"
            :factory="composition"
            label="已确认投入费用构成圆环图"
          />
          <EmptyState v-else title="暂无正向费用构成" />
          <div class="investment-legend">
            <span v-for="c in report.categories" :key="c.key"
              >{{ c.label }} {{ money(c.knownCny) }} 元</span
            >
          </div>
        </SectionCard>
      </div>
      <details
        :open="productsOpen"
        class="investment-details"
        @toggle="productsOpen = ($event.target as HTMLDetailsElement).open"
      >
        <summary>
          {{ selectedShop?.name || "当前范围" }} · 产品投入
          {{ effective?.productTotal ?? "—" }} 款
        </summary>
        <p class="investment-note">
          仅统计已明确归到产品的费用，未上架和停售产品仍保留。未分摊的店铺公共费用不冒充每款直接投入。
        </p>
        <EmptyState
          v-if="detailError"
          title="明细读取失败"
          :description="detailError"
          ><el-button @click="inspect()">重试</el-button></EmptyState
        >
        <el-table
          v-else
          v-loading="detailLoading"
          :data="effective?.products ?? []"
          class="studio-table"
          :row-key="row => `${row.sid}:${row.sku}`"
        >
          <el-table-column label="产品 / 店铺" min-width="260"
            ><template #default="{ row }"
              ><div class="investment-product">
                <img
                  v-if="row.image"
                  :src="localProductImage(row.image, true)"
                  alt="商品图"
                  loading="lazy"
                />
                <div>
                  <strong>{{ row.sku }}</strong>
                  <p>{{ row.name || row.sku }}</p>
                  <span>{{ row.shop }}</span>
                </div>
              </div></template
            ></el-table-column
          >
          <el-table-column
            v-for="c in categories"
            :key="c.value"
            :label="`${c.label}（元）`"
            min-width="120"
            align="right"
            ><template #default="{ row }">{{
              money(row.categories[c.value] ?? 0)
            }}</template></el-table-column
          >
          <el-table-column label="已知合计（元）" min-width="145" align="right"
            ><template #default="{ row }"
              ><strong>{{ money(row.knownCny) }}</strong>
              <p v-if="row.unknownFx" class="investment-note">
                另有缺汇率记录
              </p></template
            ></el-table-column
          >
          <el-table-column label="费用单据" width="100"
            ><template #default="{ row }"
              ><el-button
                text
                @click="
                  page = 1;
                  linesOpen = true;
                  inspect(row.sid, row.sku);
                "
                >查看</el-button
              ></template
            ></el-table-column
          >
        </el-table>
        <el-pagination
          v-model:current-page="productPage"
          :page-size="20"
          :total="effective?.productTotal || 0"
          layout="prev,pager,next"
          @current-change="inspect()"
        />
      </details>
      <details
        :open="linesOpen"
        class="investment-details"
        @toggle="linesOpen = ($event.target as HTMLDetailsElement).open"
      >
        <summary>
          费用记录 {{ chosenSku ? `· ${chosenSku}` : "" }} ·
          {{ effective?.total || 0 }} 条
        </summary>
        <div class="investment-toolbar">
          <el-select
            v-model="state"
            aria-label="费用记录状态"
            @change="
              page = 1;
              inspect();
            "
            ><el-option
              v-for="s in states"
              :key="s.value"
              :label="s.label"
              :value="s.value" /></el-select
          ><el-button
            text
            @click="
              chosenSku = '';
              chosenSid = '';
              page = 1;
              inspect('', '');
            "
            >查看当前范围全部记录</el-button
          >
        </div>
        <EmptyState
          v-if="detailError"
          title="费用记录读取失败"
          :description="detailError"
        />
        <el-table
          v-else
          v-loading="detailLoading"
          :data="effective?.entries || []"
          class="studio-table"
          row-key="id"
        >
          <el-table-column label="来源 / 业务单据" min-width="240"
            ><template #default="{ row }"
              ><strong>{{ sourceNames[row.sourceKind] }}</strong>
              <p>{{ row.source.reference || "跨店费用" }}</p>
              <span class="investment-note">{{
                row.source.description
              }}</span></template
            ></el-table-column
          >
          <el-table-column label="费用类型" min-width="110"
            ><template #default="{ row }">{{
              categoryNames[row.category]
            }}</template></el-table-column
          >
          <el-table-column label="原币金额" min-width="135" align="right"
            ><template #default="{ row }"
              >{{ money(row.amount ?? row.visibleAmount) }}
              {{ row.currency || "币种待核" }}</template
            ></el-table-column
          >
          <el-table-column label="状态" min-width="160"
            ><template #default="{ row }"
              ><StatusBadge
                :tone="
                  row.state === 'confirmed'
                    ? 'success'
                    : row.state === 'pending'
                      ? 'warning'
                      : 'neutral'
                "
                >{{ stateNames[row.state] }}</StatusBadge
              >
              <p class="investment-note">
                {{
                  row.paymentState === "paid" ? "已记录付款依据" : "付款未核实"
                }}
              </p></template
            ></el-table-column
          >
          <el-table-column label="核对" width="100"
            ><template #default="{ row }"
              ><el-button text @click="openEntry(row)">{{
                report.canManage ? "核实归属" : "查看"
              }}</el-button></template
            ></el-table-column
          >
        </el-table>
        <el-pagination
          v-model:current-page="page"
          :page-size="20"
          :total="effective?.total || 0"
          layout="prev,pager,next"
          @current-change="inspect()"
        />
      </details>
      <details class="investment-details">
        <summary>计算口径与来源</summary>
        <p>{{ report.basis }}</p>
        <p>
          已付清采购单仅计商品货款，不代表整单含运费；广告按毛利表原符号取反，冲回抵减。头程、软件、服务等归属待核的费用须核实后计入。投入不从已有毛利再次扣除。
        </p>
        <p>
          采集按单据建档月读取，费用按核实的发生月汇总。跨月单据请同时采集其建档月份；累计只包含已采集部分。
        </p>
        <p
          v-for="result in report.lastRefresh?.results || []"
          :key="result.kind"
        >
          {{ sourceNames[result.kind] }}：{{
            result.status === "complete" ? "采集完成" : result.error
          }}
        </p>
      </details>
    </template>
    <el-drawer
      v-model="drawer"
      class="studio-drawer"
      title="费用核实与归属"
      size="min(920px, 94vw)"
      append-to-body
      :close-on-click-modal="!saving"
      :before-close="
        done => {
          if (!saving) {
            ++editGeneration;
            done();
          }
        }
      "
    >
      <p v-if="saveError" class="investment-error" role="alert">
        {{ saveError }}
      </p>
      <el-button v-if="uncertain" @click="recover"
        >读取最新状态和修改记录后再操作</el-button
      >
      <template v-if="selected">
        <p>
          <strong
            >{{ sourceNames[selected.sourceKind] }} ·
            {{ selected.source.reference }}</strong
          >
        </p>
        <p>{{ selected.source.description }}</p>
        <p>
          原币金额 {{ money(selected.amount ?? selected.visibleAmount) }}
          {{ selected.currency || "币种未记录" }} · {{ selected.dateBasis }}
        </p>
        <NoticeBar
          v-if="selected.sourceChanged"
          description="原来源未满足计费要求或已变化，请先刷新和核对来源；不能直接确认费用。"
        />
        <form
          v-if="report?.canManage"
          class="investment-form"
          @submit.prevent="save"
        >
          <fieldset :disabled="saving || uncertain">
            <div class="investment-fields">
              <label
                >处理状态<el-select
                  v-model="draft.state"
                  aria-label="费用处理状态"
                  ><el-option
                    v-for="s in states.filter(s => s.value !== 'all')"
                    :key="s.value"
                    :label="s.label"
                    :value="s.value" /></el-select
              ></label>
              <label
                >费用类型<el-select
                  v-model="draft.category"
                  aria-label="费用类型"
                  ><el-option label="待分类" value="unknown" /><el-option
                    v-for="c in categories"
                    :key="c.value"
                    :label="c.label"
                    :value="c.value" /></el-select
              ></label>
              <label
                >币种<el-input
                  v-model="draft.currency"
                  :disabled="Boolean(selected.currency)"
                  maxlength="8"
                  placeholder="例如 CNY"
                  aria-label="费用币种"
              /></label>
              <label
                >费用发生日<el-date-picker
                  v-model="draft.occurredOn"
                  type="date"
                  value-format="YYYY-MM-DD"
                  :clearable="false"
                  aria-label="费用发生日期"
              /></label>
              <label
                >付款核实<el-select
                  v-model="draft.paymentState"
                  aria-label="付款核实状态"
                  ><el-option label="付款未核实" value="unverified" /><el-option
                    label="已核实付款"
                    value="paid" /></el-select
              ></label>
              <label
                >付款凭证 / 对账编号<el-input
                  v-model="draft.paymentReference"
                  maxlength="160"
                  aria-label="付款凭证编号"
              /></label>
            </div>
            <label v-if="draft.state === 'linked'"
              >关联的已确认费用编号<el-input
                v-model="draft.linkedTo"
                placeholder="填写已确认费用详情中的费用编号"
                aria-label="去重关联编号"
            /></label>
            <p>费用编号：{{ selected.id }}</p>
            <div class="investment-toolbar">
              <strong>分配到店铺 / 产品</strong
              ><el-button
                :disabled="draft.allocations.length >= 50"
                @click="addAllocation"
                >增加一行</el-button
              >
            </div>
            <p class="investment-note">
              SKU留空表示店铺公共费用；合计不能超过原单，剩余保留公司公共投入。分摊依据由你填写，不自动均分。
            </p>
            <div
              v-for="(allocation, index) in draft.allocations"
              :key="index"
              class="investment-allocation"
            >
              <label
                >店铺<el-select
                  v-model="allocation.sid"
                  filterable
                  aria-label="分摊店铺"
                  ><el-option-group
                    v-for="group in shopGroups"
                    :key="group.name"
                    :label="`${group.name} (${group.shops.length})`"
                    ><el-option
                      v-for="s in group.shops"
                      :key="s.sid"
                      :label="s.name"
                      :value="s.sid" /></el-option-group></el-select
              ></label>
              <label
                >SKU<el-input
                  v-model="allocation.sku"
                  maxlength="160"
                  placeholder="可留空"
                  aria-label="分摊SKU"
              /></label>
              <label
                >原币金额<el-input
                  v-model="allocation.amount"
                  inputmode="decimal"
                  aria-label="分摊金额"
              /></label>
              <label
                >分摊依据<el-input
                  v-model="allocation.basis"
                  maxlength="120"
                  aria-label="分摊依据"
              /></label>
              <el-button text @click="draft.allocations.splice(index, 1)"
                >移除</el-button
              >
            </div>
            <label
              >核对备注<el-input
                v-model="draft.note"
                type="textarea"
                maxlength="500"
                :rows="2"
                aria-label="费用核对备注"
            /></label>
            <el-checkbox
              v-if="draft.state === 'confirmed'"
              v-model="draft.independentExpenseConfirmed"
              >已核实费用及归属，确认未与采购、广告或其他单据重复计费</el-checkbox
            >
          </fieldset>
        </form>
        <div v-else>
          <p v-for="a in selected.allocations" :key="`${a.sid}:${a.sku}`">
            {{ report?.availableShops.find(s => s.sid === a.sid)?.name }} ·
            {{ a.sku || "店铺公共费用" }} · {{ money(a.amount) }}
            {{ selected.currency }} · {{ a.basis }}
          </p>
        </div>
        <details v-if="selected.audit?.length" class="investment-details">
          <summary>修改记录 · 最近30笔</summary>
          <div
            v-for="event in selected.audit"
            :key="event.at + event.event"
            class="investment-audit"
          >
            <p>
              {{ localTime(event.at) }}（北京时间） · 操作账号
              {{ event.actorUid }} ·
              {{ auditNames[event.event] || event.event }}
            </p>
            <p>
              状态 {{ stateNames[String(event.before.state)] || "新记录" }} →
              {{ stateNames[String(event.after.state)] }}；类型
              {{ categoryNames[String(event.after.category)] }}；金额
              {{ money(event.after.amount) }} {{ event.after.currency }}
            </p>
          </div>
        </details>
      </template>
      <template #footer
        ><el-button
          class="studio-ghost"
          :disabled="saving"
          @click="
            drawer = false;
            ++editGeneration;
          "
          >关闭</el-button
        ><el-button
          v-if="report?.canManage && selected"
          class="studio-primary"
          :loading="saving"
          :disabled="
            uncertain ||
            (draft.state === 'confirmed' && !draft.independentExpenseConfirmed)
          "
          @click="save"
          >保存核实与归属</el-button
        ></template
      >
    </el-drawer>
    <el-dialog
      v-model="manualOpen"
      title="补录真实费用单据"
      width="min(580px,94vw)"
      :close-on-click-modal="!manualBusy"
      :close-on-press-escape="!manualBusy"
      :show-close="!manualBusy"
    >
      <p class="investment-note">
        仅登记费用，不会付款、创建采购或修改原始系统。相同单据与币种不重复登记。
      </p>
      <p v-if="manualError" class="investment-error" role="alert">
        {{ manualError }}
      </p>
      <form class="investment-form" @submit.prevent="addManual">
        <fieldset :disabled="manualBusy">
          <label
            >单据号 / 行号<el-input
              v-model="manual.reference"
              maxlength="160"
              aria-label="补录单据编号" /></label
          ><label
            >原币金额<el-input
              v-model="manual.amount"
              inputmode="decimal"
              aria-label="补录金额" /></label
          ><label
            >币种<el-input
              v-model="manual.currency"
              maxlength="8"
              aria-label="补录币种" /></label
          ><label
            >费用发生日<el-date-picker
              v-model="manual.occurredOn"
              type="date"
              value-format="YYYY-MM-DD"
              :clearable="false"
              aria-label="补录发生日期"
          /></label>
        </fieldset>
      </form>
      <template #footer
        ><el-button :disabled="manualBusy" @click="manualOpen = false"
          >取消</el-button
        ><el-button
          class="studio-primary"
          :loading="manualBusy"
          @click="addManual"
          >登记并核实归属</el-button
        ></template
      >
    </el-dialog>
  </div>
</template>

<style scoped>
.investment-panel {
  display: grid;
  gap: 20px;
  min-width: 0;
}
.investment-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
}
.investment-note {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  margin-block: 10px;
  overflow-wrap: anywhere;
}
.investment-error {
  color: var(--danger-ink);
  font-size: var(--text-reading);
  overflow-wrap: anywhere;
}
.investment-charts {
  display: grid;
  grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr);
  gap: 20px;
}
.investment-select-label {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  font-size: var(--text-reading);
}
.investment-select-label .el-select {
  max-width: 280px;
  flex: 1;
  min-width: 160px;
}
.investment-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}
.investment-details {
  border-top: 1px solid var(--line);
  padding-block: 16px;
  min-width: 0;
  overflow-wrap: anywhere;
  font-size: var(--text-reading);
}
.investment-details summary {
  cursor: pointer;
  color: var(--ink-strong);
  font-weight: 600;
}
.investment-details > * + * {
  margin-top: 14px;
}
.investment-product {
  display: flex;
  gap: 12px;
  align-items: center;
  font-size: var(--text-reading);
}
.investment-product img {
  width: 56px;
  height: 56px;
  object-fit: contain;
  border-radius: var(--radius-control);
}
.investment-product p {
  margin: 4px 0;
}
.investment-product span {
  color: var(--ink-muted);
}
.investment-form {
  display: grid;
  gap: 16px;
  font-size: var(--text-reading);
}
.investment-form fieldset {
  border: 0;
  padding: 0;
  margin: 0;
  display: grid;
  gap: 16px;
  min-width: 0;
}
.investment-form label,
.investment-fields label,
.investment-allocation label {
  display: grid;
  gap: 8px;
  min-width: 0;
}
.investment-fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}
.investment-allocation {
  display: grid;
  grid-template-columns: 1.2fr 1fr 1fr 1.2fr auto;
  gap: 10px;
  align-items: end;
  border-bottom: 1px solid var(--line);
  padding-bottom: 12px;
}
.investment-form :deep(.el-date-editor),
.investment-form :deep(.el-select) {
  width: 100%;
  min-width: 0;
}
.investment-audit {
  border-top: 1px solid var(--line);
  padding-block: 10px;
  color: var(--ink-muted);
}
.investment-form :deep(.el-checkbox) {
  height: auto;
  white-space: normal;
}
.investment-form :deep(.el-checkbox__label) {
  white-space: normal;
  overflow-wrap: anywhere;
}
@media (max-width: 850px) {
  .investment-charts {
    grid-template-columns: minmax(0, 1fr);
  }
  .investment-allocation {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 560px) {
  .investment-fields {
    grid-template-columns: minmax(0, 1fr);
  }
  .investment-toolbar > * {
    max-width: 100%;
  }
  .investment-allocation {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
