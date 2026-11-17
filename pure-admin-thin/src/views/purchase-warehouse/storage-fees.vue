<script setup lang="ts">
import {
  computed,
  onMounted,
  onBeforeUnmount,
  onDeactivated,
  onActivated,
  reactive,
  ref
} from "vue";
import { ElMessage } from "element-plus";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import {
  feeContext,
  feeWarehouses,
  saveFeeSettings,
  feeReports,
  feeReport,
  generateFees,
  feeReview,
  saveFeeReview,
  exportFees,
  type FeeContext,
  type FeeReport,
  type FeeRow,
  type FeeReview,
  type FeeFilters
} from "@/api/warehouse-storage-fees";

defineOptions({ name: "WarehouseStorageFees" });
const context = ref<FeeContext>();
const month = ref("");
const history = ref<FeeReport[]>([]);
const selected = ref<number>();
const report = ref<FeeReport>();
const filters = reactive<FeeFilters>({ keyword: "", wid: "", state: "" });
const applied = ref<FeeFilters>({ ...filters });
const loading = ref(false);
const creating = ref(false);
const exporting = ref(false);
const error = ref("");
const needsRecalculation = ref(false);
const page = ref(1);
const rows = computed(() => report.value?.result?.rows ?? []);
const visibleRows = computed(() =>
  rows.value.slice((page.value - 1) * 30, page.value * 30)
);
const totals = computed(() => report.value?.result?.summary);
const running = computed(() =>
  ["queued", "running"].includes(report.value?.status ?? "")
);
const money = (value: string | undefined) =>
  value === undefined
    ? "—"
    : Number(value).toLocaleString("zh-CN", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2
      });
const reportLabel = (r: FeeReport) =>
  r.created_at.replace("T", " ").slice(0, 19) +
  " · " +
  { queued: "等待取数", running: "取数中", complete: "已生成", failed: "失败" }[
    r.status
  ];
let timer: ReturnType<typeof setTimeout> | undefined;
let controller: AbortController | undefined;
let generation = 0;
let activation = 0;
let active = true;
let initialized = false;
let createRequest: { month: string; request_id: string } | undefined;

