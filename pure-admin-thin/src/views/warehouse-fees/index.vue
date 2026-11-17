<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import FeeCharts from "./FeeCharts.vue";
import SourceSheets from "./SourceSheets.vue";
import ActivityAnalysis from "./ActivityAnalysis.vue";
import FeeInsights from "./FeeInsights.vue";
import {
  feePermissions,
  feeDashboard,
  feeLines,
  feeImports,
  feeUpload,
  feeConfirm,
  feeDownload,
  feeImportDetail,
  feeAdjust,
  feeLineSource,
  feeAdjustments,
  type FeeDashboard,
  type FeeBatch,
  type FeeLine
} from "@/api/warehouse-fees";
defineOptions({ name: "WarehouseFees" });
const props = withDefaults(
  defineProps<{ audience?: "manage" | "warehouse" | "operations" }>(),
  { audience: "manage" }
);
const tab = ref(props.audience === "warehouse" ? "activities" : "dashboard");
const pageTitle = computed(() =>
  props.audience === "warehouse"
    ? "月度打包费用 · 仓库"
    : props.audience === "operations"
      ? "月度打包费用 · 运营"
      : "月度仓库打包费用"
);
const pageSubtitle = computed(() =>
  props.audience === "warehouse"
    ? "按仓库核对作业费用 · 追溯单据 · 下载明细"
    : props.audience === "operations"
      ? "按负责人查看费用排名 · 费用占比提醒 · 处理建议"
      : "月度导入 · 费用核对 · 商品成本查询"
);
const activityDrill = ref<Record<string, string | boolean>>({});
const insightOwner = ref("");
const personalFees = ref<{
  owner: string;
  total: string | null;
  inbound: string | null;
  outbound: string | null;
  storage: string | null;
  note: string;
} | null>(null);
const headlineFees = computed(() =>
  insightOwner.value
    ? personalFees.value?.owner === insightOwner.value
      ? personalFees.value
      : { total: null, inbound: null, outbound: null, storage: null }
    : dashboard.value
);
function openActivity(filters: Record<string, string | boolean>) {
  activityDrill.value = filters;
  tab.value = "activities";
}

const admin = ref(false);
const scopeKind = ref<"self" | "team" | "all">("self");
const scopeLabel = ref("");
const restricted = computed(() => scopeKind.value !== "all");
const dataRevision = ref(0);
async function loadScope() {
  const p = await feePermissions();
  if (!["self", "team", "all"].includes(p.scope)) {
    throw new Error("数据权限服务版本不匹配，请刷新后重试。");
  }
  admin.value = p.canManage && props.audience === "manage";
  scopeKind.value = p.scope;
  scopeLabel.value = p.scopeLabel;
  types.value = p.types;
}
const types = ref<Record<string, string>>({});
const busy = ref(false);
const error = ref("");
const month = ref("");
const project = ref("");
const grain = ref("sku");
const search = ref("");
const feeType = ref("");
const group = ref("");
const warehouse = ref("");
const owner = ref("");
const page = ref(1);
const total = ref(0);
const amount = ref<string | null>("0.00");
const missingAmounts = ref(0);
const rows = ref<FeeLine[]>([]);
const imports = ref<FeeBatch[]>([]);
const current = ref<FeeBatch>();
const preview = ref(false);
const acknowledge = ref(false);
const dashboard = ref<FeeDashboard>();
const uploading = ref(false);
const uploadOpen = ref(false);
const fileInput = ref<HTMLInputElement>();
const selectedFile = ref<File>();
const lastMonth = new Date(
  new Date().getFullYear(),
  new Date().getMonth() - 1,
  1
);
const importMonth = ref(
  `${lastMonth.getFullYear()}-${String(lastMonth.getMonth() + 1).padStart(2, "0")}`
);
const importProject = ref("亚马逊");
const adjustment = ref<FeeLine>();
const editAmount = ref(0);
const editQuantity = ref<number>();
const editReason = ref("");
const issuePage = ref(1);
const sourceOpen = ref(false);
const sourceTitle = ref("");
const sourceRows = ref<{ column: number; value: unknown; formula: string }[]>(
  []
);
const historyOpen = ref(false);
const historyRows = ref<object[]>([]);
async function openSource(row: FeeLine) {
  try {
    const data = await feeLineSource(row.id);
    sourceTitle.value = `${data.sheet} · 第${data.sourceRow}行`;
    sourceRows.value = data.source.values.map((value, i) => ({
      column: i + 1,
      value,
      formula: data.source.formulas[String(i + 1)] || ""
    }));
    sourceOpen.value = true;
  } catch (e) {
    error.value = message(e);
  }
}
async function openHistory() {
  if (!current.value) return;
  try {
    historyRows.value = (await feeAdjustments(current.value.id)).items.map(
      r => ({
        ...r,
        before: JSON.stringify(r.before),
        after: JSON.stringify(r.after)
      })
    );
    historyOpen.value = true;
  } catch (e) {
    error.value = message(e);
  }
}
const issueRows = computed(() =>
  (current.value?.issues || []).slice(
    (issuePage.value - 1) * 20,
    issuePage.value * 20
  )
);
const money = (v: unknown) =>
  v == null
    ? "—"
    : Number(v).toLocaleString("zh-CN", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2
      });
