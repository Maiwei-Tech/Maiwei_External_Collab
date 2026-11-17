<script setup lang="ts">
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onDeactivated,
  onMounted,
  ref,
  watch
} from "vue";
import { ElMessage } from "element-plus";
import {
  Refresh,
  Upload,
  Search,
  Document,
  Tickets,
  ArrowLeft
} from "@element-plus/icons-vue";
import { useRoute } from "vue-router";
import {
  getMeta,
  type Meta,
  type Scope,
  type Performance,
  type TaskPage
} from "@/api/supply-chain";
import PageHeader from "@/components/portal/PageHeader.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import WorkbenchHeader from "./WorkbenchHeader.vue";
import WorkbenchStat from "./WorkbenchStat.vue";
import TaskQueue from "./TaskQueue.vue";
import TaskDrawer from "./TaskDrawer.vue";
import ImportPanel from "./ImportPanel.vue";
import TemplateDownload from "./TemplateDownload.vue";
import PerformancePanel from "./PerformancePanel.vue";
import ReferencePanel from "./ReferencePanel.vue";
import PersonalSummary from "./PersonalSummary.vue";
import type { QueueViewState } from "./logic";
import type { OutputPeriod } from "./output-period";
import {
  canUploadInWorkspace,
  reviewLinkTask,
  workspaceViews,
  previewStaff,
  errorMessage,
  RequestGate,
  isWorkbookDrag,
  validateWorkbookSelection,
  localToday
} from "./logic";