function messageOf(e: unknown) {
  const d = (e as { response?: { data?: { detail?: unknown } } })?.response
    ?.data?.detail;
  if (typeof d === "string") return d;
  if (Array.isArray(d)) return d.map(v => v.msg).join("；");
  return "请求失败，请稍后重试";
}
function stop() {
  active = false;
  generation++;
  activation++;
  controller?.abort();
  clearTimeout(timer);
  context.value = undefined;
  report.value = undefined;
  history.value = [];
  warehouses.value = [];
  reviewing.value = undefined;
  reviewForm.approvals = [];
  createRequest = undefined;
  settingsOpen.value = false;
  reviewOpen.value = false;
  loading.value = false;
  creating.value = false;
  exporting.value = false;
  settingsBusy.value = false;
  settingsReady.value = false;
  settingsGeneration++;
  reviewBusy.value = false;
  reviewReady.value = false;
  reviewRunId.value = undefined;
  reviewGeneration++;
}
async function loadReport(id = selected.value, polling = false) {
  if (!id) return;
  clearTimeout(timer);
  controller?.abort();
  controller = new AbortController();
  const request = ++generation;
  loading.value = true;
  error.value = "";
  if (!polling) report.value = undefined;
  try {
    const result = await feeReport(id, applied.value, controller.signal);
    if (request !== generation || !active) return;
    report.value = result;
    const entry = history.value.find(item => item.id === result.id);
    if (entry) {
      entry.status = result.status;
      entry.progress = result.progress;
      entry.error = result.error;
      entry.finished_at = result.finished_at;
    }
    page.value = 1;
    if (["queued", "running"].includes(result.status))
      timer = setTimeout(() => loadReport(id, true), 4000);
  } catch (e) {
    if (request === generation && active) error.value = messageOf(e);
  } finally {
    if (request === generation) loading.value = false;
  }
}
async function loadHistory() {
  if (!month.value) return;
  controller?.abort();
  clearTimeout(timer);
  const request = ++generation;
  loading.value = true;
  error.value = "";
  report.value = undefined;
  history.value = [];
  selected.value = undefined;
  try {
    const items = await feeReports(month.value + "-01");
    if (request !== generation || !active) return;
    history.value = items;
    selected.value = items[0]?.id;
    if (selected.value) await loadReport();
  } catch (e) {
    if (request === generation && active) error.value = messageOf(e);
  } finally {
    if (request === generation) loading.value = false;
  }
}
async function initialize() {
  const request = ++generation;
  initialized = true;
  loading.value = true;
  error.value = "";
  try {
    const data = await feeContext();
    if (!active || request !== generation) return;
    context.value = data;
    const today = data.today;
    const prior = new Date(today + "T00:00:00+08:00");
    prior.setUTCDate(prior.getUTCDate() - 1);
    month.value =
      today.slice(-2) === "01"
        ? prior.toISOString().slice(0, 7)
        : today.slice(0, 7);
    await loadHistory();
  } catch (e) {
    if (active && request === generation) error.value = messageOf(e);
  } finally {
    if (request === generation) loading.value = false;
  }
}
function applyFilters() {
  applied.value = { ...filters };
  return loadReport();
}
async function generate() {
  if (!month.value || creating.value) return;
  const session = activation;
  const targetMonth = month.value + "-01";
  creating.value = true;
  error.value = "";
  if (createRequest?.month !== targetMonth)
    createRequest = {
      month: targetMonth,
      request_id: crypto.randomUUID()
    };
  try {
    const item = await generateFees(createRequest);
    if (!active || session !== activation) return;
    createRequest = undefined;
    if (item.month !== month.value + "-01") return;
    needsRecalculation.value = false;
    history.value = [item, ...history.value.filter(r => r.id !== item.id)];
    selected.value = item.id;
    await loadReport(item.id);
  } catch (e) {
    if (active && session === activation && targetMonth === month.value + "-01")
      error.value = messageOf(e);
  } finally {
    if (session === activation) creating.value = false;
  }
}
async function download() {
  if (!report.value?.result) return;
  const session = activation;
  const target = report.value;
  exporting.value = true;
  try {
    const blob = await exportFees(target.id, applied.value);
    if (!active || session !== activation) return;
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "超期留仓费用-" + target.month.slice(0, 7) + ".xlsx";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (e) {
    if (active && session === activation) error.value = messageOf(e);
  } finally {
    if (session === activation) exporting.value = false;
  }
}

const settingsOpen = ref(false);
const settingsBusy = ref(false);
const settingsReady = ref(false);
const settingsError = ref("");
let settingsGeneration = 0;
const warehouses = ref<{ id: number; name: string }[]>([]);
const settingsForm = reactive({
  warehouse_ids: [] as number[],
  effective_from: "",
  auto_refresh: false,
  version: 0
});
async function openSettings() {
  const session = activation;
  const request = ++settingsGeneration;
  const current = () =>
    active && session === activation && request === settingsGeneration;
  settingsOpen.value = true;
  settingsBusy.value = true;
  settingsReady.value = false;
  settingsError.value = "";
  try {
    const data = await feeContext();
    if (!current()) return;
    const options = await feeWarehouses();
    if (!current()) return;
    context.value = data;
    const s = data.settings;
    Object.assign(settingsForm, {
      warehouse_ids: s.warehouses.map(w => w.id),
      effective_from: s.effective_from ?? "",
      auto_refresh: s.auto_refresh,
      version: s.version
    });
    warehouses.value = options;
    settingsReady.value = true;
  } catch (e) {
    if (!current()) return;
    const code = (e as { code?: string })?.code;
    settingsError.value = ["ECONNABORTED", "ETIMEDOUT"].includes(code)
      ? "读取收费设置超时，请重新加载"
      : code === "ERR_NETWORK"
        ? "网络连接失败，请重新加载收费设置"
        : messageOf(e);
  } finally {
    if (current()) settingsBusy.value = false;
  }
}
async function saveSettings() {
  if (settingsBusy.value || !settingsReady.value) return;
  const session = activation;
  const request = ++settingsGeneration;
  const current = () =>
    active && session === activation && request === settingsGeneration;
  if (!settingsForm.effective_from || !settingsForm.warehouse_ids.length) {
    settingsError.value = "请选择收费仓库并填写实施日期";
    return;
  }
  settingsBusy.value = true;
  settingsError.value = "";
  try {
    const settings = await saveFeeSettings(settingsForm);
    if (!current()) return;
    context.value!.settings = settings;
    settingsOpen.value = false;
    needsRecalculation.value = true;
    ElMessage.success("收费范围已保存，重新生成后生效");
  } catch (e) {
    if (!current()) return;
    const response = (e as { response?: { status?: number } })?.response;
    if (!response || response.status >= 500) {
      settingsReady.value = false;
      settingsError.value = "未收到保存结果，请重新加载设置核实后再操作";
    } else {
      settingsError.value = messageOf(e);
      if (response.status === 409) settingsReady.value = false;
    }
  } finally {
    if (current()) settingsBusy.value = false;
  }
}

const reviewOpen = ref(false);
const reviewBusy = ref(false);
const reviewReady = ref(false);
const reviewError = ref("");
const reviewing = ref<FeeRow>();
const reviewRunId = ref<number>();
let reviewGeneration = 0;
const reviewForm = reactive<FeeReview>({
  revision: 0,
  product_kind: "",
  owner_user_id: null,
  age_start: "",
  reason: "",
  approvals: []
});
async function openReview(row: FeeRow, runId = report.value?.id) {
  const session = activation;
  const request = ++reviewGeneration;
  const current = () =>
    active && session === activation && request === reviewGeneration;
  reviewOpen.value = true;
  reviewing.value = row;
  reviewRunId.value = runId;
  reviewBusy.value = true;
  reviewReady.value = false;
  reviewError.value = "";
  Object.assign(reviewForm, {
    revision: row.review_revision,
    product_kind: ["finished", "component"].includes(row.product_kind)
      ? row.product_kind
      : "",
    owner_user_id: row.owner_user_id,
    age_start: row.age_start ?? "",
    reason: "",
    approvals: []
  });
  try {
    const latest = await feeReview(row.batch_key);
    if (!current()) return;
    if (latest) Object.assign(reviewForm, latest);
    reviewReady.value = true;
  } catch (e) {
    if (current()) reviewError.value = messageOf(e);
  } finally {
    if (current()) reviewBusy.value = false;
  }
}
function addApproval() {
  reviewForm.approvals.push({
    instance_code: "",
    url: "",
    start: "",
    end: "",
    quantity: 1,
    status: "approved",
    verified: false
  });
}
async function saveReview() {
  if (
    reviewBusy.value ||
    !reviewReady.value ||
    !reviewing.value ||
    !reviewRunId.value
  )
    return;
  const session = activation;
  const request = ++reviewGeneration;
  const current = () =>
    active && session === activation && request === reviewGeneration;
  if (
    !reviewForm.product_kind ||
    !reviewForm.owner_user_id ||
    !reviewForm.age_start ||
    reviewForm.reason.trim().length < 2
  ) {
    reviewError.value = "请填写运营、库龄起算日和核对依据";
    return;
  }
  if (reviewForm.approvals.some(a => !a.verified)) {
    reviewError.value = "请逐项核验审批状态、附件中的批次、数量和有效期";
    return;
  }
  reviewBusy.value = true;
  reviewError.value = "";
  try {
    await saveFeeReview(reviewing.value.batch_key, {
      ...reviewForm,
      request_id: crypto.randomUUID(),
      run_id: reviewRunId.value
    });
    if (!active || session !== activation) return;
    needsRecalculation.value = true;
    if (!current()) return;
    reviewOpen.value = false;
    ElMessage.success("批次核对已保存，请重新生成以应用；历史费用记录保留");
  } catch (e) {
    if (!current()) return;
    const response = (e as { response?: { status?: number } })?.response;
    if (!response || response.status >= 500) {
      reviewReady.value = false;
      reviewError.value = "未收到保存结果，请重新加载核对信息核实后再操作";
    } else {
      reviewError.value = messageOf(e);
      if (response.status === 409) reviewReady.value = false;
    }
  } finally {
    if (current()) reviewBusy.value = false;
  }
}
onMounted(initialize);
onBeforeUnmount(stop);
onDeactivated(stop);
onActivated(() => {
  active = true;
  if (initialized) initialize();
});
</script>

<template>
  <div class="storage-fees">
    <PageHeader
      icon="ph/table"
      title="超期留仓费用"
      subtitle="公司本地仓 / 云仓 · 按批次、按日核算"
    >
      <a
        v-if="context"
        :href="context.approval_app"
        target="_blank"
        rel="noopener noreferrer"
        class="approval-link"
        >延长在仓时间申请 ↗</a
      >
      <el-button
        v-if="context?.can_manage"
        class="studio-ghost"
        @click="openSettings"
        >收费设置</el-button
      >
      <el-button
        v-if="context?.can_manage"
        class="studio-primary"
        :disabled="!context.settings.version || running || loading"
        :loading="creating"
        @click="generate"
        >生成费用明细</el-button
      >
    </PageHeader>
    <NoticeBar tone="info" title="按实际超期留仓天数折算">
      第 121 天开始：每日超期日末在库数量 × 月费率 ÷ 当月自然天数。成品 0.30 元
      / 个 / 月，未组装子件 0.10 元 / 个 /
      月。含次品、待检及锁定库存，不含在途。
    </NoticeBar>
    <NoticeBar v-if="error" tone="danger" :title="error">
      <template #actions
        ><el-button
          class="studio-ghost"
          @click="
            context ? (selected ? loadReport() : loadHistory()) : initialize()
          "
          >重试</el-button
        ></template
      >
    </NoticeBar>
    <NoticeBar
      v-if="context && !context.settings.version"
      title="尚未设置公司统一收费开始日期"
    >
      已预设收费仓库：{{
        context.settings.warehouses.map(w => w.name).join("、")
      }}。
      {{
        context.can_manage
          ? "请在收费设置中填写完整日期并保存，再生成费用明细。公司统一设置一次，所有运营共用。"
          : "由费用管理员统一设置，运营无需各自填写；设置完成并生成费用后即可查看。"
      }}
    </NoticeBar>
    <NoticeBar
      v-if="running"
      tone="info"
      :title="report?.progress"
      description="正在读取批次及历史出入库流水，可稍后回来查看。取数完整后才会生成费用。"
    />
    <NoticeBar
      v-if="report?.error"
      tone="danger"
      :title="report.error"
      description="本次未生成费用。可查看此前成功的记录，或重新生成。"
    />
    <NoticeBar
      v-if="needsRecalculation"
      title="核对信息或收费设置已更新"
      description="当前展示的是保存时的费用记录；重新生成后应用最新核对结果。"
    />
    <MetricGrid>
      <MetricCard
        label="已核算费用"
        :value="money(totals?.amount)"
        unit="元"
        caption="不含待核对批次 · 当前筛选范围"
      />
      <MetricCard
        label="超期库存累计"
        :value="totals?.quantity_days ?? '—'"
        unit="件天"
        caption="每日超期在库件数之和"
      />
      <MetricCard
        label="待核对批次"
        :value="totals?.pending_batches ?? '—'"
        unit="批"
        caption="缺分类、归属或完整库存依据"
      />
      <MetricCard
        label="缺有效延期审批"
        :value="totals?.unapproved_batches ?? '—'"
        unit="批"
        caption="实际留仓照常计费"
      />
    </MetricGrid>
    <SectionCard
      title="月度费用明细"
      :subtitle="
        report?.result
          ? '截至 ' +
            report.result.through +
            ' 日末 · 取数完成于 ' +
            report.result.captured_end.replace('T', ' ').slice(0, 19)
          : '选择月份查看已保存的核算记录'
      "
    >
      <div class="fee-toolbar">
        <el-date-picker
          v-model="month"
          type="month"
          value-format="YYYY-MM"
          placeholder="计费月份"
          :clearable="false"
          aria-label="计费月份"
          @change="loadHistory"
        />
        <el-select
          v-model="selected"
          class="fee-history"
          placeholder="选择生成记录"
          aria-label="生成记录"
          @change="loadReport(selected)"
        >
          <el-option
            v-for="r in history"
            :key="r.id"
            :value="r.id"
            :label="reportLabel(r)"
          />
        </el-select>
        <el-select
          v-model="filters.wid"
          clearable
          placeholder="全部收费仓库"
          aria-label="收费仓库"
        >
          <el-option
            v-for="w in report?.result?.settings.warehouses ??
            context?.settings.warehouses ??
            []"
            :key="w.id"
            :label="w.name"
            :value="String(w.id)"
          />
        </el-select>
        <el-select
          v-if="context?.can_manage"
          v-model="filters.owner_id"
          clearable
          filterable
          placeholder="全部运营"
          aria-label="费用归属运营"
        >
          <el-option
            v-for="u in context.users"
            :key="u.id"
            :label="u.name"
            :value="u.id"
          />
        </el-select>
        <el-select
          v-model="filters.state"
          clearable
          placeholder="全部核对状态"
          aria-label="核对状态"
        >
          <el-option label="待核对批次" value="pending" /><el-option
            label="缺有效延期审批"
            value="unapproved"
          />
        </el-select>
        <el-input
          v-model="filters.keyword"
          clearable
          placeholder="搜索 SKU / 品名 / 批次号"
          aria-label="搜索批次"
          @keyup.enter="applyFilters"
        />
        <el-button
          class="studio-ghost"
          :disabled="!selected || loading"
          @click="applyFilters"
          >查询</el-button
        >
        <el-button
          class="studio-ghost"
          :disabled="!report?.result || loading || !!error"
          :loading="exporting"
          @click="download"
          >导出当前明细</el-button
        >
      </div>
      <NoticeBar
        v-if="totals?.pending_batches"
        title="部分批次尚不能确定费用"
        description="待核对项以「—」展示，未并入已核算费用。展开批次可查看每日依据；管理员可核对分类、归属和库龄。"
      />
      <div
        v-loading="loading"
        :inert="loading || !!error || undefined"
        class="fee-table"
      >
        <el-table
          :data="visibleRows"
          class="studio-table"
          row-key="batch_key"
          stripe
        >
          <el-table-column type="expand">
            <template #default="{ row }">
              <div class="daily-detail">
                <p>
                  分类依据：{{ row.classification_source }}。库龄起算：{{
                    row.age_start ?? "待核对"
                  }}。店铺：{{ row.store_name || "公共库存" }}；FNSKU：{{
                    row.fnsku || "—"
                  }}。
                </p>
                <NoticeBar
                  v-if="row.issues.length"
                  :title="row.issues.join('；')"
                />
                <p v-if="row.approval_evidence.length">
                  延期审批（人工核验）：<a
                    v-for="a in row.approval_evidence"
                    :key="a.instance_code"
                    :href="a.url"
                    target="_blank"
                    rel="noopener noreferrer"
                    class="approval-link"
                    >{{ a.start }} 至 {{ a.end }} · {{ a.quantity }} 个 ·
                    {{ a.status === "approved" ? "已通过" : "已撤销" }} ↗
                  </a>
                </p>
                <p v-else class="muted">
                  尚无已核验的有效延期审批；不影响实际留仓费用计算。
                </p>
                <el-table
                  :data="row.days"
                  class="studio-table"
                  max-height="340"
                >
                  <el-table-column prop="date" label="日期" min-width="120" />
                  <el-table-column
                    prop="age"
                    label="库龄（天）"
                    align="right"
                  />
                  <el-table-column
                    prop="quantity"
                    label="日末在库（个）"
                    align="right"
                    min-width="140"
                  />
                  <el-table-column
                    prop="chargeable_quantity"
                    label="超期计费（个）"
                    align="right"
                    min-width="140"
                  />
                  <el-table-column
                    prop="unapproved_quantity"
                    label="缺审批（个）"
                    align="right"
                    min-width="130"
                  />
                </el-table>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="品名 / SKU" min-width="230">
            <template #default="{ row }"
              ><strong>{{ row.sku }}</strong>
              <div class="product-name">{{ row.product_name }}</div></template
            >
          </el-table-column>
          <el-table-column prop="warehouse" label="仓库" min-width="140" />
          <el-table-column prop="batch_no" label="批次号" min-width="155" />
          <el-table-column label="归属运营" min-width="115"
            ><template #default="{ row }">{{
              row.owner_name || "待确认"
            }}</template></el-table-column
          >
          <el-table-column label="类型 / 月费率" min-width="140"
            ><template #default="{ row }">{{
              row.product_kind === "finished"
                ? "成品 · 0.30"
                : row.product_kind === "component"
                  ? "子件 · 0.10"
                  : "待确认"
            }}</template></el-table-column
          >
          <el-table-column
            prop="quantity_days"
            label="超期件天"
            align="right"
            min-width="110"
          />
          <el-table-column label="费用（元）" align="right" min-width="120"
            ><template #default="{ row }"
              ><strong>{{
                row.amount === null ? "—" : money(row.amount)
              }}</strong></template
            ></el-table-column
          >
          <el-table-column label="核对状态" min-width="165">
            <template #default="{ row }">
              <StatusBadge v-if="row.issues.length" tone="warning"
                >待核对</StatusBadge
              >
              <StatusBadge
                v-else-if="row.unapproved_quantity_days"
                tone="warning"
                >缺有效延期审批</StatusBadge
              >
              <StatusBadge v-else tone="success">已核算</StatusBadge>
            </template>
          </el-table-column>
          <el-table-column
            v-if="context?.can_manage"
            label="操作"
            width="100"
            fixed="right"
            ><template #default="{ row }"
              ><el-button link type="primary" @click="openReview(row)"
                >核对批次</el-button
              ></template
            ></el-table-column
          >
          <template #empty
            ><div class="empty-state">
              {{
                error
                  ? "费用明细读取失败，请点击上方“重试”重新加载"
                  : !history.length
                    ? "本月尚无核算记录"
                    : !report?.result
                      ? "请选择已生成的记录，或等待本次取数完成"
                      : "当前权限与筛选范围内没有超期批次"
              }}
            </div></template
          >
        </el-table>
      </div>
      <el-pagination
        v-model:current-page="page"
        :page-size="30"
        :total="rows.length"
        layout="total, prev, pager, next"
        class="fee-pagination"
      />
    </SectionCard>

    <el-drawer
      v-model="settingsOpen"
      title="收费设置"
      size="min(560px, 100vw)"
      class="studio-drawer fee-drawer"
      append-to-body
      :close-on-click-modal="false"
    >
      <NoticeBar
        title="仅选择公司实际收费的本地仓 / 云仓"
        description="候选来自领星本地仓列表；虚拟仓、平台官方仓等请按公司实际归属排除。不会自动弃置库存或提交审批。"
      />
      <NoticeBar v-if="settingsError" tone="danger" :title="settingsError">
        <template v-if="!settingsReady" #actions>
          <el-button
            class="studio-ghost"
            :disabled="settingsBusy"
            @click="openSettings"
            >重新加载</el-button
          >
        </template>
      </NoticeBar>
      <NoticeBar
        v-else-if="settingsBusy && !settingsReady"
        tone="info"
        title="正在读取公司收费设置和领星仓库，请稍候"
      />
      <el-form label-position="top" :disabled="settingsBusy || !settingsReady">
        <el-form-item label="收费仓库">
          <el-select
            v-model="settingsForm.warehouse_ids"
            multiple
            filterable
            placeholder="选择本地仓 / 云仓"
          >
            <el-option
              v-for="w in warehouses"
              :key="w.id"
              :value="w.id"
              :label="w.name"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="公司统一收费开始日期"
          ><el-date-picker
            v-model="settingsForm.effective_from"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="选择完整日期（含年份）"
          />
          <p class="muted">
            由费用管理员统一设置一次，所有运营共用，无需各自填写。
          </p></el-form-item
        >
        <el-form-item label="自动核算"
          ><el-checkbox v-model="settingsForm.auto_refresh"
            >每天 07:10 自动生成截至昨日日末的费用</el-checkbox
          >
          <p class="muted">
            每月 1
            日核算上一整月。历史记录保留；可手动重新生成以核对更正后的库存。
          </p></el-form-item
        >
      </el-form>
      <template #footer
        ><el-button class="studio-ghost" @click="settingsOpen = false"
          >取消</el-button
        ><el-button
          class="studio-primary"
          :loading="settingsBusy"
          :disabled="!settingsReady"
          @click="saveSettings"
          >保存设置</el-button
        ></template
      >
    </el-drawer>
    <el-drawer
      v-model="reviewOpen"
      title="核对批次与延期审批"
      size="min(720px, 100vw)"
      class="studio-drawer fee-drawer"
      append-to-body
      :close-on-click-modal="false"
    >
      <p>
        <strong>{{ reviewing?.sku }}</strong> · {{ reviewing?.warehouse }} ·
        {{ reviewing?.batch_no }}
      </p>
      <NoticeBar
        tone="info"
        title="核对结果用于重新生成费用"
        description="请按批次实际用途区分成品与未组装子件。带源头批次的库存须核对库龄起算日。历史报表保持原样。"
      />
      <NoticeBar v-if="reviewError" tone="danger" :title="reviewError">
        <template v-if="!reviewReady" #actions>
          <el-button
            class="studio-ghost"
            :disabled="reviewBusy"
            @click="openReview(reviewing, reviewRunId)"
            >重新加载</el-button
          >
        </template>
      </NoticeBar>
      <NoticeBar
        v-else-if="reviewBusy && !reviewReady"
        tone="info"
        title="正在读取该批次的核对信息和延期凭证，请稍候"
      />
      <el-form label-position="top" :disabled="reviewBusy || !reviewReady">
        <div class="form-pair">
          <el-form-item label="商品类型"
            ><el-select v-model="reviewForm.product_kind"
              ><el-option
                value="finished"
                label="成品 · 0.30 元 / 个 / 月" /><el-option
                value="component"
                label="未组装子件 · 0.10 元 / 个 / 月" /></el-select
          ></el-form-item>
          <el-form-item label="费用归属运营"
            ><el-select
              v-model="reviewForm.owner_user_id"
              filterable
              placeholder="选择运营"
              ><el-option
                v-for="u in context?.users ?? []"
                :key="u.id"
                :value="u.id"
                :label="u.name" /></el-select
          ></el-form-item>
        </div>
        <el-form-item label="库龄起算日"
          ><el-date-picker
            v-model="reviewForm.age_start"
            type="date"
            value-format="YYYY-MM-DD"
        /></el-form-item>
        <el-form-item label="核对依据"
          ><el-input
            v-model="reviewForm.reason"
            type="textarea"
            :rows="2"
            maxlength="500"
            show-word-limit
            placeholder="填写采购计划、子件用途、库龄继承等核对依据"
        /></el-form-item>
        <div class="approval-heading">
          <strong>延期审批凭证</strong
          ><el-button
            class="studio-ghost"
            :disabled="reviewForm.approvals.length >= 24"
            @click="addApproval"
            >登记审批</el-button
          >
        </div>
        <p class="muted">
          飞书表单中的产品明细在附件内。请核对已通过的实例及附件后登记；应用分享链接不能证明审批已通过。没有有效审批也照常计费。
        </p>
        <div
          v-for="(a, i) in reviewForm.approvals"
          :key="i"
          class="approval-entry"
        >
          <el-form-item label="审批实例编号"
            ><el-input
              v-model="a.instance_code"
              placeholder="飞书审批实例 UUID"
          /></el-form-item>
          <el-form-item label="审批详情链接"
            ><el-input
              v-model="a.url"
              placeholder="包含该实例编号的 HTTPS 飞书链接"
          /></el-form-item>
          <div class="form-pair">
            <el-form-item label="延期开始日"
              ><el-date-picker
                v-model="a.start"
                value-format="YYYY-MM-DD" /></el-form-item
            ><el-form-item label="延期截止日"
              ><el-date-picker v-model="a.end" value-format="YYYY-MM-DD"
            /></el-form-item>
          </div>
          <div class="form-pair">
            <el-form-item label="本批次批准数量（个）"
              ><el-input-number
                v-model="a.quantity"
                :min="1"
                :precision="0" /></el-form-item
            ><el-form-item label="核验状态"
              ><el-select v-model="a.status"
                ><el-option value="approved" label="已通过" /><el-option
                  value="revoked"
                  label="已撤销" /></el-select
            ></el-form-item>
          </div>
          <el-checkbox v-model="a.verified"
            >已核对飞书状态及附件中的批次、数量和有效期</el-checkbox
          >
          <el-button
            link
            type="danger"
            @click="reviewForm.approvals.splice(i, 1)"
            >移除本条登记</el-button
          >
        </div>
      </el-form>
      <template #footer
        ><el-button class="studio-ghost" @click="reviewOpen = false"
          >取消</el-button
        ><el-button
          class="studio-primary"
          :loading="reviewBusy"
          :disabled="!reviewReady"
          @click="saveReview"
          >保存核对</el-button
        ></template
      >
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
.storage-fees {
  display: grid;
  gap: 16px;
  padding: 16px;
  font-size: var(--text-base);
  color: var(--ink-body);
}

