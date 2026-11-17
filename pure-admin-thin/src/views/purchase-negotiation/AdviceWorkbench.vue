<script setup lang="ts">
import PriceInput from "./PriceInput.vue";
import {
  businessNumber,
  businessNumberCell
} from "../../utils/business-number.mjs";
import { saveDownload } from "@/utils/received-download";
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import dayjs from "dayjs";
import { useWindowSize } from "@vueuse/core";
import SectionCard from "@/components/portal/SectionCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import StepList, { type StepItem } from "@/components/portal/StepList.vue";
import { useUserStoreHook } from "@/store/modules/user";
import ScopeFilters from "./ScopeFilters.vue";
import NegotiationMemo from "./NegotiationMemo.vue";
import StrategyOverview from "./StrategyOverview.vue";
import DecisionSummary from "./DecisionSummary.vue";
import ProductThumbnail from "./ProductThumbnail.vue";
import SkuTrendCharts from "./SkuTrendCharts.vue";
import {
  adviceSettings,
  saveAdviceSettings,
  adviceRuns,
  createAdvice,
  adviceRun,
  resumeAdvice,
  adviceReport,
  adviceDetail,
  adviceFeedback,
  adviceExport,
  type AdviceSettings,
  type AdviceRun,
  type AdviceItem,
  type AdviceSort,
  type AdviceWarehouse,
  type AdviceReport
} from "@/api/purchase-negotiation";
const props = defineProps<{ initialQuery: Record<string, string | number> }>();
const { width: viewportWidth, height: viewportHeight } = useWindowSize();
const emit = defineEmits<{ focusList: [value: boolean] }>();
const listFocused = ref(false);
const showListFilters = ref(false);
const showBatchInfo = ref(false);
async function toggleBatchInfo() {
  if (listFocused.value) {
    await toggleListFocus();
    showBatchInfo.value = true;
    return;
  }
  showBatchInfo.value = !showBatchInfo.value;
}
const listDetail = ref("brief");
const trendItem = ref<AdviceItem>();
const trendOpen = ref(false);
function openTrends(item: AdviceItem) {
  trendItem.value = item;
  trendOpen.value = true;
}
const listSurface = ref<InstanceType<typeof SectionCard>>();
const wideTrends = computed(() => viewportWidth.value >= 1440);
const trendColumnWidth = computed(() => (wideTrends.value ? 560 : 300));
const tableHeight = computed(() => Math.max(480, viewportHeight.value - 128));
async function toggleListFocus() {
  listFocused.value = !listFocused.value;
  showListFilters.value = false;
  emit("focusList", listFocused.value);
  await nextTick();
  listSurface.value?.$el?.scrollIntoView({ block: "start" });
}
const compactList = computed(() => viewportWidth.value <= 800);
const range = ref<string[]>(
  typeof props.initialQuery.start === "string" &&
    typeof props.initialQuery.end === "string"
    ? [props.initialQuery.start, props.initialQuery.end]
    : []
);
const basis = ref(
  props.initialQuery.date_basis === "create_time" ? "create_time" : "order_time"
);
const keyword = ref(String(props.initialQuery.keyword || ""));
const group = ref(String(props.initialQuery.group || "all"));
const viewWarehouses = [
  { label: "精铺", value: "jingpu" },
  { label: "铺货", value: "puhuo" },
  { label: "澳洲铺货", value: "australia" },
  { label: "希音", value: "shein" }
] as const;
const warehouses = [{ label: "四仓全部", value: "all" }, ...viewWarehouses];
const viewGroup = ref<AdviceWarehouse>(
  viewWarehouses.find(w => w.value === props.initialQuery.group)?.value ||
    "jingpu"
);
const viewWarehouseName = computed(
  () => viewWarehouses.find(w => w.value === viewGroup.value)?.label || "精铺"
);
const viewWarehouseOptions = computed(() =>
  viewWarehouses.map(w => ({
    ...w,
    count: data.value?.group_counts?.[w.value] || 0
  }))
);
const config = ref<AdviceSettings>();
const aiLimit = ref(5);
const exactSku = ref(String(props.initialQuery.sku || ""));
const exactCurrency = ref(String(props.initialQuery.currency || ""));
const run = ref<AdviceRun>();
const booting = ref(true);
const showGeneration = ref(!!props.initialQuery.sku);
const data = ref<AdviceReport>();
const history = ref<AdviceRun[]>([]);
const defaultRun = ref<AdviceRun>();
const historyTotal = ref(0);
const historyPage = ref(1);
const historyOpen = ref(false);
const reportKeyword = ref("");
const strategy = ref("");
const sortOrder = ref<AdviceSort>("priority");
const sortOptions = [
  { label: "议价优先", value: "priority" },
  { label: "Top升序", value: "top_asc" },
  { label: "Top降序", value: "top_desc" },
  { label: "采购增量优先", value: "volume_delta" },
  { label: "采购增幅优先", value: "volume_growth" }
] as const;
const page = ref(1);
const loading = ref(false);
const creating = ref(false);
const downloading = ref(false);
const error = ref("");
const drawer = ref(false);
const detailLoading = ref(false);
const selected = ref<AdviceItem>();
const feedbackHistory = ref<AdviceItem["feedback"][]>([]);
const feedbackStatus = ref("negotiating");
const feedbackNote = ref("");
const feedbackPrice = ref<number>();
const feedbackUntil = ref("");
const saving = ref(false);
const settingsOpen = ref(false);
const draft = ref<AdviceSettings>();
const configSaving = ref(false);
const isAdmin = computed(() => useUserStoreHook().roles.includes("admin"));
const active = computed(
  () => run.value && ["queued", "running"].includes(run.value.status)
);
const ready = computed(
  () => !!data.value && data.value.run.id === run.value?.id
);
let alive = true;
let timer: ReturnType<typeof setTimeout> | undefined;
let version = 0;
let detailVersion = 0;
const filters = computed(() => ({
  start: range.value[0],
  end: range.value[1],
  date_basis: basis.value,
  group: group.value,
  keyword: keyword.value
}));
const phaseOrder = ["queued", "sources", "strategies", "ai", "done"];
const steps = computed<StepItem[]>(() =>
  ["采购事实", "策略计算", "AI综合", "保存结果"].map((title, index) => {
    const phase = run.value?.phase || "queued";
    const at = phaseOrder.indexOf(phase);
    const target = index + 1;
    let status: StepItem["status"] =
      phase === "done"
        ? "done"
        : phase === "error"
          ? index === 0
            ? "fail"
            : "wait"
          : at > target
            ? "done"
            : at === target
              ? "run"
              : "wait";
    if (index === 2 && run.value && phase === "done") {
      if (
        !run.value.model.enabled ||
        !run.value.model.configured ||
        run.value.request.ai_limit === 0
      )
        status = "skip";
      else if (run.value.ai_failed) status = "unknown";
    }
    return {
      key: String(index),
      title,
      status,
      desc:
        index === 2 && run.value
          ? `通过 ${run.value.ai_done} · 缓存复用 ${run.value.ai_cached} · 待核 ${run.value.ai_failed}`
          : undefined
    };
  })
);
function num(value: number | string | null | undefined) {
  return value == null
    ? "—"
    : typeof value === "number"
      ? businessNumber(value)
      : value;
}
function timeLabel(value?: string) {
  return value ? dayjs(value).format("YYYY-MM-DD HH:mm:ss") : "无记录";
}
function resetRange() {
  const end = dayjs();
  range.value = [
    end.subtract(89, "day").format("YYYY-MM-DD"),
    end.format("YYYY-MM-DD")
  ];
}
function message(e: any) {
  return typeof e?.response?.data?.detail === "string"
    ? e.response.data.detail
    : "方案读取或保存失败，请稍后重试";
}
function runStatus(r: AdviceRun) {
  return (
    (
      {
        queued: "等待取数",
        running: "生成中",
        interrupted: "已中断，可继续",
        ready: "已完成",
        partial: "基础已完成，AI部分待核",
        error: "取数或保存失败"
      } as Record<string, string>
    )[r.status] || r.status
  );
}
function aiStatus(item: AdviceItem) {
  return item.ai_plan?.negotiation
    ? "AI已通过"
    : item.ai_plan
      ? "旧版AI摘要"
      : (
          {
            calling: "AI分析中",
            limited: "预算/调用受限",
            failed: "AI待核",
            base: "基础策略"
          } as Record<string, string>
        )[item.ai_status] || "基础策略";
}
function feedbackLabel(status?: string) {
  return (
    (
      {
        adopted: "已采纳",
        not_applicable: "暂不适用",
        negotiating: "议价中",
        quoted: "已获报价",
        purchased: "已采购，待复盘"
      } as Record<string, string>
    )[status || ""] || "暂无反馈"
  );
}
function metric(key: string, item = selected.value) {
  const m = item?.metrics[key];
  return m ? `${num(m.value)}${m.value == null ? "" : m.unit}` : "—";
}
function safeLink(value?: string) {
  try {
    const u = new URL(value || "");
    return u.protocol === "https:" && u.hostname === "ocn8fa9lymm6.feishu.cn"
      ? u.href
      : undefined;
  } catch {
    return undefined;
  }
}
async function loadHistory() {
  const res = await adviceRuns(historyPage.value);
  if (!alive) return;
  history.value = res.items;
  defaultRun.value = res.default_run || undefined;
  historyTotal.value = res.total;
}
async function loadReport() {
  if (!run.value?.count) return;
  const id = run.value.id;
  const turn = ++version;
  loading.value = true;
  try {
    const res = await adviceReport(id, {
      keyword: reportKeyword.value,
      strategy: strategy.value,
      sort: sortOrder.value,
      group: viewGroup.value,
      page: page.value
    });
    if (turn !== version || id !== run.value?.id || !alive) return;
    data.value = res;
    error.value = "";
  } catch (e) {
    if (turn === version) {
      error.value = message(e);
      if (data.value?.group && data.value.group !== "all")
        viewGroup.value = data.value.group;
    }
  } finally {
    if (turn === version) loading.value = false;
  }
}
async function poll() {
  if (timer) clearTimeout(timer);
  if (!run.value || !alive) return;
  const id = run.value.id;
  try {
    const r = await adviceRun(id);
    if (id !== run.value?.id || !alive) return;
    const changed =
      r.ai_done !== run.value.ai_done ||
      r.status !== run.value.status ||
      r.count !== run.value.count;
    run.value = r;
    if ((!data.value || changed) && r.count) await loadReport();
    if (!active.value) await loadHistory();
  } catch (e) {
    error.value = message(e);
  }
  if (alive && active.value) {
    if (timer) clearTimeout(timer);
    timer = setTimeout(poll, 3000);
  }
}
async function choose(r: AdviceRun) {
  if (timer) clearTimeout(timer);
  ++version;
  ++detailVersion;
  drawer.value = false;
  selected.value = undefined;
  run.value = r;
  data.value = undefined;
  const ownWarehouse = viewWarehouses.find(w => w.value === r.request.group);
  if (ownWarehouse) viewGroup.value = ownWarehouse.value;
  page.value = 1;
  historyOpen.value = false;
  reportKeyword.value = "";
  strategy.value = "";
  error.value = "";
  if (r.count) await loadReport();
  if (r.id === run.value?.id && active.value) void poll();
}
async function generate(reset = false, single?: AdviceItem) {
  listFocused.value = false;
  emit("focusList", false);
  if (creating.value) return;
  creating.value = true;
  error.value = "";
  const request: Record<string, unknown> = {
    date_basis: basis.value,
    group: group.value,
    keyword: keyword.value,
    candidate_scope: "top",
    ai_limit: aiLimit.value
  };
  if (!reset && range.value.length === 2)
    [request.start, request.end] = range.value;
  if (exactSku.value) request.sku = exactSku.value;
  if (exactCurrency.value) request.currency = exactCurrency.value;
  if (single) {
    Object.assign(request, {
      start: data.value?.scope.start,
      end: data.value?.scope.end,
      date_basis: data.value?.scope.date_basis || basis.value,
      sku: single.sku,
      currency: single.currency,
      group: single.group,
      keyword: "",
      ai_limit: 1
    });
  }
  try {
    const r = await createAdvice(request);
    if (!alive) return;
    range.value = [String(r.request.start), String(r.request.end)];
    await choose(r);
    await loadHistory();
    ElMessage.success("分析批次已登记，可离开页面，稍后查看结果");
  } catch (e) {
    error.value = message(e);
  } finally {
    creating.value = false;
  }
}
async function resume() {
  if (!run.value) return;
  try {
    run.value = await resumeAdvice(run.value.id);
    void poll();
  } catch (e) {
    error.value = message(e);
  }
}
async function openItem(item: AdviceItem) {
  if (!run.value) return;
  const id = ++detailVersion;
  const runId = run.value.id;
  drawer.value = true;
  selected.value = undefined;
  detailLoading.value = true;
  feedbackNote.value = "";
  feedbackPrice.value = undefined;
  feedbackUntil.value = "";
  try {
    const d = await adviceDetail(runId, item.id);
    if (id !== detailVersion || runId !== run.value?.id) return;
    selected.value = d.item;
    feedbackHistory.value = d.feedback_history;
    feedbackStatus.value = d.item.feedback.status || "negotiating";
  } catch (e) {
    ElMessage.error(message(e));
  } finally {
    if (id === detailVersion) detailLoading.value = false;
  }
}
async function recordFeedback() {
  if (!run.value || !selected.value || !feedbackNote.value.trim()) return;
  saving.value = true;
  const runId = run.value.id;
  const item = selected.value;
  try {
    await adviceFeedback(runId, item.id, {
      status: feedbackStatus.value,
      note: feedbackNote.value,
      quoted_price: feedbackPrice.value || null,
      valid_until: feedbackUntil.value || null
    });
    if (run.value?.id === runId && selected.value?.id === item.id) {
      await openItem(item);
      await loadReport();
    }
    ElMessage.success("议价反馈已保存");
  } catch (e) {
    ElMessage.error(message(e));
  } finally {
    saving.value = false;
  }
}
async function download() {
  if (!run.value || downloading.value) return;
  downloading.value = true;
  try {
    const blob = await adviceExport(
      run.value.id,
      sortOrder.value,
      viewGroup.value
    );
    await saveDownload(
      blob,
      `${viewWarehouseName.value}_采购议价方案_${run.value.id.slice(0, 8)}.xlsx`
    );
  } catch (e) {
    ElMessage.error(message(e));
  } finally {
    downloading.value = false;
  }
}
async function saveSettings() {
  if (!draft.value) return;
  configSaving.value = true;
  const keys = ["ai_enabled", "ai_limit", "daily_call_cap"] as const;
  const payload = Object.fromEntries(keys.map(k => [k, draft.value![k]]));
  try {
    config.value = await saveAdviceSettings(payload);
    settingsOpen.value = false;
    ElMessage.success("生成设置已保存");
  } catch (e) {
    ElMessage.error(message(e));
  } finally {
    configSaving.value = false;
  }
}
onMounted(async () => {
  try {
    config.value = await adviceSettings();
    aiLimit.value = config.value.ai_limit;
    await loadHistory();
    if (
      history.value.length &&
      !exactSku.value &&
      !historyOpen.value &&
      !run.value
    ) {
      const latest =
        defaultRun.value ||
        history.value.find(
          r => r.request.candidate_scope === "top" && !r.request.sku
        ) ||
        history.value.find(r => r.request.candidate_scope === "top");
      if (latest) await choose(latest);
    }
  } catch (e) {
    error.value = message(e);
  } finally {
    booting.value = false;
  }
});
onBeforeUnmount(() => {
  alive = false;
  ++version;
  ++detailVersion;
  if (timer) clearTimeout(timer);
});
function focus(query: Record<string, string | number>) {
  listFocused.value = false;
  emit("focusList", false);
  showGeneration.value = true;
  if (query.start && query.end)
    range.value = [String(query.start), String(query.end)];
  basis.value =
    query.date_basis === "create_time" ? "create_time" : "order_time";
  group.value = String(query.group || "all");
  keyword.value = String(query.keyword || "");
  exactSku.value = String(query.sku || "");
  exactCurrency.value = String(query.currency || "");
}
defineExpose({ filters, downloading, ready, download, focus });
</script>
<template>
  <div class="advice-workbench" :class="{ 'is-list-focused': listFocused }">
    <p
      v-if="
        config?.auto_refresh &&
        (showBatchInfo ||
          listDetail === 'full' ||
          ['running', 'error'].includes(config.auto_refresh.status))
      "
      class="hint"
      role="status"
    >
      {{ config.auto_refresh.schedule }} · 北京时间 · 最近三个完整月
      <template v-if="config.auto_refresh.last_success_at">
        · 最近更新 {{ timeLabel(config.auto_refresh.last_success_at) }}
      </template>
      <template v-if="config.auto_refresh.status === 'running'">
        · 后台更新中，当前保留上次成功方案
      </template>
      <template v-else-if="config.auto_refresh.status === 'error'">
        · 更新失败，保留旧方案；重试时间
        {{ timeLabel(config.auto_refresh.retry_after || undefined) }}
      </template>
    </p>
    <div v-if="booting" class="hint" role="status">正在加载已保存议价方案…</div>
    <div
      v-else-if="
        showBatchInfo || showGeneration || !run || listDetail === 'full'
      "
      class="saved-plan-tools"
    >
      <span v-if="run" class="hint"
        >当前方案 {{ run.request.start }} 至 {{ run.request.end }} ·
        {{
          run.request.date_basis === "create_time"
            ? "按创建时间"
            : "按实际下单时间"
        }}
        · {{ timeLabel(run.created_at) }} · {{ runStatus(run) }}</span
      >
      <span v-else class="hint">暂无已保存方案，可设置范围后生成。</span>
      <div class="saved-plan-actions">
        <el-button
          :aria-expanded="showGeneration"
          @click="showGeneration = !showGeneration"
          >{{ showGeneration ? "收起生成面板" : "生成/更新方案" }}</el-button
        ><el-button
          @click="
            historyOpen = true;
            loadHistory();
          "
          >历史批次</el-button
        >
      </div>
    </div>
    <ScopeFilters
      v-show="showGeneration || (!booting && !run)"
      v-model:range="range"
      v-model:basis="basis"
      v-model:keyword="keyword"
      title="方案生成范围"
      placeholder="在Top榜内搜索SKU、品名或供应商"
      :loading="creating"
      :start="range[0]"
      :end="range[1]"
      :watermark="data?.source.purchase_watermark"
      hide-query
      @reset="resetRange"
      ><SegmentedControl
        v-model="group"
        :options="warehouses"
        aria-label="方案仓库范围"
    /></ScopeFilters>
    <SectionCard
      v-show="showGeneration || (!booting && !run)"
      title="动态生成议价方案"
      subtitle="仅分析首页各仓Top榜；精铺Top100，铺货/澳洲铺货/希音各Top50"
    >
      <div class="generation-controls">
        <label
          >指定SKU（选填）<el-input
            v-model="exactSku"
            placeholder="留空分析该范围Top榜"
            aria-label="方案指定SKU"
            clearable
        /></label>
        <label
          >币种（选填）<el-input
            v-model="exactCurrency"
            placeholder="例如 CNY"
            aria-label="方案指定币种"
            clearable
        /></label>
        <label
          >本次AI分析数量<el-input-number
            v-model="aiLimit"
            :min="0"
            :max="50"
            controls-position="right"
            aria-label="本次AI分析数量"
        /></label>
        <el-button type="primary" :loading="creating" @click="generate()"
          >生成当前范围方案</el-button
        >
        <el-button
          v-if="isAdmin"
          @click="
            draft = config ? { ...config } : undefined;
            settingsOpen = true;
          "
          >生成设置</el-button
        >
      </div>
      <p class="hint">
        先按采购量确定各仓Top，再应用关键词或指定SKU筛选，不将榜外商品补入。Top商品均有基础策略，AI按本次数量优先分析；填写0只生成基础策略。{{
          config?.ai.configured
            ? "AI服务已配置。"
            : "AI服务尚未配置，仍可生成基础策略。"
        }}
      </p>
    </SectionCard>
    <el-alert
      v-if="error"
      :title="error"
      type="error"
      :closable="false"
      show-icon
    />
    <SectionCard
      v-if="
        run &&
        (showGeneration ||
          active ||
          ['partial', 'error', 'interrupted'].includes(run.status))
      "
      title="已保存批次与生成状态"
      :subtitle="`${timeLabel(run.created_at)} · ${runStatus(run)}`"
    >
      <template #extra
        ><el-button
          v-if="
            ['partial', 'error', 'interrupted', 'queued'].includes(run.status)
          "
          @click="resume"
          >继续未完成分析</el-button
        ><el-button @click="poll">刷新进度</el-button></template
      >
      <StepList :steps="steps" />
      <p class="run-message" role="status">{{ run.message }}</p>
      <p class="hint">
        范围 {{ run.request.start }} 至 {{ run.request.end }} ·
        {{
          run.request.date_basis === "create_time"
            ? "按创建时间选单"
            : "按下单时间选单"
        }}
        · {{ warehouses.find(w => w.value === run!.request.group)?.label }} ·
        {{
          run.request.sku || "各仓Top榜商品"
        }}；当前上方输入仅在新建批次后生效。
      </p>
    </SectionCard>
    <template v-if="data && run">
      <MetricGrid v-if="listDetail === 'full'" v-loading="loading" plain
        ><MetricCard
          :label="`${viewWarehouseName}Top方案数`"
          :value="data.all_count"
          caption="当前查看仓库" /><MetricCard
          label="AI已通过"
          :value="data.ai_done"
          caption="当前仓库已通过" /><MetricCard
          label="AI待核或受限"
          :value="data.ai_failed"
          caption="基础策略与证据仍保留"
      /></MetricGrid>
      <SectionCard
        ref="listSurface"
        title="Top议价方案"
        class="advice-plan-surface"
        :subtitle="`${run.request.start} 至 ${run.request.end} · ${viewWarehouseName} ${data.all_count}项`"
        flush
      >
        <template #extra>
          <el-button :aria-expanded="showBatchInfo" @click="toggleBatchInfo"
            >批次与更新</el-button
          >
          <el-button
            :aria-expanded="showListFilters"
            @click="showListFilters = !showListFilters"
            >{{
              reportKeyword || strategy
                ? "筛选与排序 · 已筛选"
                : sortOrder !== "priority"
                  ? `排序：${sortOptions.find(o => o.value === sortOrder)?.label}`
                  : "筛选与排序"
            }}</el-button
          >
          <el-button :aria-pressed="listFocused" @click="toggleListFocus">{{
            listFocused ? "恢复页面" : "放大列表"
          }}</el-button>
          <el-button :disabled="!ready" :loading="downloading" @click="download"
            >下载当前仓方案与依据</el-button
          ></template
        >
        <div v-show="!listFocused || showListFilters" class="plan-query">
          <div class="warehouse-tools">
            <span>查看仓库</span>
            <SegmentedControl
              v-model="viewGroup"
              :options="viewWarehouseOptions"
              aria-label="议价方案查看仓库"
              @update:model-value="
                page = 1;
                strategy = '';
                loadReport();
              "
            />
            <SegmentedControl
              v-model="listDetail"
              :options="[
                { label: '精简', value: 'brief' },
                { label: '完整', value: 'full' }
              ]"
              aria-label="方案展示密度"
            />
          </div>
          <div v-show="showListFilters" class="table-tools">
            <el-input
              v-model="reportKeyword"
              placeholder="在本批次搜索SKU、品名或供应商"
              aria-label="搜索本批次方案"
              clearable
              @keyup.enter="
                page = 1;
                loadReport();
              "
            /><el-select
              v-model="strategy"
              placeholder="全部策略"
              clearable
              aria-label="议价策略筛选"
              @change="
                page = 1;
                loadReport();
              "
              ><el-option
                v-for="(count, code) in data.strategy_counts"
                :key="code"
                :value="code"
                :label="`${({ volume_growth: '采购增长议价', volume_new: '新增或恢复采购', tier: '累计量与阶梯报价', portfolio: '整体商务谈判', quality: '质量售后', delivery: '交付条件', backup: '开发备选', freight: '订单与运费', outlier: '低价核查', increase: '涨价核查', protect: '价格保护', quote: '档案报价', trial: '试单询价', review: '条件核对' } as Record<string, string>)[code] || code}（${count}）`" /></el-select
            ><el-button
              @click="
                page = 1;
                loadReport();
              "
              >查询方案</el-button
            >
          </div>
          <div v-show="showListFilters" class="sort-tools">
            <span>排序</span>
            <SegmentedControl
              v-model="sortOrder"
              :options="sortOptions"
              aria-label="议价方案排序"
              @update:model-value="
                page = 1;
                loadReport();
              "
            />
            <span class="hint"
              >完整月对比 · 零基数不算增幅 · 无趋势批次排后</span
            >
          </div>
        </div>
        <el-table
          v-if="!compactList"
          v-loading="loading"
          :data="data.items"
          class="studio-table advice-strategy-table"
          :max-height="tableHeight"
          :empty-text="
            data.all_count
              ? '当前筛选无方案'
              : '本批次未包含该仓方案，可重新生成该仓范围'
          "
        >
          <el-table-column
            label="产品 / SKU"
            :width="
              listDetail === 'brief'
                ? wideTrends
                  ? 280
                  : 230
                : wideTrends
                  ? 300
                  : 230
            "
            ><template #default="{ row }"
              ><div class="product-identity">
                <ProductThumbnail
                  :url="row.image_url"
                  :sku="row.sku"
                  :name="row.name"
                />
                <div class="product-identity-text">
                  <el-button
                    class="studio-ghost negotiation-action"
                    @click.stop="openItem(row)"
                    >{{ row.sku }}</el-button
                  >
                  <span
                    v-if="listDetail === 'brief' && row.top_rank"
                    class="hint product-rank"
                    >Top{{ row.top_rank }}</span
                  >
                  <div
                    class="product-name"
                    :class="{ 'is-brief': listDetail === 'brief' }"
                    :title="row.name"
                  >
                    {{ row.name }}
                  </div>
                </div>
              </div>
              <div v-if="listDetail === 'full'" class="hint">
                {{ row.warehouse
                }}{{ row.top_rank ? ` · Top${row.top_rank}` : "" }}
              </div>
              <div
                class="hint"
                :class="{ 'supplier-brief': listDetail === 'brief' }"
                :title="row.supplier"
              >
                供应商：{{ row.supplier }}
              </div>
              <div
                class="purchase-scale"
                :class="{ 'is-brief': listDetail === 'brief' }"
              >
                <div>
                  采购：{{ metric("orders", row) }} ·
                  {{ metric("quantity", row) }}
                </div>
                <div>{{ metric("spend", row) }}</div>
              </div></template
            ></el-table-column
          >
          <el-table-column
            :label="listDetail === 'brief' ? '议价要点 / 拟议价格' : '主要策略'"
            :min-width="listDetail === 'brief' ? 300 : 340"
            ><template #default="{ row }"
              ><DecisionSummary
                v-if="listDetail === 'brief'"
                :item="row" /><StrategyOverview v-else :item="row" /></template
          ></el-table-column>
          <el-table-column
            v-if="listDetail === 'brief'"
            label="量价依据"
            :width="wideTrends ? 240 : 210"
          >
            <template #default="{ row }"
              ><DecisionSummary :item="row" basis-only
            /></template>
          </el-table-column>
          <el-table-column
            v-else
            label="采购量 / 单价走势"
            :width="trendColumnWidth"
            ><template #default="{ row }"
              ><SkuTrendCharts
                :item="row"
                compact
                :side-by-side="wideTrends" /></template
          ></el-table-column>
          <el-table-column label="操作 / 进展" width="110"
            ><template #default="{ row }"
              ><div class="strategy-row-actions">
                <div class="hint">
                  <template v-if="listDetail === 'full'"
                    >{{ aiStatus(row) }} · </template
                  >{{ feedbackLabel(row.feedback.status)
                  }}{{ row.feedback_changed ? " · 反馈已更新" : "" }}
                </div>
                <el-button
                  v-if="listDetail === 'brief'"
                  class="studio-ghost negotiation-action"
                  @click.stop="openTrends(row)"
                  >量价走势</el-button
                >
                <el-button
                  class="studio-ghost negotiation-action"
                  @click.stop="openItem(row)"
                  >{{
                    listDetail === "brief" ? "完整方案" : "查看依据"
                  }}</el-button
                ><el-button
                  v-if="listDetail === 'full' && !row.ai_plan?.negotiation"
                  class="studio-ghost negotiation-action"
                  @click.stop="generate(false, row)"
                  >单品AI分析</el-button
                >
              </div></template
            ></el-table-column
          >
        </el-table>
        <div v-else v-loading="loading" class="strategy-mobile-list">
          <article
            v-for="row in data.items"
            :key="row.id"
            class="strategy-mobile-item"
          >
            <div class="product-identity">
              <ProductThumbnail
                :url="row.image_url"
                :sku="row.sku"
                :name="row.name"
              />
              <div class="product-identity-text">
                <el-button
                  class="studio-ghost negotiation-action"
                  @click="openItem(row)"
                  >{{ row.sku }}</el-button
                >
                <div
                  class="product-name"
                  :class="{ 'is-brief': listDetail === 'brief' }"
                >
                  {{ row.name }}
                </div>
              </div>
            </div>
            <p class="hint">
              {{ row.warehouse
              }}{{ row.top_rank ? ` · Top${row.top_rank}` : "" }} · 供应商：{{
                row.supplier
              }}
            </p>
            <p class="hint">
              {{ metric("orders", row) }} · {{ metric("quantity", row) }} ·
              {{ metric("spend", row) }}
            </p>
            <p v-if="listDetail === 'full' || row.feedback.status" class="hint">
              {{ aiStatus(row) }} · {{ feedbackLabel(row.feedback.status)
              }}{{ row.feedback_changed ? " · 反馈已更新" : "" }}
            </p>
            <template v-if="listDetail === 'brief'">
              <DecisionSummary :item="row" />
              <DecisionSummary :item="row" basis-only />
            </template>
            <template v-else
              ><StrategyOverview :item="row" /><SkuTrendCharts :item="row"
            /></template>
            <div class="strategy-mobile-actions">
              <el-button v-if="listDetail === 'brief'" @click="openTrends(row)"
                >量价走势</el-button
              >
              <el-button @click="openItem(row)">{{
                listDetail === "brief" ? "完整方案与依据" : "查看依据"
              }}</el-button>
              <el-button
                v-if="listDetail === 'full' && !row.ai_plan?.negotiation"
                @click="generate(false, row)"
                >单品AI分析</el-button
              >
            </div>
          </article>
          <p v-if="!data.items.length" class="hint">
            {{
              data.all_count
                ? "当前筛选无方案"
                : "本批次未包含该仓方案，可重新生成该仓范围"
            }}
          </p>
        </div>
        <div class="pagination">
          <span
            >筛选后 {{ data.total }} 组，下载包含{{ viewWarehouseName }}全部
            {{ data.all_count }} 组</span
          ><el-pagination
            v-model:current-page="page"
            :page-size="50"
            :total="data.total"
            layout="prev,pager,next,total"
            @current-change="loadReport"
          />
        </div>
      </SectionCard>
    </template>
    <SectionCard v-else-if="!active" title="尚无可显示方案"
      ><p class="hint">
        选择范围后生成方案，或从历史批次打开已保存结果。没有采购历史的商品需先补齐采购/询价来源；不会生成虚构结论。
      </p></SectionCard
    >
    <el-drawer
      v-model="trendOpen"
      class="studio-drawer"
      append-to-body
      size="min(960px,95vw)"
      :title="`${trendItem?.sku || ''} · 量价走势`"
    >
      <template v-if="trendItem">
        <ProductThumbnail
          :url="trendItem.image_url"
          :sku="trendItem.sku"
          :name="trendItem.name"
        />
        <p>{{ trendItem.name }} · {{ trendItem.supplier }}</p>
        <SkuTrendCharts :key="trendItem.id" :item="trendItem" />
        <el-button
          @click="
            trendOpen = false;
            openItem(trendItem);
          "
          >查看完整方案与依据</el-button
        >
      </template>
    </el-drawer>
    <el-drawer
      v-model="drawer"
      class="studio-drawer"
      append-to-body
      size="90%"
      :title="`${selected?.sku || ''} · 议价方案与依据`"
    >
      <div v-loading="detailLoading" class="advice-detail">
        <template v-if="selected">
          <div class="product-identity detail-product-identity">
            <ProductThumbnail
              :url="selected.image_url"
              :sku="selected.sku"
              :name="selected.name"
            />
            <p>
              {{ selected.name }} · {{ selected.warehouse }} ·
              {{ selected.currency }} · {{ selected.supplier }}
            </p>
          </div>
          <NegotiationMemo
            v-if="selected.playbook"
            :key="selected.id"
            :item="selected"
          />
          <p v-else>
            {{ selected.ai_plan?.conclusion || selected.base.conclusion }}
          </p>
          <el-button
            v-if="!selected.ai_plan?.negotiation"
            :loading="creating"
            @click="
              drawer = false;
              generate(false, selected);
            "
            >生成详细AI采购行动方案</el-button
          >
          <el-collapse
            ><el-collapse-item title="查看原始统计口径与历史策略" name="scope"
              ><p>{{ selected.ai_message }}</p>
              <ul class="reason-list">
                <li v-for="c in selected.base.constraints" :key="c">{{ c }}</li>
              </ul>
              <p class="hint">
                质量来源：{{
                  selected.quality_sources
                    .map(
                      s =>
                        `${s.source_id === 1 ? "新品" : "亚马逊"} · ${s.status} · ${s.synced_at || "无记录"}`
                    )
                    .join("；")
                }}
              </p></el-collapse-item
            ></el-collapse
          >
          <SectionCard
            title="单据依据"
            subtitle="采购明细与质量原行分别保留，不重复合计异常数量"
            flush
          >
            <el-table
              :data="selected.evidence"
              class="studio-table"
              max-height="430"
              ><el-table-column label="来源 / 单据" min-width="170"
                ><template #default="{ row }"
                  >{{
                    row.kind === "purchase" ? row.order_sn : row.purchase_order
                  }}
                  <div class="hint">
                    {{ row.id }} · {{ row.item_id || "异常原行" }}
                  </div></template
                ></el-table-column
              ><el-table-column label="时间 / 供应商" min-width="220"
                ><template #default="{ row }"
                  >{{ row.order_time }}
                  <div>{{ row.supplier }}</div></template
                ></el-table-column
              ><el-table-column
                :formatter="businessNumberCell"
                prop="quantity"
                label="采购量"
                min-width="110"
                align="right"
              /><el-table-column
                label="单价 / 金额"
                min-width="160"
                align="right"
                ><template #default="{ row }"
                  >{{ num(row.price) }}
                  <div>
                    {{ num(row.amount) }} {{ selected.currency }}
                  </div></template
                ></el-table-column
              ><el-table-column label="到货 / 待到货" min-width="220"
                ><template #default="{ row }"
                  ><template v-if="row.kind === 'purchase'"
                    >首次 {{ row.first_receive_time || "无记录" }}
                    <div class="hint">
                      最后 {{ row.last_receive_time || "无记录" }} · 待到货
                      {{ num(row.pending_quantity) }}
                    </div></template
                  ><template v-else>—</template></template
                ></el-table-column
              ><el-table-column label="异常原文 / 原始记录" min-width="260"
                ><template #default="{ row }"
                  >{{ row.detail }}
                  <div>{{ row.handling_result }}</div>
                  <a
                    v-if="safeLink(row.source_url)"
                    class="negotiation-record-link"
                    :href="safeLink(row.source_url)"
                    target="_blank"
                    rel="noopener noreferrer"
                    >原始记录</a
                  ></template
                ></el-table-column
              ></el-table
            >
          </SectionCard>
          <SectionCard
            title="记录议价反馈"
            subtitle="记录本次进展，不会向领星下单或向供应商发送消息"
          >
            <div class="feedback-fields">
              <el-select v-model="feedbackStatus" aria-label="议价反馈状态"
                ><el-option
                  v-for="s in [
                    'adopted',
                    'not_applicable',
                    'negotiating',
                    'quoted',
                    'purchased'
                  ]"
                  :key="s"
                  :value="s"
                  :label="feedbackLabel(s)" /></el-select
              ><PriceInput
                v-model="feedbackPrice"
                :min="0.0001"
                placeholder="报价（选填）"
                aria-label="反馈报价"
              /><el-date-picker
                v-model="feedbackUntil"
                type="date"
                value-format="YYYY-MM-DD"
                placeholder="报价有效期（选填）"
                aria-label="报价有效期"
              />
            </div>
            <el-input
              v-model="feedbackNote"
              type="textarea"
              :rows="3"
              maxlength="2000"
              show-word-limit
              placeholder="记录已谈条件、供应商回复或不适用原因"
              aria-label="议价反馈说明"
            />
            <p class="hint">
              人员记录报价/采购不直接认定已实现降本；后续需关联同口径新采购或结算单据。
            </p>
            <el-button
              type="primary"
              :loading="saving"
              :disabled="!feedbackNote.trim()"
              @click="recordFeedback"
              >保存议价反馈</el-button
            >
            <div
              v-for="(f, i) in feedbackHistory"
              :key="i"
              class="strategy-row"
            >
              <strong>{{ feedbackLabel(f.status) }} · {{ f.at }}</strong>
              <p>{{ f.note }}</p>
              <p v-if="f.quoted_price" class="hint">
                人员记录报价 {{ num(f.quoted_price) }} {{ selected.currency }}
              </p>
            </div>
          </SectionCard>
        </template>
      </div>
    </el-drawer>
    <el-drawer
      v-model="historyOpen"
      title="历史方案批次"
      class="studio-drawer"
      append-to-body
      size="85%"
      ><el-table :data="history" class="studio-table" @row-click="choose"
        ><el-table-column label="生成时间" min-width="215"
          ><template #default="{ row }">{{
            timeLabel(row.created_at)
          }}</template></el-table-column
        ><el-table-column label="查询范围" min-width="245"
          ><template #default="{ row }"
            >{{ row.request.start }} 至 {{ row.request.end }}
            <div>
              {{ row.request.group }} · {{ row.request.sku || "各仓Top榜" }}
            </div></template
          ></el-table-column
        ><el-table-column label="生成结果" min-width="240"
          ><template #default="{ row }"
            >{{ runStatus(row) }}
            <div class="hint">
              基础 {{ row.count }} · AI通过 {{ row.ai_done }}
            </div></template
          ></el-table-column
        ><el-table-column label="打开" width="90"
          ><template #default="{ row }"
            ><el-button
              class="studio-ghost negotiation-action"
              @click.stop="choose(row)"
              >查看</el-button
            ></template
          ></el-table-column
        ></el-table
      ><el-pagination
        v-model:current-page="historyPage"
        :page-size="20"
        :total="historyTotal"
        layout="prev,pager,next,total"
        @current-change="loadHistory"
    /></el-drawer>
    <el-drawer
      v-model="settingsOpen"
      title="方案生成设置"
      class="studio-drawer"
      append-to-body
      size="min(620px,95vw)"
      ><el-form v-if="draft" label-position="top">
        <el-form-item label="AI综合分析"
          ><el-switch v-model="draft.ai_enabled" /><span class="hint">{{
            draft.ai.configured ? "已配置模型通道" : "需管理员配置模型通道"
          }}</span></el-form-item
        >
        <el-form-item label="默认每批AI分析数量"
          ><el-input-number
            v-model="draft.ai_limit"
            :min="0"
            :max="50" /></el-form-item
        ><el-form-item label="每日模型请求上限（含失败尝试）"
          ><el-input-number v-model="draft.daily_call_cap" :min="1" :max="500"
        /></el-form-item>
        <p class="hint">
          {{
            draft.auto_refresh?.schedule
          }}。自动更新覆盖四仓Top榜，使用最近三个完整月；开关由管理员在定时任务管理中维护。页面刷新不触发取数或模型调用。
        </p>
        <el-button type="primary" :loading="configSaving" @click="saveSettings"
          >保存生成设置</el-button
        >
      </el-form></el-drawer
    >
  </div>