const labels: Record<string, string> = {
  draft: "待核对",
  confirmed: "已确认生效",
  superseded: "已被新版替代"
};
function message(e: unknown) {
  const r = e as {
    response?: { data?: { detail?: string } };
    message?: string;
  };
  return r.response?.data?.detail || r.message || "操作失败，请刷新重试";
}
const params = () => ({
  month: preview.value ? "" : month.value,
  project: preview.value ? "" : project.value,
  batch_id: preview.value ? current.value?.id : "",
  grain: grain.value,
  q: search.value,
  fee_type: feeType.value,
  group: group.value,
  warehouse: warehouse.value,
  owner: owner.value,
  page: page.value
});
async function loadLines() {
  const result = await feeLines(params());
  rows.value = result.items;
  total.value = result.total;
  amount.value = result.amount;
  missingAmounts.value = result.missingAmounts;
}
async function refresh() {
  busy.value = true;
  error.value = "";
  try {
    await loadScope();
    const [data] = await Promise.all([feeDashboard(params()), loadLines()]);
    dashboard.value = data;
    dataRevision.value++;
    if (admin.value) imports.value = (await feeImports()).items;
  } catch (e) {
    error.value = message(e);
    dashboard.value = undefined;
    rows.value = [];
    total.value = 0;
    dataRevision.value++;
  } finally {
    busy.value = false;
  }
}
async function applyFilters() {
  page.value = 1;
  await refresh();
}
async function changeGrain() {
  group.value = "";
  owner.value = "";
  warehouse.value = "";
  search.value = "";
  await applyFilters();
}
async function download(endpoint: string, name: string, filters = {}) {
  try {
    const blob = await feeDownload(endpoint, filters);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (e) {
    error.value = message(e);
  }
}
function choose(event: Event) {
  selectedFile.value = (event.target as HTMLInputElement).files?.[0];
}
async function upload() {
  if (!selectedFile.value) return;
  uploading.value = true;
  error.value = "";
  try {
    const data = new FormData();
    data.append("month", importMonth.value);
    data.append("project", importProject.value);
    data.append("file", selectedFile.value);
    current.value = await feeUpload(data);
    acknowledge.value = false;
    issuePage.value = 1;
    uploadOpen.value = false;
    preview.value = false;
    tab.value = "imports";
    imports.value = (await feeImports()).items;
    if (current.value.status === "confirmed") {
      month.value = current.value.month;
      project.value = current.value.project;
      await refresh();
      tab.value = "dashboard";
      ElMessage.success(
        current.value.sourceRestored
          ? "原文件已补回，已确认费用与分析展示已刷新，未新增批次"
          : "该文件已确认生效，已刷新费用展示，未重复导入"
      );
    } else if (current.value.status === "superseded") {
      ElMessage.success("已找到历史版本，补回原文件不会替换当前生效版本");
    } else {
      ElMessage.success("已解析并保存为待核对版本，请核对确认后计入正式统计");
    }
  } catch (e) {
    error.value = message(e);
  } finally {
    uploading.value = false;
  }
}
async function openBatch(row: FeeBatch) {
  if (preview.value) await stopPreview();
  current.value = await feeImportDetail(row.id);
  acknowledge.value = false;
  issuePage.value = 1;
}
async function previewBatch() {
  if (!current.value) return;
  preview.value = true;
  tab.value = "dashboard";
  page.value = 1;
  search.value = "";
  feeType.value = "";
  group.value = "";
  owner.value = "";
  warehouse.value = "";
  await refresh();
}
async function stopPreview() {
  preview.value = false;
  await refresh();
}
async function confirmBatch() {
  if (!current.value) return;
  try {
    await ElMessageBox.confirm(
      `确认${current.value.month} ${current.value.project}费用 ${money(current.value.summary.skuTotal)} 元？同月同项目已有有效版本将被替代，历史保留。`,
      "确认月度费用",
      { confirmButtonText: "确认入库并生效", cancelButtonText: "继续核对" }
    );
  } catch {
    return;
  }
  busy.value = true;
  try {
    current.value = await feeConfirm(current.value, acknowledge.value);
    preview.value = false;
    month.value = current.value.month;
    project.value = current.value.project;
    ElMessage.success("费用已确认生效");
    await refresh();
  } catch (e) {
    error.value = message(e);
  } finally {
    busy.value = false;
  }
}
function openEdit(row: FeeLine) {
  adjustment.value = row;
  editAmount.value = Number(row.amount || 0);
  editQuantity.value = row.quantity == null ? undefined : Number(row.quantity);
  editReason.value = "";
}
async function saveEdit() {
  if (!current.value || !adjustment.value) return;
  try {
    current.value = await feeAdjust(current.value, adjustment.value.id, {
      amount: editAmount.value,
      quantity: editQuantity.value ?? null,
      reason: editReason.value
    });
    adjustment.value = undefined;
    acknowledge.value = false;
    await refresh();
  } catch (e) {
    error.value = message(e);
  }
}
onMounted(async () => {
  await refresh();
});
</script>
<template>
  <div class="warehouse-fees studio-page">
    <PageHeader
      :title="pageTitle"
      :subtitle="[pageSubtitle, scopeLabel].filter(Boolean).join(' · ')"
    >
      <template #default
        ><el-button class="studio-ghost" :loading="busy" @click="refresh"
          >刷新</el-button
        ><el-button
          v-if="admin"
          class="studio-primary"
          @click="uploadOpen = true"
          >导入月度费用</el-button
        ></template
      >
    </PageHeader>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-alert
      v-if="dashboard?.scopeNote"
      :title="dashboard.scopeNote"
      type="info"
      :closable="false"
      show-icon
    />
    <el-alert
      v-for="warning in dashboard?.warnings || []"
      :key="warning"
      :title="warning"
      type="warning"
      :closable="false"
      show-icon
    />
    <el-alert
      v-if="preview && current"
      :title="`正在预览 ${current.month} ${current.project} 的${labels[current.status]}版本，预览不改变正式统计。`"
      type="warning"
      :closable="false"
      ><el-button class="studio-ghost" @click="stopPreview"
        >退出预览</el-button
      ></el-alert
    >
    <SectionCard
      title="查询范围"
      subtitle="金额单位：元。SKU与组别是独立核对口径，不叠加汇总；原表空白保持为空。"
    >
      <div class="fee-filters">
        <el-date-picker
          v-model="month"
          type="month"
          value-format="YYYY-MM"
          placeholder="全部月份"
          aria-label="费用月份"
          :disabled="preview"
          @change="applyFilters"
        />
        <el-select
          v-model="project"
          clearable
          placeholder="全部项目"
          aria-label="项目"
          :disabled="preview"
          @change="applyFilters"
          ><el-option
            v-for="p in dashboard?.projects"
            :key="p"
            :value="p"
            :label="p"
        /></el-select>
      </div>
    </SectionCard>
    <el-tabs v-model="tab">
      <el-tab-pane
        :label="audience === 'operations' ? '负责人费用与提醒' : '费用看板'"
        name="dashboard"
      >
        <template v-if="dashboard">
          <MetricGrid
            ><MetricCard
              :label="
                insightOwner
                  ? `${insightOwner} · 总费用`
                  : restricted
                    ? '可见作业已知费用'
                    : '原表总费用'
              "
              :value="money(headlineFees?.total ?? null)"
              unit="元" /><MetricCard
              :label="
                insightOwner
                  ? '负责人入库费用'
                  : restricted
                    ? '可见入库费用'
                    : '原表入库费用'
              "
              :value="money(headlineFees?.inbound ?? null)"
              unit="元" /><MetricCard
              :label="
                insightOwner
                  ? '负责人出库费用'
                  : restricted
                    ? '可见出库费用'
                    : '原表出库费用'
              "
              :value="money(headlineFees?.outbound ?? null)"
              unit="元" /><MetricCard
              :label="
                insightOwner
                  ? '负责人延长在仓费'
                  : restricted
                    ? '可见延长在仓费'
                    : '原表延长在仓费'
              "
              :value="money(headlineFees?.storage ?? null)"
              unit="元"
              caption="已包含在入库相关费用中"
          /></MetricGrid>
          <p v-if="insightOwner" class="fee-note">
            {{ personalFees?.note || "正在读取负责人费用…" }}
          </p>
          <el-empty
            v-if="!dashboard.skuCount"
            :description="
              restricted
                ? '暂无可确认归属的数据，请管理员核实个人负责人及部门组长配置。'
                : '暂无已确认费用，请导入并核对确认。'
            "
          />
          <FeeInsights
            v-if="dashboard.skuCount && tab === 'dashboard'"
            :key="dataRevision"
            v-model:owner="insightOwner"
            :filters="{
              month: preview ? '' : month,
              project: preview ? '' : project,
              batch_id: preview ? current?.id : ''
            }"
            @summary="personalFees = $event"
            @drill="openActivity"
          />
          <el-collapse
            ><el-collapse-item
              :title="
                restricted
                  ? '可见作业费用构成与组别汇总'
                  : '原表费用构成与组别汇总（保留原口径）'
              "
              name="original"
              ><FeeCharts
                v-if="dashboard.skuCount"
                :data="dashboard" /></el-collapse-item
          ></el-collapse>
          <el-collapse
            ><el-collapse-item
              title="各费用类型汇总与月度变化"
              name="fee-totals"
              ><SectionCard
                title="费用项目明细"
                subtitle="按费用类型比较计费数量与平均单位费用，不跨作业类型合并单位成本。环比需选择单个月份并存在上月有效数据。数量影响按上月平均单位费用计算，剩余差额为平均单位费用及商品结构影响，不直接认定为收费涨价。"
              >
                <el-table :data="dashboard.byType" class="studio-table"
                  ><el-table-column
                    prop="name"
                    label="费用类型"
                    min-width="120"
                  /><el-table-column label="金额（元）" min-width="140"
                    ><template #default="{ row }">{{
                      money(row.amount)
                    }}</template></el-table-column
                  ><el-table-column label="计费数量" min-width="140"
                    ><template #default="{ row }">{{
                      money(row.quantity)
                    }}</template></el-table-column
                  >
                  <el-table-column label="平均单位费用（元）" min-width="165"
                    ><template #default="{ row }">{{
                      money(row.unitAmount)
                    }}</template></el-table-column
                  >
                  <el-table-column label="上月费用（元）" min-width="140"
                    ><template #default="{ row }">{{
                      money(row.previousAmount)
                    }}</template></el-table-column
                  >
                  <el-table-column label="费用变化（元）" min-width="140"
                    ><template #default="{ row }">{{
                      money(row.changeAmount)
                    }}</template></el-table-column
                  >
                  <el-table-column label="数量变化影响（元）" min-width="170"
                    ><template #default="{ row }">{{
                      money(row.quantityImpact)
                    }}</template></el-table-column
                  >
                  <el-table-column
                    label="平均单位费用及结构影响（元）"
                    min-width="235"
                    ><template #default="{ row }">{{
                      money(row.unitImpact)
                    }}</template></el-table-column
                  >
                  <el-table-column label="操作"
                    ><template #default="{ row }"
                      ><el-button
                        class="studio-ghost"
                        @click="
                          feeType =
                            Object.keys(types).find(
                              k => types[k] === row.name
                            ) || '';
                          grain = 'sku';
                          tab = 'lines';
                          applyFilters();
                        "
                        >查看明细</el-button
                      ></template
                    ></el-table-column
                  ></el-table
                >
              </SectionCard></el-collapse-item
            ></el-collapse
          >
        </template>
      </el-tab-pane>
      <el-tab-pane
        :label="
          audience === 'warehouse' ? '仓库作业费用与核对' : '作业与成本分析'
        "
        name="activities"
      >
        <ActivityAnalysis
          v-if="tab === 'activities'"
          :key="dataRevision"
          :audience="audience"
          :filters="{
            month: String(activityDrill.month || (preview ? '' : month)),
            project: String(activityDrill.project || (preview ? '' : project)),
            batch_id: preview ? current?.id : ''
          }"
          :initial="activityDrill"
          @clear="activityDrill = {}"
        />
      </el-tab-pane>
      <el-tab-pane label="汇总 / 按SKU打包费" name="source">
        <SectionCard title="原表数据"
          ><SourceSheets :key="dataRevision" :filters="params()"
        /></SectionCard>
      </el-tab-pane>
      <el-tab-pane label="费用核算明细" name="lines">
        <SectionCard
          title="费用台账"
          :subtitle="`已知金额合计（全部页）：${money(amount)} 元，共${total}条，${missingAmounts}条未提供费用。空白金额不当作0元。`"
        >
          <div class="fee-filters">
            <el-select
              v-model="grain"
              aria-label="统计层级"
              @change="changeGrain"
              ><el-option label="SKU月度费用" value="sku" /><el-option
                label="组别月度费用"
                value="group"
            /></el-select>
            <el-input
              v-if="grain !== 'group'"
              v-model="search"
              placeholder="SKU，可用空格或逗号批量搜索"
              aria-label="SKU搜索"
              clearable
              @keyup.enter="applyFilters"
            />
            <el-select
              v-model="feeType"
              clearable
              placeholder="全部费用类型"
              aria-label="费用类型"
              @change="applyFilters"
              ><el-option
                v-for="(name, key) in types"
                :key="key"
                :label="name"
                :value="key"
            /></el-select>
            <el-input
              v-if="grain !== 'sku'"
              v-model="group"
              placeholder="组别（精确）"
              aria-label="组别"
              @keyup.enter="applyFilters"
            />
            <el-input
              v-if="grain === 'document'"
              v-model="warehouse"
              placeholder="仓库（精确）"
              aria-label="仓库"
              @keyup.enter="applyFilters"
            />
            <el-input
              v-if="grain === 'document'"
              v-model="owner"
              placeholder="负责人（原表完整值）"
              aria-label="负责人"
              @keyup.enter="applyFilters"
            />
            <el-button class="studio-primary" @click="applyFilters"
              >查询</el-button
            ><el-button
              class="studio-ghost"
              @click="download('export', '月度仓库打包费用明细.xlsx', params())"
              >下载筛选明细</el-button
            >
          </div>
          <el-alert
            v-if="grain === 'sku'"
            title="SKU月度费用沿用原表核算结果，不额外分摊组别费用。原表未提供的SKU负责人、仓库归属不自动推断，可切换单据明细查看已有记录。"
            type="info"
            :closable="false"
          />
          <el-table v-loading="busy" :data="rows" class="studio-table">
            <el-table-column
              prop="month"
              label="费用月份"
              min-width="110"
            /><el-table-column prop="project" label="项目" min-width="100" />
            <el-table-column
              prop="sku"
              label="SKU"
              min-width="150"
            /><el-table-column
              prop="feeName"
              label="费用类型"
              min-width="110"
            /><el-table-column
              prop="group"
              label="组别"
              min-width="150"
            /><el-table-column
              prop="owner"
              label="负责人"
              min-width="140"
            /><el-table-column
              prop="warehouse"
              label="仓库"
              min-width="130"
            /><el-table-column
              prop="quantity"
              label="数量"
              min-width="100"
            /><el-table-column label="金额（元）" min-width="120"
              ><template #default="{ row }">{{
                money(row.amount)
              }}</template></el-table-column
            ><el-table-column label="单个费用（元）" min-width="140"
              ><template #default="{ row }">{{
                money(row.unitAmount)
              }}</template></el-table-column
            ><el-table-column
              prop="businessDate"
              label="业务日期"
              min-width="170"
            /><el-table-column
              prop="documentNo"
              label="单据号"
              min-width="150"
            /><el-table-column label="原表位置" min-width="160"
              ><template #default="{ row }"
                ><el-button class="studio-ghost" @click="openSource(row)"
                  >{{ row.sheet }} · 第{{ row.sourceRow }}行</el-button
                ></template
              ></el-table-column
            ><el-table-column
              v-if="
                preview && current?.status === 'draft' && grain !== 'document'
              "
              label="核对调整"
              width="110"
              ><template #default="{ row }"
                ><el-button class="studio-ghost" @click="openEdit(row)"
                  >调整费用</el-button
                ></template
              ></el-table-column
            >
          </el-table>
          <el-pagination
            v-model:current-page="page"
            :page-size="50"
            :total="total"
            layout="total, prev, pager, next"
            @current-change="loadLines"
          />
        </SectionCard>
      </el-tab-pane>
      <el-tab-pane v-if="admin" label="导入记录与核对" name="imports">
        <SectionCard
          title="导入记录"
          subtitle="最近100个导入批次。同一文件同月同项目重复上传会返回原记录。新版确认前，旧版继续生效。"
        >
          <el-table :data="imports" class="studio-table"
            ><el-table-column
              prop="month"
              label="月份"
              width="110"
            /><el-table-column prop="project" label="项目" /><el-table-column
              prop="filename"
              label="文件"
              min-width="240"
            /><el-table-column label="状态"
              ><template #default="{ row }">{{
                labels[row.status]
              }}</template></el-table-column
            ><el-table-column prop="createdBy" label="导入人" /><el-table-column
              label="操作"
              ><template #default="{ row }"
                ><el-button class="studio-ghost" @click="openBatch(row)"
                  >查看核对</el-button
                ></template
              ></el-table-column
            ></el-table
          >
        </SectionCard>
        <SectionCard
          v-if="current"
          :title="`${current.month} ${current.project} · ${labels[current.status]}`"
          :subtitle="current.filename"
        >
          <MetricGrid plain
            ><MetricCard
              label="原表总额"
              :value="money(current.summary.declaredTotal)" /><MetricCard
              label="SKU费用合计"
              :value="money(current.summary.skuTotal)" /><MetricCard
              label="组别费用合计"
              :value="money(current.summary.groupTotal)" /><MetricCard
              label="需核对提示"
              :value="current.summary.warningCount"
          /></MetricGrid>
          <el-alert
            :type="
              current.summary.balanced && !current.summary.blockingErrors
                ? 'success'
                : 'error'
            "
            :title="
              current.summary.balanced && !current.summary.blockingErrors
                ? '金额核对一致。请继续检查下方原表异常提示。'
                : '存在金额差异或必填错误，暂不能确认。请核对调整或修正文件重新导入。'
            "
            :closable="false"
          />
          <el-table :data="current.summary.byType" class="studio-table"
            ><el-table-column prop="name" label="费用类型" /><el-table-column
              label="SKU费用"
              ><template #default="{ row }">{{
                money(row.skuAmount)
              }}</template></el-table-column
            ><el-table-column label="组别费用"
              ><template #default="{ row }">{{
                money(row.groupAmount)
              }}</template></el-table-column
            ><el-table-column label="差额"
              ><template #default="{ row }">{{
                money(row.difference)
              }}</template></el-table-column
            ></el-table
          >
          <div class="fee-actions">
            <el-button class="studio-ghost" @click="previewBatch"
              >查看此版看板及明细</el-button
            ><el-button
              class="studio-ghost"
              @click="
                download(`imports/${current.id}/source`, current.filename)
              "
              >下载原文件</el-button
            >
            <el-button class="studio-ghost" @click="openHistory"
              >查看调整记录</el-button
            >
          </div>
          <el-table :data="issueRows" class="studio-table"
            ><el-table-column
              prop="sheet"
              label="工作表"
              min-width="150" /><el-table-column
              prop="row"
              label="原行号"
              width="90" /><el-table-column
              prop="message"
              label="需核对内容"
              min-width="400" /></el-table
          ><el-pagination
            v-model:current-page="issuePage"
            :page-size="20"
            :total="current.issues.length"
            layout="total, prev, pager, next"
          />
          <template v-if="current.status === 'draft'"
            ><el-checkbox v-model="acknowledge"
              >已核对原表异常；缺少明细费用的项目保留原汇总，不自动分摊。</el-checkbox
            >
            <div class="fee-actions">
              <el-button
                class="studio-primary"
                :loading="busy"
                :disabled="
                  !current.summary.balanced ||
                  !!current.summary.blockingErrors ||
                  (!!current.summary.warningCount && !acknowledge)
                "
                @click="confirmBatch"
                >确认入库并生效</el-button
              >
            </div></template
          >
        </SectionCard>
      </el-tab-pane>
    </el-tabs>
    <el-drawer
      v-model="sourceOpen"
      :title="sourceTitle"
      class="studio-drawer"
      size="min(780px, 96vw)"
      ><p>原文件缓存值与公式，仅供追溯。调整不会覆盖原文件。</p>
      <el-table :data="sourceRows" class="studio-table"
        ><el-table-column
          prop="column"
          label="列号"
          width="80" /><el-table-column
          prop="value"
          label="原始值"
          min-width="180" /><el-table-column
          prop="formula"
          label="原公式"
          min-width="220" /></el-table
    ></el-drawer>
    <el-dialog
      v-model="historyOpen"
      title="费用调整记录"
      class="studio-dialog"
      width="min(960px, 96vw)"
      ><el-table :data="historyRows" class="studio-table"
        ><el-table-column
          prop="createdAt"
          label="时间"
          min-width="170" /><el-table-column
          prop="actorId"
          label="操作人ID"
          width="100" /><el-table-column
          prop="before"
          label="调整前"
          min-width="200" /><el-table-column
          prop="after"
          label="调整后"
          min-width="200" /><el-table-column
          prop="reason"
          label="原因"
          min-width="180" /></el-table
    ></el-dialog>
    <el-dialog
      v-model="uploadOpen"
      title="导入月度仓库打包费用"
      class="studio-dialog"
      width="min(640px, 94vw)"
      :close-on-click-modal="!uploading"
      :show-close="!uploading"
    >
      <el-form label-position="top"
        ><el-form-item label="费用所属月份"
          ><el-date-picker
            v-model="importMonth"
            type="month"
            value-format="YYYY-MM"
            aria-label="导入费用月份" /></el-form-item
        ><el-form-item label="项目"
          ><el-input
            v-model="importProject"
            maxlength="100"
            aria-label="导入项目" /></el-form-item
        ><el-form-item label="费用文件（xlsx，不超过30MB）"
          ><input
            ref="fileInput"
            type="file"
            accept=".xlsx"
            aria-label="选择费用文件"
            @change="choose" /></el-form-item
      ></el-form>
      <p>
        支持当前12工作表的月度打包费格式，以及标准导入模板。导入后先预览核对，确认后才计入全员看板。
      </p>
      <el-button
        class="studio-ghost"
        @click="download('template', '月度仓库打包费用导入模板.xlsx')"
        >下载标准导入模板</el-button
      ><el-alert
        v-if="uploading"
        title="正在解析并核对费用，请勿重复上传。"
        type="info"
        :closable="false"
      />
      <template #footer
        ><el-button :disabled="uploading" @click="uploadOpen = false"
          >取消</el-button
        ><el-button
          class="studio-primary"
          :loading="uploading"
          :disabled="!selectedFile || !importMonth || !importProject"
          @click="upload"
          >解析并预览</el-button
        ></template
      >
    </el-dialog>
    <el-dialog
      :model-value="!!adjustment"
      title="核对费用调整"
      class="studio-dialog"
      width="min(520px, 94vw)"
      @close="adjustment = undefined"
      ><el-form label-position="top"
        ><el-form-item label="金额"
          ><el-input-number v-model="editAmount" :precision="2" /></el-form-item
        ><el-form-item label="数量（可留空）"
          ><el-input-number
            v-model="editQuantity"
            :precision="2" /></el-form-item
        ><el-form-item label="调整原因"
          ><el-input
            v-model="editReason"
            type="textarea"
            maxlength="1000" /></el-form-item
      ></el-form>
      <p>保留原文件及调整前后记录。调整后重新核对合计，不改原始单据。</p>
      <template #footer
        ><el-button
          class="studio-primary"
          :disabled="!editReason.trim()"
          @click="saveEdit"
          >保存调整</el-button
        ></template
      ></el-dialog
    >
  </div>
</template>
<style scoped>
.warehouse-fees {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
}
.fee-note {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  margin: 0;
}
.fee-filters,
.fee-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  margin-block: 12px;
}
.fee-filters > :deep(.el-input),
.fee-filters > :deep(.el-select) {
  width: 240px;
}
:deep(.el-tab-pane) {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
</style>