.storage-fees :deep(.portal-page-header) {
  margin-bottom: 0;
}

.storage-fees :deep(.pph-actions) {
  flex-wrap: wrap;
  max-width: 100%;
}

.approval-link {
  font-size: var(--text-reading);
  color: var(--brand-ink);
  text-decoration: underline;
}

.fee-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  margin-bottom: 16px;
}

.fee-toolbar :deep(.el-select) {
  width: 180px;
}

.fee-toolbar :deep(.fee-history) {
  width: 280px;
}

.fee-toolbar :deep(.el-date-editor) {
  flex-grow: 0;
  width: 150px;
}

.fee-toolbar :deep(.el-input) {
  width: 240px;
}

.fee-toolbar :deep(.el-select .el-input),
.fee-toolbar :deep(.el-date-editor .el-input) {
  width: 100%;
}

.fee-table {
  margin-top: 16px;
}

.product-name {
  margin-top: 4px;
  font-size: var(--text-reading);
  line-height: 1.6;
  color: var(--ink-muted);
}

.daily-detail {
  padding: 16px 24px;
  font-size: var(--text-base);
}

.daily-detail p {
  margin: 0 0 12px;
  line-height: 1.7;
}

.fee-pagination {
  justify-content: flex-end;
  margin-top: 16px;
}