defineOptions({ name: "SupplyChainIndex" });
const meta = ref<Meta | null>(null);
const loading = ref(false);
const error = ref("");
const view = ref("manager");
const revision = ref(0);
const staffId = ref<number | undefined>();
const taskId = ref<number | null>(null);
const performance = ref<Performance | null>(null);
const queueData = ref<TaskPage | null>(null);
const selectedMonth = ref(localToday().slice(0, 7));
const searchDraft = ref("");
const searchQuery = ref("");
const outputPanel = ref<InstanceType<typeof PerformancePanel> | null>(null);
const queuePanel = ref<InstanceType<typeof TaskQueue> | null>(null);
const workspaceRoot = ref<HTMLElement | null>(null);
const managerState = ref<QueueViewState>();
const managerPeriod = ref<OutputPeriod>();
const managerStatistics = ref<{
  week?: string;
  mode?: "assignments" | "approvals";
}>();
const managerPanelScroll = ref(0);
let managerScroll: { element: Element; top: number; left: number }[] = [];
let restoringManager = false;
const drawerOpen = ref(false);
const importPanel = ref<InstanceType<typeof ImportPanel> | null>(null);
const fileDragging = ref(false);
let dragDepth = 0;
const gate = new RequestGate();
const route = useRoute();
const operations = computed(() => route.path === "/listing/sourcing");
const canUpload = computed(() => canUploadInWorkspace(route.path, meta.value));
const views = computed(() => workspaceViews(route.path, meta.value));
const previewPerson = computed(() =>
  previewStaff(route.path, view.value, meta.value)
);
const readOnly = computed(() => view.value.startsWith("staff:"));
const viewLabels = {
  manager: "任务分配",
  employee: "我的寻源",
  operator: "我的开品需求",
  review: "待我审核",
  revision: "待我修改",
  registration: "待处理录入",
  import: "上传记录",
  reference: "费用参考",
  references: "收到的参考"
};
const workspaceMeta = computed(() =>
  meta.value
    ? {
        ...meta.value,
        can_import: !readOnly.value && canUpload.value,
        can_manage:
          !readOnly.value && !operations.value && meta.value.can_manage,
        can_source:
          !readOnly.value && !operations.value && meta.value.can_source
      }
    : null
);
const scope = computed<Scope>(() =>
  view.value === "references"
    ? "references"
    : view.value === "registration"
      ? "registration"
      : view.value === "review"
        ? "review"
        : view.value === "revision"
          ? "revision"
          : view.value === "manager"
            ? "all"
            : view.value === "employee" || readOnly.value
              ? "mine"
              : "created"
);
async function initialize() {
  const request = gate.begin();
  loading.value = true;
  error.value = "";
  meta.value = null;
  performance.value = null;
  queueData.value = null;
  searchDraft.value = "";
  searchQuery.value = "";
  drawerOpen.value = false;
  staffId.value = undefined;
  managerState.value = undefined;
  managerPeriod.value = undefined;
  managerScroll = [];
  restoringManager = false;
  try {
    const result = await getMeta(request.signal);
    if (!request.current()) return;
    meta.value = result;
    view.value = workspaceViews(route.path, result)[0];
    const linkedTask = reviewLinkTask(route.path, route.query, result);
    if (linkedTask !== null) {
      view.value =
        route.query.view === "registration" ? "registration" : "review";
      await nextTick();
      if (request.current()) openTask(linkedTask);
    }
  } catch (e) {
    if (request.current()) error.value = errorMessage(e);
  } finally {
    if (request.current()) loading.value = false;
  }
}
function openTask(id: number) {
  taskId.value = id;
  drawerOpen.value = true;
}
function openImport() {
  if (!canUpload.value) return;
  drawerOpen.value = false;
  view.value = "import";
}
function resetFileDrag() {
  dragDepth = 0;
  fileDragging.value = false;
}
function workbookDragEnter(event: DragEvent) {
  if (!operations.value || !isWorkbookDrag(event.dataTransfer)) return;
  event.preventDefault();
  if (!canUpload.value || drawerOpen.value) return;
  dragDepth++;
  fileDragging.value = true;
}
function workbookDragOver(event: DragEvent) {
  if (!operations.value || !isWorkbookDrag(event.dataTransfer)) return;
  event.preventDefault();
  event.dataTransfer!.dropEffect =
    canUpload.value && !drawerOpen.value ? "copy" : "none";
}
function workbookDragLeave() {
  dragDepth = Math.max(0, dragDepth - 1);
  if (!dragDepth) fileDragging.value = false;
}
async function dropWorkbook(event: DragEvent) {
  if (!operations.value || !isWorkbookDrag(event.dataTransfer)) return;
  event.preventDefault();
  // Handle the file once, including drops on Element Upload's nested dragger.
  event.stopPropagation();
  resetFileDrag();
  if (!canUpload.value || drawerOpen.value) return;
  const dropped = Array.from(event.dataTransfer!.files);
  const problem = validateWorkbookSelection(dropped);
  if (problem) {
    ElMessage.warning(problem);
    return;
  }
  openImport();
  await nextTick();
  if (canUpload.value && view.value === "import")
    importPanel.value?.selectWorkbook(dropped[0]);
}
function changed() {
  revision.value++;
}
function search() {
  searchQuery.value = searchDraft.value.trim();
}
function changeView(nextView?: string, previousView?: string) {
  if (previousView === "manager") {
    managerState.value = queuePanel.value?.snapshot();
    managerPeriod.value = outputPanel.value?.period;
    managerPanelScroll.value = outputPanel.value?.panel?.scrollTop || 0;
    managerScroll = [];
    for (
      let element = workspaceRoot.value?.parentElement;
      element;
      element = element.parentElement
    ) {
      managerScroll.push({
        element,
        top: element.scrollTop,
        left: element.scrollLeft
      });
    }
  }
  drawerOpen.value = false;
  taskId.value = null;
  queueData.value = null;
  performance.value = null;
  restoringManager = false;
  searchDraft.value = "";
  searchQuery.value = "";
  if (nextView === "manager" && managerState.value) {
    searchDraft.value = managerState.value.q;
    searchQuery.value = managerState.value.q;
    restoringManager = true;
  }
}
function openPreview(id: number) {
  const target = `staff:${id}`;
  if (previewStaff(route.path, target, meta.value)) view.value = target;
}
async function queueLoaded(data: TaskPage | null) {
  queueData.value = data;
  await restoreManagerScroll();
}
async function performanceLoaded(data: Performance | null) {
  performance.value = data;
  await restoreManagerScroll();
}
async function restoreManagerScroll() {
  if (
    view.value !== "manager" ||
    !queueData.value ||
    !performance.value ||
    !restoringManager
  )
    return;
  // On narrow screens both panels contribute to the page's scroll height.
  await nextTick();
  if (
    view.value !== "manager" ||
    !queueData.value ||
    !performance.value ||
    !restoringManager
  )
    return;
  for (const position of managerScroll) {
    position.element.scrollTop = position.top;
    position.element.scrollLeft = position.left;
  }
  restoringManager = false;
}
function viewLabel(tab: string) {
  if (tab === "manager") return `${meta.value?.coordinator_name} · 负责人看板`;
  const person = previewStaff(route.path, tab, meta.value);
  return person ? `${person.name} · 个人工作台` : viewLabels[tab];
}
onMounted(() => {
  void initialize();
  window.addEventListener("dragend", resetFileDrag);
  window.addEventListener("blur", resetFileDrag);
});
watch(() => [route.path, route.query.task, route.query.view], initialize);
watch(() => route.path, resetFileDrag);
watch(drawerOpen, resetFileDrag);
watch(
  view,
  (_next, previous) => {
    if (previous === "manager" && outputPanel.value)
      managerStatistics.value = {
        week: outputPanel.value.weeklyWeek,
        mode: outputPanel.value.mode
      };
  },
  { flush: "sync" }
);
watch(view, changeView);
onDeactivated(resetFileDrag);
onBeforeUnmount(() => {
  gate.cancel();
  window.removeEventListener("dragend", resetFileDrag);
  window.removeEventListener("blur", resetFileDrag);
});
</script>