</template>
<style scoped>
.product-identity {
  display: grid;
  grid-template-columns: 48px minmax(0, 1fr);
  gap: 8px;
  align-items: start;
}
.product-identity-text {
  min-width: 0;
}
.detail-product-identity {
  align-items: center;
}
.detail-product-identity p {
  margin: 0;
}
.product-name.is-brief {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.supplier-brief {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.product-rank {
  margin-left: 8px !important;
}
.purchase-scale.is-brief {
  display: flex;
  flex-wrap: wrap;
  column-gap: 10px;
}
.purchase-scale {
  margin-top: 4px;
  padding-top: 4px;
  border-top: 1px solid var(--line);
  color: var(--ink-body);
  font-variant-numeric: tabular-nums;
  font-size: var(--text-reading);
  line-height: 1.7;
}
.saved-plan-tools {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.saved-plan-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.saved-plan-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}
.advice-detail {
  min-height: 160px;
}
.advice-workbench,
.advice-detail {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
  min-width: 0;
  color: var(--ink-body);
  font-size: var(--text-reading);
  line-height: 1.7;
}
.generation-controls,
.table-tools,
.feedback-fields {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: end;
}
.generation-controls label {
  display: grid;
  gap: 6px;
  flex: 1 1 160px;
  max-width: 240px;
}
.table-tools,
.pagination {
  padding: 8px 12px;
}
.table-tools .el-input {
  flex: 1 1 260px;
  max-width: 440px;
}
.table-tools .el-select {
  width: 220px;
}
.sort-tools {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 16px;
  padding: 0 12px 8px;
  font-size: var(--text-reading);
}
.warehouse-tools {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  padding: 8px 12px 0;
  font-size: var(--text-reading);
}
.sort-tools .hint {
  margin: 0;
}
.advice-workbench.is-list-focused > :not(.advice-plan-surface, .el-alert) {
  display: none;
}
.advice-plan-surface {
  scroll-margin-top: 64px;
  border: 1px solid var(--ink-faint);
  background: var(--surface-panel);
}
.advice-plan-surface :deep(> .psc-head) {
  padding: 10px 12px;
  background: var(--surface-sunken);
  border-bottom: 1px solid var(--ink-faint);
}
.advice-strategy-table {
  --el-table-border-color: var(--line-strong);
  --el-table-header-bg-color: var(--surface-sunken);
  border-top: 1px solid var(--ink-faint);
}
.advice-strategy-table :deep(th.el-table__cell) {
  color: var(--ink-strong);
  background: var(--surface-sunken);
  border-bottom: 1px solid var(--ink-faint);
}
.advice-strategy-table :deep(.el-table__cell:not(:last-child)) {
  border-right: 1px solid var(--line-strong);
}
.advice-strategy-table :deep(td.el-table__cell) {
  vertical-align: top;
  padding-top: 6px;
  padding-bottom: 6px;
  border-bottom: 2px solid var(--line-strong);
}
.advice-strategy-table :deep(.hint) {
  margin: 2px 0;
}
.advice-strategy-table :deep(.cell) {
  line-height: 1.5;
}
.strategy-row-actions {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 8px;
}
.strategy-row-actions .el-button {
  margin-left: 0;
  min-height: 28px;
  max-width: 100%;
  white-space: normal;
}
.strategy-mobile-list {
  max-height: 75vh;
  overflow: auto;
  padding: 0 16px;
  border-top: 1px solid var(--ink-faint);
}
.strategy-mobile-item {
  padding: 20px 0;
  border-bottom: 2px solid var(--line-strong);
}
.strategy-mobile-item:last-child {
  border-bottom: 0;
}
.strategy-mobile-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 16px;
}
.strategy-mobile-actions .el-button {
  margin-left: 0;
}
.pagination {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  justify-content: space-between;
}
.hint {
  color: var(--ink-muted);
  margin: 6px 0;
  font-size: var(--text-reading);
  line-height: 1.6;
}
.run-message {
  margin: 12px 0 0;
}
.strategy-row {
  padding: 16px 0;
  border-bottom: 1px solid var(--line);
}
.strategy-row:last-child {
  border-bottom: 0;
}
.strategy-row p {
  margin: 6px 0;
}
.reason-list {
  padding-left: 20px;
  margin: 0;
}
.reason-list li {
  margin: 10px 0;
}
.feedback-fields {
  margin-bottom: 12px;
}
.feedback-fields .el-select {
  width: 200px;
}
a {
  color: var(--brand-ink);
}
@media (min-width: 1440px) {
  .plan-query {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr);
    align-items: center;
  }
  .plan-query .warehouse-tools {
    padding-bottom: 8px;
  }
  .plan-query .table-tools {
    justify-content: flex-end;
  }
  .plan-query .sort-tools {
    grid-column: 1 / -1;
  }
}
@media (min-width: 960px) {
  .advice-workbench :deep(.portal-steps) {
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 16px;
  }
  .advice-workbench :deep(.pstep) {
    padding-bottom: 0;
  }
  .advice-workbench :deep(.pstep::before),
  .advice-workbench :deep(.pstep::after) {
    display: none;
  }
}
@media (min-width: 801px) {
  .pagination {
    padding-right: 72px;
  }
}
@media (max-width: 640px) {
  .warehouse-tools :deep(.portal-segmented) {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    width: 100%;
  }
  .generation-controls label {
    max-width: none;
    flex-basis: 100%;
  }
  .generation-controls :deep(.el-button) {
    min-height: 44px;
    margin-left: 0;
  }
  .table-tools .el-select,
  .table-tools .el-input {
    width: 100%;
    max-width: none;
    flex-basis: 100%;
  }
  .feedback-fields > * {
    max-width: 100%;
  }
}
@media (max-width: 800px) {
  .advice-workbench {
    padding-bottom: calc(80px + env(safe-area-inset-bottom));
  }
}
</style>
