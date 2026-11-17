<script setup lang="ts">
import {
  onMounted,
  onActivated,
  onDeactivated,
  onBeforeUnmount,
  reactive,
  ref,
  watch
} from "vue";
import { useRoute, useRouter } from "vue-router";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import {
  listAutomationJobs,
  statusLabels,
  statusTones,
  type AutomationJob
} from "@/api/fba-automation";
import { submissionState } from "./submission-state";
import { manualInvoiceState } from "./detail-state";
import { listPath, listQuery, readListQuery } from "./list-location";

defineOptions({ name: "FbaAutomation" });
const router = useRouter();
const route = useRoute();
const initial = readListQuery(route.query);
const filters = reactive(initial);
const dates = ref<[string, string] | null>(
  initial.start && initial.end ? [initial.start, initial.end] : null
);
const items = ref<AutomationJob[]>([]);
const total = ref(0);
const loading = ref(false);
const error = ref("");
let active = false;
let sequence = 0;
let timer: ReturnType<typeof setTimeout> | undefined;

function stop() {
  active = false;
  sequence++;
  clearTimeout(timer);
}
function schedule() {
  clearTimeout(timer);
  if (active)
    timer = setTimeout(() => {
      if (!document.hidden) void load(false);
      else schedule();
    }, 5000);
}
async function load(mask = true) {
  const seq = ++sequence;
  if (mask) loading.value = true;
  try {
    // URL 保存已查询条件；输入框尚未提交的改动不影响轮询或详情返回。
    const applied = readListQuery(route.query);
    const data = await listAutomationJobs({
      ...applied,
      serial: applied.serial || undefined,
      shop: applied.shop || undefined,
      status: applied.status || undefined,
      start: applied.start || undefined,
      end: applied.end || undefined
    });
    if (!active || seq !== sequence) return;
    items.value = data.items;
    total.value = data.total;
    error.value = "";
  } catch (e: any) {
    if (active && seq === sequence) {
      const detail = e?.response?.data?.detail;
      error.value =
        typeof detail === "string"
          ? detail
          : detail?.message || "任务查询失败，请刷新重试";
    }
  } finally {
    if (seq === sequence) {
      loading.value = false;
      schedule();
    }
  }
}
function search() {
  filters.page = 1;
  applyQuery();
}
function applyQuery() {
  const target = {
    path: listPath,
    query: listQuery({
      ...filters,
      start: dates.value?.[0] || "",
      end: dates.value?.[1] || ""
    })
  };
  if (router.resolve(target).fullPath === route.fullPath) void load();
  else void router.replace(target);
}
watch(
  () => route.query,
  () => {
    if (route.path !== listPath) return;
    const state = readListQuery(route.query);
    Object.assign(filters, state);
    dates.value = state.start && state.end ? [state.start, state.end] : null;
    if (active) void load();
  }
);
function activate() {
  if (!active) {
    active = true;
    void load();
  }
}
function show(row: AutomationJob) {
  void router.push({
    path:
      row.recordType === "request"
        ? "/fba-automation/requests/" + row.eventId
        : "/fba-automation/jobs/" + row.jobId,
    query: listQuery(readListQuery(route.query))
  });
}
function formatTime(value: string | null) {
  return value ? value.replace("T", " ").slice(0, 19) : "尚未执行";
}
function recordState(row: AutomationJob) {
  if (row.recordType === "request")
    return submissionState(row.manualRun, row.step);
  if (row.relatedManualRun)
    return submissionState(row.relatedManualRun, row.step, "job");
  const manualInvoice = manualInvoiceState(row);
  return {
    label: statusLabels[row.status],
    tone: statusTones[row.status],
    step:
      manualInvoice?.step ||
      (row.manualRun ? submissionState(row.manualRun).step : row.step),
    warehouse:
      row.artifacts?.warehouses?.join("、") ||
      manualInvoice?.warehouse ||
      "尚未取得仓库代码",
    shipment:
      row.shipmentCodes.join("、") ||
      manualInvoice?.shipment ||
      (row.manualRun?.confirmationNeedsReview
        ? "确认结果待核实"
        : "尚未取得货件号")
  };
}
onMounted(activate);
onActivated(activate);
onDeactivated(stop);
onBeforeUnmount(stop);
</script>