.empty-state {
  padding: 32px 16px;
  font-size: var(--text-base);
  color: var(--ink-muted);
}

.muted {
  font-size: var(--text-reading);
  line-height: 1.7;
  color: var(--ink-muted);
}

.fee-drawer :deep(.el-form) {
  margin-top: 20px;
}

.fee-drawer :deep(.el-checkbox) {
  align-items: flex-start;
  height: auto;
  white-space: normal;
}

.fee-drawer :deep(.el-checkbox__label) {
  line-height: 1.7;
  white-space: normal;
}

.fee-drawer :deep(.el-select),
.fee-drawer :deep(.el-date-editor) {
  width: 100%;
}

.form-pair {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
}

.approval-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 24px;
}

.approval-entry {
  padding: 20px 0;
  border-top: 1px solid var(--line);
}

.storage-fees :deep(.portal-status) {
  font-size: var(--text-reading);
}

@media (width <= 680px) {
  .storage-fees {
    padding: 12px;
  }

  .form-pair {
    grid-template-columns: 1fr;
    gap: 0;
  }

  .fee-toolbar :deep(.el-select),
  .fee-toolbar :deep(.el-input),
  .fee-toolbar :deep(.el-date-editor) {
    width: 100%;
  }

  .daily-detail {
    padding: 12px;
  }
}
</style>