<template>
  <main
    :class="[
      'supply-chain',
      { 'sc-operations': operations, 'sc-artwork': !operations }
    ]"
    @dragenter.capture="workbookDragEnter"
    @dragover.capture="workbookDragOver"
    @dragleave.capture="workbookDragLeave"
    @drop.capture="dropWorkbook"
  >
    <div
      v-if="fileDragging && canUpload && !drawerOpen"
      class="sc-workbook-drop-overlay"
      role="status"
    >
      <el-icon><Upload /></el-icon>
      <strong>松开以选择工作簿</strong>
      <span>.xlsx · 单个文件 · 不超过 20MB</span>
    </div>
    <component
      :is="operations ? PageHeader : WorkbenchHeader"
      :title="operations ? '产品开发需求' : '供应链工作台'"
      :subtitle="
        !operations && meta ? `负责人：${meta.coordinator_name}` : undefined
      "
    >
      <template v-if="meta && !operations">
        <el-button
          v-if="previewPerson && meta.can_manage"
          :icon="ArrowLeft"
          @click="view = 'manager'"
          >返回负责人看板</el-button
        >
        <el-button
          v-if="view === 'manager'"
          :icon="Tickets"
          :disabled="!performance"
          @click="outputPanel?.showDetails(null, '')"
          >审核记录</el-button
        >
        <el-button
          :icon="Document"
          @click="view = view === 'reference' ? views[0] : 'reference'"
          >{{ view === "reference" ? "返回工作台" : "费用参考" }}</el-button
        >
        <el-select
          v-model="view"
          class="sc-role-select"
          aria-label="工作台视图"
          filterable
        >
          <el-option
            v-for="tab in views"
            :key="tab"
            :value="tab"
            :label="viewLabel(tab)"
          />
        </el-select>
      </template>
      <TemplateDownload v-if="canUpload" />
      <el-button
        v-if="canUpload"
        class="sc-upload-entry"
        type="primary"
        :icon="Upload"
        :disabled="view === 'import'"
        @click="openImport"
        >上传产品表</el-button
      >
      <el-tooltip content="刷新"
        ><el-button
          :icon="Refresh"
          :loading="loading"
          aria-label="刷新工作台"
          @click="meta ? changed() : initialize()"
      /></el-tooltip>
    </component>
    <div
      v-if="loading"
      v-loading="loading"
      class="sc-loading"
      aria-label="加载工作台"
    />
    <EmptyState v-else-if="error" title="工作台加载失败" :description="error"
      ><el-button @click="initialize">重试</el-button></EmptyState
    >
    <template v-else-if="meta && workspaceMeta">
      <el-tabs
        v-if="operations"
        v-model="view"
        class="sc-workspace-tabs"
        @tab-change="drawerOpen = false"
      >
        <el-tab-pane
          v-for="tab in views"
          :key="tab"
          :label="viewLabels[tab]"
          :name="tab"
        />
      </el-tabs>
      <div
        v-if="
          !operations &&
          (['manager', 'employee'].includes(view) || previewPerson)
        "
        class="sc-command-bar"
      >
        <el-input
          v-model="searchDraft"
          class="sc-global-search"
          :prefix-icon="Search"
          placeholder="搜索待处理 SKU / 品名"
          aria-label="工作台搜索SKU或品名"
          clearable
          @keyup.enter="search"
          @clear="search"
          @change="search"
        />
        <template v-if="view === 'manager'">
          <el-date-picker
            v-model="selectedMonth"
            type="month"
            value-format="YYYY-MM"
            :clearable="false"
            aria-label="绩效月份"
          />
          <div class="sc-command-metrics" aria-label="任务统计">
            <WorkbenchStat
              label="待分配"
              :value="
                queueData ? (queueData.counts.pending_assignment ?? 0) : '--'
              "
            />
            <WorkbenchStat
              label="待审核"
              :value="queueData ? (queueData.counts.pending_review ?? 0) : '--'"
            />
            <WorkbenchStat
              label="月度通过 SKU"
              :value="performance?.totals.approved_month ?? '--'"
            />
          </div>
        </template>
      </div>
      <PersonalSummary
        v-if="!operations && (view === 'employee' || previewPerson)"
        :key="view"
        :preview-user-id="previewPerson?.id"
        :revision="revision"
      />
      <div
        v-if="
          [
            'manager',
            'employee',
            'operator',
            'review',
            'revision',
            'registration',
            'references'
          ].includes(view) || previewPerson
        "
        ref="workspaceRoot"
        :class="['sc-workspace', { 'sc-manager': view === 'manager' }]"
      >
        <PerformancePanel
          v-if="view === 'manager'"
          ref="outputPanel"
          :revision="revision"
          :selected-staff="staffId"
          :selected-month="selectedMonth"
          :initial-period="managerPeriod"
          :initial-week="managerStatistics?.week"
          :initial-mode="managerStatistics?.mode"
          :initial-scroll-top="managerPanelScroll"
          :preview-staff-ids="
            meta.can_preview_staff
              ? meta.preview_staff?.map(person => person.id)
              : []
          "
          @preview="openPreview"
          @month-change="selectedMonth = $event"
          @select="staffId = $event"
          @open="openTask"
          @loaded="performanceLoaded"
        />
        <TaskQueue
          ref="queuePanel"
          :key="view"
          :meta="workspaceMeta"
          :scope="scope"
          :preview-person="previewPerson"
          :revision="revision"
          :performance="view === 'manager' ? performance : null"
          :staff-id="view === 'manager' ? staffId : undefined"
          :query="!operations ? searchQuery : undefined"
          :initial-state="view === 'manager' ? managerState : undefined"
          @loaded="queueLoaded"
          @staff-change="staffId = $event"
          @open="openTask"
          @changed="changed"
          @upload="openImport"
        />
      </div>
      <ImportPanel
        v-else-if="view === 'import' && canUpload"
        ref="importPanel"
        :revision="revision"
        @changed="changed"
        @open="openTask"
      />
      <ReferencePanel v-else-if="view === 'reference'" :key="revision" />
      <TaskDrawer
        :key="view"
        v-model="drawerOpen"
        :task-id="taskId"
        :meta="workspaceMeta"
        :preview-user-id="previewPerson?.id"
        :artwork-style="!operations"
        @open-task="openTask"
        @changed="changed"
      />
    </template>
  </main>
</template>

<style lang="scss" src="./supply-chain.scss" />
<style lang="scss" src="./artwork-workbench.scss" />
