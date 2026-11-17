<script setup lang="ts">
import { saveDownloadedFile } from "./download-feedback";
import "./clearance-ui.scss";
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { emitter } from "@/utils/mitt";
import { http } from "@/utils/http";
import { ElMessage, ElMessageBox } from "element-plus";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import Process from "./Process.vue";
import Ledger from "./Ledger.vue";
import OwnerWorkspace from "./OwnerWorkspace.vue";
import RetentionCosts from "./RetentionCosts.vue";
import RetentionLedger from "./RetentionLedger.vue";
import DailyResources from "./DailyResources.vue";
import MonthlyComparison from "./MonthlyComparison.vue";
import {
  clearanceWorkspace,
  clearanceHistory,
  pendingClearance,
  createClearanceDraft,
  cancelClearance,
  myPlanTasks,
  clearanceError,
  type ClearanceResult,
  type PlanTask
} from "@/api/procurement-clearance";

defineOptions({ name: "ProcurementClearanceIndex" });
const route = useRoute();
const router = useRouter();
const canManage = ref(false);
const ownerRoute = computed(() => route.path.startsWith("/clearance-plans"));
const ready = ref(false);
const busy = ref(false);
const exporting = ref(false);
const inventoryFiles = [
  { key: "multi", name: "多平台" },
  { key: "australia", name: "澳洲" },
  { key: "amazon", name: "亚马逊" },
  { key: "distribution", name: "铺货" }
];
async function downloadInventory(scope: "all" | "aged120", target: string) {
  if (exporting.value) return;
  const file = inventoryFiles.find(f => f.key === target);
  if (target !== "all" && !file) return;
  exporting.value = true;
  try {
    const blob = await http.request<Blob>(
      "get",
      "/api/procurement-clearance/daily-inventory/export-all",
      { params: { scope, target }, responseType: "blob", timeout: 120000 }
    );
    await saveDownloadedFile(
      blob,
      file
        ? `${file.name}${scope === "aged120" ? "清仓文件" : "总库存文件"}.xlsx`
        : scope === "aged120"
          ? "每日超120天库存分析.zip"
          : "每日完整库存分析.zip"
    );
  } catch (e) {
    ElMessage.error(clearanceError(e));
  } finally {
    exporting.value = false;
  }
}
const error = ref("");
const records = ref<ClearanceResult[]>([]);
const pending = ref<ClearanceResult[]>([]);
const tasks = ref<PlanTask[]>([]);
const ownerPanel = ref<{ refresh: () => Promise<void> }>();
const resourcesPanel = ref<InstanceType<typeof DailyResources>>();
const resourcesHost = ref<HTMLElement>();
const page = ref(1);
const pendingPage = ref(1);
const total = ref(0);
const pendingTotal = ref(0);
const recordId = computed(() =>
  typeof route.query.record === "string" ? route.query.record : ""
);
const taskId = computed(() =>
  typeof route.query.task === "string" ? route.query.task : ""
);
const processing = computed(() => !!recordId.value || !!taskId.value);
const activeTab = computed({
  get: () =>
    route.query.view === "monthly" && canManage.value && !ownerRoute.value
      ? "monthly"
      : route.query.view === "costs"
        ? "costs"
        : ["ledger", "exceptions"].includes(String(route.query.view))
          ? "ledger"
          : route.query.view === "todo"
            ? "todo"
            : route.query.view === "manage" &&
                canManage.value &&
                !ownerRoute.value
              ? "manage"
              : "ledger",
  set: value => {
    void router.replace({ path: route.path, query: { view: value } });
  }
});
const waitingTasks = computed(() =>
  tasks.value.filter(t => !["submitted", "finalized"].includes(t.status))
);
const tabs = computed(() =>
  ownerRoute.value
    ? [
        { value: "ledger", label: "每日库存与方案" },
        { value: "costs", label: "延长费用与预测" },
        { value: "todo", label: "流程待办", count: waitingTasks.value.length }
      ]
    : [
        { value: "ledger", label: "每日库存与方案" },
        ...(!ownerRoute.value
          ? [{ value: "manage", label: "管理", disabled: !canManage.value }]
          : []),
        { value: "costs", label: "延长费用与预测" },
        ...(canManage.value
          ? [{ value: "monthly", label: "月度审批对比" }]
          : []),
        {
          value: "todo",
          label: ownerRoute.value ? "负责人工作台" : "我的待办",
          count: ownerRoute.value
            ? undefined
            : pendingTotal.value + waitingTasks.value.length
        }
      ]
);
function time(value: string) {
  return new Date(value).toLocaleString("zh-CN", { hour12: false });
}
function phase(row: ClearanceResult) {
  if (row.summary.approvals?.disposal?.executionGate?.eligible)
    return "待采购处理 · 弃置调拨";
  if (row.step === 4) return "处置文件已生成";
  if (row.openFeedbackCount)
    return `分配反馈待处理 · ${row.openFeedbackCount}条`;
  if (row.status === "succeeded" && row.summary.retainedRows === 0)
    return "无待处理库存";
  if (
    row.taskProgress?.total &&
    row.taskProgress.total === row.taskProgress.submitted
  )
    return "运营方案已完成";
  if (row.status === "draft") return "上传文件 · 草稿";
  if (row.status === "processing") return "文件处理中";
  if (row.status === "failed") return "转换失败 · 待补充";
  return row.step === 3 ? "运营方案填写" : "结果核对";
}
async function refresh() {
  busy.value = true;
  error.value = "";
  try {
    const [mine, history, unfinished] = await Promise.all([
      myPlanTasks(),
      canManage.value
        ? clearanceHistory(page.value)
        : Promise.resolve({ total: 0, items: [] }),
      canManage.value
        ? pendingClearance(pendingPage.value)
        : Promise.resolve({ total: 0, items: [] })
    ]);
    tasks.value = mine.items;
    records.value = history.items;
    total.value = history.total;
    pending.value = unfinished.items;
    pendingTotal.value = unfinished.total;
    await ownerPanel.value?.refresh();
    emitter.emit("clearanceChanged");
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
async function create() {
  busy.value = true;
  error.value = "";
  try {
    const row = await createClearanceDraft();
    await router.push({ path: route.path, query: { record: row.id } });
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
async function cancel(row: ClearanceResult) {
  try {
    await ElMessageBox.confirm(
      `取消批次 ${row.id.slice(0, 8)}？将清除该记录及相关运营待办、已填写方案，清除后无法恢复。`,
      "取消采购处理",
      {
        type: "warning",
        confirmButtonText: "确认取消并清除",
        cancelButtonText: "保留记录"
      }
    );
  } catch {
    return;
  }
  busy.value = true;
  try {
    await cancelClearance(row.id);
    page.value = 1;
    pendingPage.value = 1;
    ElMessage.success("已取消并清除记录");
    await refresh();
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
function open(id: string, kind: "record" | "task") {
  void router.push({
    path: route.path,
    query: { [kind]: id, view: activeTab.value }
  });
}
async function exit() {
  if (route.query.return_view === "monthly") {
    await router.push({
      path: route.path,
      query: {
        view: "monthly",
        month: route.query.month,
        month_q: route.query.month_q,
        month_page: route.query.month_page
      }
    });
    return;
  }
  await router.push({ path: route.path, query: { view: "todo" } });
}
watch(processing, value => {
  if (!value && ready.value) void refresh();
});
onMounted(async () => {
  busy.value = true;
  try {
    canManage.value = (await clearanceWorkspace()).canManage;
    if (!processing.value && !route.query.view) {
      await router.replace({
        path: route.path,
        query: { ...route.query, view: "ledger" }
      });
    }
    ready.value = true;
    if (!processing.value) await refresh();
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
});
</script>

<template>
  <div class="clearance-route">
    <Process
      v-if="processing"
      :key="recordId || taskId"
      :record-id="recordId"
      :task-id="taskId"
      @exit="exit"
    />
    <div v-else class="clearance-home">
      <PageHeader
        :title="canManage && !ownerRoute ? '采购清仓管理' : '清仓负责人工作台'"
        :subtitle="
          canManage && !ownerRoute
            ? '月度滞销库存处理 · 文件核对 · 运营方案协同'
            : '每日库存更新 · 负责人填写方案 · 采购统一审批'
        "
      >
        <SegmentedControl
          v-model="activeTab"
          :options="tabs"
          aria-label="采购清仓工作区"
        />
        <el-dropdown
          v-if="canManage && !ownerRoute"
          trigger="click"
          :disabled="exporting"
          @command="target => downloadInventory('aged120', target)"
        >
          <el-button class="studio-ghost" :loading="exporting"
            >下载清仓文件 ▾</el-button
          >
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="all"
                >全部清仓文件（ZIP）</el-dropdown-item
              >
              <el-dropdown-item
                v-for="file in inventoryFiles"
                :key="file.key"
                :command="file.key"
                >{{ file.name }}清仓文件</el-dropdown-item
              >
            </el-dropdown-menu>
          </template>
        </el-dropdown>
        <el-dropdown
          v-if="canManage && !ownerRoute"
          trigger="click"
          :disabled="exporting"
          @command="target => downloadInventory('all', target)"
        >
          <el-button class="studio-ghost" :loading="exporting"
            >下载总库存文件 ▾</el-button
          >
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="all"
                >全部总库存文件（ZIP）</el-dropdown-item
              >
              <el-dropdown-item
                v-for="file in inventoryFiles"
                :key="file.key"
                :command="file.key"
                >{{ file.name }}总库存文件</el-dropdown-item
              >
            </el-dropdown-menu>
          </template>
        </el-dropdown>
        <el-button
          v-if="canManage && !ownerRoute"
          class="studio-primary"
          :disabled="busy"
          @click="create"
          >新增滞销处理</el-button
        >
      </PageHeader>
      <el-alert v-if="error" :title="error" type="error" :closable="false" />
      <SectionCard
        v-if="activeTab === 'manage'"
        title="滞销处理记录"
        subtitle="保留历史批次；进入记录后继续当前步骤。文件确认与运营填写进度分别保存。"
        flush
      >
        <div class="list-tools">
          <span>全部 {{ total }} 条记录</span
          ><el-button class="studio-ghost" :disabled="busy" @click="refresh"
            >刷新记录</el-button
          >
        </div>
        <el-table
          :data="records"
          class="clearance-data-table studio-table"
          :inert="busy || undefined"
          empty-text="暂无处理记录，点击右上角新增滞销处理"
        >
          <el-table-column label="处理批次" min-width="240"
            ><template #default="{ row }"
              ><strong>{{
                row.inventoryName || "新建滞销处理 · 尚未上传文件"
              }}</strong>
              <div class="muted">{{ row.id.slice(0, 8) }}</div></template
            ></el-table-column
          >
          <el-table-column prop="ownerName" label="采购人员" width="110" />
          <el-table-column label="创建时间" width="180"
            ><template #default="{ row }">{{
              time(row.createdAt)
            }}</template></el-table-column
          >
          <el-table-column label="当前步骤" width="170"
            ><template #default="{ row }">{{
              phase(row)
            }}</template></el-table-column
          >
          <el-table-column label="待处理明细" width="130"
            ><template #default="{ row }">{{
              row.summary.retainedRows ?? "—"
            }}</template></el-table-column
          >
          <el-table-column label="最近保存" width="180"
            ><template #default="{ row }">{{
              row.summary.savedAt ? time(row.summary.savedAt) : "—"
            }}</template></el-table-column
          >
          <el-table-column label="操作" width="190" fixed="right"
            ><template #default="{ row }"
              ><el-button
                class="studio-primary"
                :disabled="busy"
                @click="open(row.id, 'record')"
                >{{
                  row.canEdit === false ? "查看记录" : "继续处理"
                }}</el-button
              ><el-button
                v-if="row.canEdit !== false"
                class="studio-danger"
                type="danger"
                :disabled="busy || row.status === 'processing'"
                @click="cancel(row)"
                >取消</el-button
              ></template
            ></el-table-column
          >
        </el-table>
        <el-pagination
          v-model:current-page="page"
          :total="total"
          :page-size="10"
          :disabled="busy"
          layout="total, prev, pager, next"
          @current-change="refresh"
        />
        <el-collapse>
          <el-collapse-item title="历史采购批次与审批归档" name="history">
            <Ledger />
          </el-collapse-item>
        </el-collapse>
      </SectionCard>
      <RetentionCosts
        v-else-if="activeTab === 'costs'"
        :role="canManage && !ownerRoute ? 'purchase' : 'owner'"
      />
      <MonthlyComparison
        v-else-if="activeTab === 'monthly' && canManage && !ownerRoute"
      />
      <template v-else-if="activeTab === 'ledger'">
        <template v-if="canManage && !ownerRoute">
          <RetentionLedger
            ><template #actions>
              <el-button
                class="studio-primary"
                @click="resourcesPanel?.previewReminders()"
                >提醒填写</el-button
              >
              <el-button
                class="studio-ghost"
                @click="resourcesHost?.scrollIntoView({ block: 'start' })"
                >查看／更新均价文件</el-button
              >
            </template></RetentionLedger
          >
          <div ref="resourcesHost"><DailyResources ref="resourcesPanel" /></div>
        </template>
        <OwnerWorkspace v-else ref="ownerPanel" mode="daily" />
      </template>
      <template v-else>
        <div class="todo-tools">
          <span class="muted">{{
            ownerRoute
              ? "这里只展示采购流程分配的任务；日常商品处理请进入每日库存与方案。"
              : "继续未完成的采购处理，或填写分配给自己的运营方案。"
          }}</span
          ><el-button class="studio-ghost" :disabled="busy" @click="refresh"
            >刷新数据</el-button
          >
        </div>
        <SectionCard
          v-if="canManage && !ownerRoute"
          title="我的采购处理"
          subtitle="保存并退出的批次保留当前步骤，可随时继续。"
          flush
        >
          <el-table
            :data="pending"
            class="clearance-data-table studio-table"
            :inert="busy || undefined"
            empty-text="暂无待继续的采购处理"
          >
            <el-table-column label="处理批次" min-width="260"
              ><template #default="{ row }"
                >{{ row.inventoryName || "新建滞销处理 · 尚未上传文件" }}
                <div class="muted">
                  {{ row.id.slice(0, 8) }} · {{ time(row.createdAt) }}
                </div></template
              ></el-table-column
            >
            <el-table-column label="待办内容" width="180"
              ><template #default="{ row }">{{
                phase(row)
              }}</template></el-table-column
            >
            <el-table-column label="操作" width="190"
              ><template #default="{ row }"
                ><el-button
                  class="studio-primary"
                  :disabled="busy"
                  @click="open(row.id, 'record')"
                  >{{
                    row.canEdit === false ? "查看记录" : "继续处理"
                  }}</el-button
                ><el-button
                  class="studio-danger"
                  type="danger"
                  :disabled="busy || row.status === 'processing'"
                  @click="cancel(row)"
                  >取消</el-button
                ></template
              ></el-table-column
            >
          </el-table>
          <el-pagination
            v-model:current-page="pendingPage"
            :total="pendingTotal"
            :page-size="10"
            :disabled="busy"
            layout="total, prev, pager, next"
            @current-change="refresh"
          />
        </SectionCard>
        <OwnerWorkspace ref="ownerPanel" mode="tasks" />
      </template>
    </div>
  </div>
</template>

<style scoped>
.clearance-home {
  padding: 16px;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
  min-width: 0;
}
.clearance-home :deep(.portal-page-header) {
  margin-bottom: 0;
}
.clearance-home > * {
  min-width: 0;
  max-width: 100%;
}
.clearance-home :deep(.pph-actions) {
  min-width: 0;
  max-width: 100%;
  flex-shrink: 1;
  flex-wrap: wrap;
}
.list-tools,
.todo-tools {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}
.list-tools {
  padding: 16px;
}
.muted {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  margin-top: 4px;
}
.el-pagination {
  padding: 16px;
}
</style>