<template>
  <div class="automation-page">
    <PageHeader
      title="FBA 自动服务提交记录"
      icon="ri/task-line"
      subtitle="查看未接单原因，以及货件、箱标、发票和审批评论的执行结果"
    >
      <el-button class="studio-ghost" :loading="loading" @click="load()"
        >刷新</el-button
      >
    </PageHeader>
    <NoticeBar
      v-if="error"
      tone="danger"
      title="查询未完成"
      :description="error"
    />
    <SectionCard
      title="提交与任务"
      :subtitle="'共 ' + total + ' 条，按最近更新时间排序'"
      variant="strong"
      flush
    >
      <template #extra>
        <span class="muted">每 5 秒更新当前页</span>
      </template>
      <form class="filters" @submit.prevent="search">
        <el-input
          v-model="filters.serial"
          placeholder="审批编号"
          aria-label="审批编号"
          clearable
        />
        <el-input
          v-model="filters.shop"
          placeholder="店铺"
          aria-label="店铺"
          clearable
        />
        <el-select
          v-model="filters.status"
          placeholder="提交/任务状态"
          aria-label="提交/任务状态"
          clearable
        >
          <el-option
            v-for="(label, value) in statusLabels"
            :key="value"
            :label="value === 'REJECTED' ? '提交未接单' : label"
            :value="value"
          />
        </el-select>
        <el-date-picker
          v-model="dates"
          type="daterange"
          value-format="YYYY-MM-DD"
          start-placeholder="开始日期"
          end-placeholder="结束日期"
          aria-label="接收日期范围"
        />
        <el-button class="studio-primary" native-type="submit">查询</el-button>
      </form>
      <div v-loading="loading" :inert="loading ? true : undefined">
        <el-table :data="items" class="studio-table" @row-dblclick="show">
          <el-table-column label="审批 / 店铺" min-width="180">
            <template #default="{ row }">
              <div>{{ row.serialNumber }}</div>
              <div class="muted">{{ row.shopName }}</div>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="150">
            <template #default="{ row }"
              ><StatusBadge :tone="recordState(row).tone">{{
                recordState(row).label
              }}</StatusBadge>
              <div
                v-if="row.recordType === 'request' && row.manualRun"
                class="muted"
              >
                原提交未接单
              </div>
              <div v-else-if="row.relatedManualRun" class="muted">
                {{ row.status === "MANUAL_TAKEN_OVER" ? "原任务已转人工" : "原自动任务失败" }}
              </div>
            </template>
          </el-table-column>
          <el-table-column
            label="当前步骤"
            :formatter="row => recordState(row).step"
            min-width="230"
            show-overflow-tooltip
          />
          <el-table-column label="入仓仓库" min-width="150">
            <template #default="{ row }">{{
              recordState(row).warehouse
            }}</template>
          </el-table-column>
          <el-table-column label="货件" min-width="160">
            <template #default="{ row }">{{
              recordState(row).shipment
            }}</template>
          </el-table-column>
          <el-table-column label="最近更新" width="185">
            <template #default="{ row }">{{
              formatTime(row.updatedAt)
            }}</template>
          </el-table-column>
          <el-table-column label="操作" width="90" fixed="right">
            <template #default="{ row }"
              ><el-button text class="row-action" @click="show(row)"
                >查看</el-button
              ></template
            >
          </el-table-column>
          <template #empty
            ><EmptyState
              size="compact"
              title="没有匹配的提交记录"
              description="调整筛选条件，或等待调用方提交审批编号及原件"
          /></template>
        </el-table>
        <div class="pagination">
          <el-pagination
            v-model:current-page="filters.page"
            v-model:page-size="filters.pageSize"
            :page-sizes="[10, 20, 50]"
            :total="total"
            layout="total, sizes, prev, pager, next"
            @current-change="applyQuery"
            @size-change="search"
          />
        </div>
      </div>
    </SectionCard>
  </div>
</template>

<style scoped lang="scss">
.automation-page {
  display: grid;
  gap: 16px;
  color: var(--ink-body);
  font-size: var(--text-base);
}
.filters {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  padding: 16px;
  align-items: center;
}
.filters :deep(.el-input),
.filters :deep(.el-select) {
  width: 170px;
}
.filters :deep(.el-date-editor) {
  width: 270px;
  flex-grow: 0;
}
.muted {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.pagination {
  display: flex;
  justify-content: flex-end;
  padding: 16px;
  overflow: auto;
}
.row-action {
  color: var(--ink-muted);
}
:deep(.el-table__empty-text) {
  width: 100%;
  line-height: normal;
}
@media (max-width: 600px) {
  .filters :deep(.el-input),
  .filters :deep(.el-select),
  .filters :deep(.el-date-editor) {
    width: 100%;
  }
}
</style>
