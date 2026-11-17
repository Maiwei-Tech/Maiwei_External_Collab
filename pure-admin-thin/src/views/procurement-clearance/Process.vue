<script setup lang="ts">
import { saveDownloadedFile } from "./download-feedback";
import "./clearance-ui.scss";
import { computed, onMounted, onBeforeUnmount, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { http } from "@/utils/http";
import { emitter } from "@/utils/mitt";
import { createRequestId } from "@/utils/requestId";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import ReviewWorkflow from "./ReviewWorkflow.vue";
import UploadTemplateLink from "./UploadTemplateLink.vue";
import PlanEditor from "./PlanEditor.vue";
import ApprovalPanel from "./ApprovalPanel.vue";
import TransferPanel from "./TransferPanel.vue";
import BatchChanges from "./BatchChanges.vue";
import {
  clearanceReminderPreview,
  sendClearanceReminders,
  type ReminderItem,
  uploadSupplierReturn,
  prepareDisposal,
  returnClearanceToPlans,
  returnClearanceToReview,
  clearanceDetail,
  cancelClearance,
  uploadClearanceDraft,
  buildClearanceFromLedger,
  clearanceLedgerSource,
  saveClearanceExit,
  advanceClearance,
  downloadClearance,
  clearanceError,
  type ClearanceResult,
  type WorkflowState
} from "@/api/procurement-clearance";
const props = defineProps<{ recordId: string; taskId: string }>();
const emit = defineEmits<{ exit: [] }>();
const record = ref<ClearanceResult>();
const work = ref<WorkflowState>();
const ledgerReload = ref(0);
async function pullLatestLedger() {
  try {
    await ElMessageBox.confirm(
      "使用每日库存中已保存的最新方案替换当前批次方案，并重新标记待办待确认。",
      "载入最新方案",
      { confirmButtonText: "载入", cancelButtonText: "取消" }
    );
  } catch {
    return;
  }
  try {
    await http.request(
      "post",
      `/api/procurement-clearance/conversions/${props.recordId}/pull-ledger`
    );
    ledgerReload.value++;
    await load();
    ElMessage.success("已载入最新日常方案");
  } catch (e) {
    ElMessage.error(clearanceError(e));
  }
}
const step = ref(props.taskId ? 3 : 1);
const taskLocked = ref(false);
const actualStep = computed(
  () => record.value?.step || (props.taskId ? (taskLocked.value ? 4 : 3) : 1)
);
const viewingHistory = computed(
  () => !props.taskId && step.value < actualStep.value
);
const observer = computed(() => record.value?.canEdit === false);
const locked = computed(
  () => observer.value || actualStep.value === 4 || viewingHistory.value
);
const stages = [
  { title: "获取库存与均价", description: "使用每日库存；单价可后补" },
  { title: "核对结果文件", description: "核对四类结果并补充" },
  { title: "填写运营方案", description: "协同填写与进度查看" },
  { title: "处置文件", description: "生成五个文件并下载" }
];
function viewStep(position: number) {
  if (
    props.taskId ||
    busy.value ||
    reviewBusy.value ||
    position > actualStep.value
  )
    return;
  step.value = position;
  prepared.value = undefined;
  error.value = "";
}
function stepStatus(position: number): "wait" | "process" | "success" {
  // Bind each status explicitly; the server owns the saved journey step.
  if (position < actualStep.value) return "success";
  return position === actualStep.value ? "process" : "wait";
}
const inventory = ref<File>();
const inputMode = ref("ledger");
const ledgerSource = ref<Awaited<ReturnType<typeof clearanceLedgerSource>>>();
const processingMonth = ref(
  `${new Date().getFullYear()}-${String(new Date().getMonth() + 1).padStart(2, "0")}`
);
type PriceScope = "multi" | "amazon";
const prices = ref<Partial<Record<PriceScope, File>>>({});
const dailyPriceSources = ref<
  Partial<Record<PriceScope, { name: string; uploadedAt: string }>>
>({});
const priceTime = (value?: string) =>
  value
    ? new Date(value).toLocaleString("zh-CN", {
        timeZone: "Asia/Shanghai",
        hour12: false
      })
    : "未上传";
const uploadProgress = ref("");
const priceScopes: { key: PriceScope; label: string; warehouses: string }[] = [
  {
    key: "multi",
    label: "多平台均价文件",
    warehouses: "Shein本地仓、Temu本地仓"
  },
  {
    key: "amazon",
    label: "亚马逊均价文件",
    warehouses: "精品仓、演示业务组07、澳洲仓"
  }
];
async function savePriceFile(scope: PriceScope) {
  const file = prices.value[scope];
  if (!file) return;
  uploadProgress.value = `正在上传并解析${scope === "multi" ? "多平台" : "亚马逊"}均价文件，完成后自动更新金额，请勿重复上传。`;
  const body = new FormData();
  body.append("file", file);
  record.value = await http.request<ClearanceResult>(
    "post",
    `/api/procurement-clearance/conversions/${props.recordId}/prices/${scope}`,
    { data: body, headers: { "Content-Type": undefined }, timeout: 900000 }
  );
  delete prices.value[scope];
  priceRevision.value++;
}
async function saveSelectedPrices() {
  for (const scope of priceScopes) await savePriceFile(scope.key);
}
const priceRevision = ref(0);
const priceUploadAllowed = computed(
  () =>
    !Object.values(record.value?.summary.approvals || {}).some(
      s =>
        s?.instanceCode ||
        ["uploading", "sending", "unknown"].includes(s?.status || "")
    )
);
async function uploadPrices(scope: PriceScope) {
  if (!prices.value[scope]) return;
  busy.value = true;
  error.value = "";
  try {
    await savePriceFile(scope);
    step.value = record.value.step;
    ElMessage.success("对应仓库均价已更新，原运营方案保留");
  } catch (e) {
    error.value = clearanceError(e);
    await load();
  } finally {
    uploadProgress.value = "";
    busy.value = false;
  }
}

const busy = ref(false);
const reviewBusy = ref(false);
const error = ref("");
const editor = ref<InstanceType<typeof PlanEditor>>();
const reviewEditor = ref<InstanceType<typeof ReviewWorkflow>>();
const unresolvedRows = computed(
  () =>
    work.value?.files
      .flatMap(f => f.groups)
      .filter(g => !!g.error)
      .reduce((n, g) => n + g.rows, 0) || 0
);
const ready = computed(
  () =>
    !!work.value &&
    work.value.files.some(f => f.rows) &&
    work.value.files.every(
      f =>
        !f.rows ||
        (["confirmed", "assigned"].includes(f.status) &&
          f.groups.every(g => !g.error))
    )
);
const prepared = ref<{ url: string; name: string; key: string }>();
const legacy = computed(
  () =>
    record.value?.status === "succeeded" &&
    !["aged120_positive_v1", "total_stock_positive_v2"].includes(
      record.value.summary.filterRule
    )
);
const nextNote = computed(() => {
  if (!work.value) return "确认各文件核对结果后，进入运营方案填写。";
  const unfinished = work.value.files.filter(
    f => f.rows && !["confirmed", "assigned"].includes(f.status)
  ).length;
  const unresolved = work.value.files
    .flatMap(f => f.groups)
    .filter(g => !!g.error)
    .reduce((n, g) => n + g.rows, 0);
  if (unresolved)
    return `还有 ${unresolved} 条明细未匹配填写人，点击“处理未匹配填写人”选择账号后，再核对确认文件。`;
  if (unfinished) return `还有 ${unfinished} 个文件尚未核对确认。`;
  return work.value.files.some(f => f.rows)
    ? "核对已完成，下一步生成运营站内待办；可手动通过雅典娜卡片提醒填写。"
    : "没有120天以上待处理库存，保存并退出即可。";
});
async function load() {
  if (!props.recordId) return;
  busy.value = true;
  try {
    record.value = await clearanceDetail(props.recordId);
    step.value = record.value.step;
    if (record.value.status === "processing") scheduleInventoryPoll();
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
function choose(event: Event, kind: "inventory" | PriceScope) {
  const file = (event.target as HTMLInputElement).files?.[0];
  if (kind === "inventory") inventory.value = file;
  else prices.value[kind] = file;
}
let inventoryPoll: ReturnType<typeof setTimeout> | undefined;
let processActive = true;
function scheduleInventoryPoll() {
  clearTimeout(inventoryPoll);
  if (!processActive || !props.recordId) return;
  inventoryPoll = setTimeout(async () => {
    try {
      const data = await clearanceDetail(props.recordId);
      if (!processActive) return;
      record.value = data;
      step.value = data.step;
      if (data.status === "processing") scheduleInventoryPoll();
      else {
        if (data.error) error.value = data.error;
        emitter.emit("clearanceChanged");
      }
    } catch (e) {
      if (processActive) error.value = clearanceError(e);
    }
  }, 5000);
}
onBeforeUnmount(() => {
  processActive = false;
  clearTimeout(inventoryPoll);
});
async function fetchLedger() {
  if (!processingMonth.value) return;
  busy.value = true;
  error.value = "";
  const body = new FormData();

  body.append("month", processingMonth.value);
  try {
    record.value = await buildClearanceFromLedger(props.recordId, body);
    step.value = record.value.step;
    await saveSelectedPrices();
    step.value = record.value.step;
    if (record.value.status === "processing") scheduleInventoryPoll();
    emitter.emit("clearanceChanged");
  } catch (e) {
    error.value = clearanceError(e);
    try {
      record.value = await clearanceDetail(props.recordId);
      step.value = record.value.step;
    } catch {
      /* preserve query error */
    }
  } finally {
    uploadProgress.value = "";
    busy.value = false;
  }
}
async function upload() {
  if (!inventory.value) return;
  busy.value = true;
  error.value = "";
  const body = new FormData();
  body.append("inventory", inventory.value);

  try {
    record.value = await uploadClearanceDraft(props.recordId, body);
    step.value = record.value.step;
    await saveSelectedPrices();
    emitter.emit("clearanceChanged");
    step.value = 2;
  } catch (e) {
    error.value = clearanceError(e);
    try {
      record.value = await clearanceDetail(props.recordId);
      if (record.value.status === "succeeded") step.value = record.value.step;
    } catch {
      /* retain actionable error */
    }
  } finally {
    uploadProgress.value = "";
    busy.value = false;
  }
}
async function saveExit() {
  if (observer.value) {
    emit("exit");
    return;
  }
  if (props.taskId && taskLocked.value) {
    emit("exit");
    return;
  }
  busy.value = true;
  error.value = "";
  try {
    if (props.taskId) {
      if (!(await editor.value?.saveDraft())) return;
    } else await saveClearanceExit(props.recordId);
    ElMessage.success("已保存，可在我的待办继续处理");
    emit("exit");
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
async function cancelDraft() {
  try {
    await ElMessageBox.confirm(
      "取消本次处理？将清除本次草稿，已选择的文件不会上传或保存。",
      "取消本次处理",
      {
        confirmButtonText: "确认取消",
        cancelButtonText: "继续填写",
        type: "warning"
      }
    );
  } catch {
    return;
  }
  busy.value = true;
  error.value = "";
  try {
    await cancelClearance(props.recordId);
    inventory.value = undefined;
    prices.value = {};
    ElMessage.success("已取消，本次草稿未保留");
    emit("exit");
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
async function next() {
  if (record.value?.step === 3) {
    step.value = 3;
    return;
  }
  busy.value = true;
  error.value = "";
  try {
    record.value = await advanceClearance(props.recordId);
    emitter.emit("clearanceChanged");
    step.value = 3;
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
async function download(key: string, name: string) {
  busy.value = true;
  error.value = "";
  try {
    const ticket = await downloadClearance(props.recordId, key);
    prepared.value = { url: ticket.url, name, key };
    const blob = await http.request<Blob>("get", ticket.url, {
      responseType: "blob",
      timeout: 120000
    });
    await saveDownloadedFile(blob, name);
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
const returnFile = ref<File>();
async function uploadReturn() {
  if (!returnFile.value) return;
  busy.value = true;
  error.value = "";
  try {
    const body = new FormData();
    body.append("file", returnFile.value);
    record.value = await uploadSupplierReturn(props.recordId, body);
    returnFile.value = undefined;
    ElMessage.success("退供表已保存，将附加到第四步多平台文件中");
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
const canReturnToPlans = computed(
  () =>
    !Object.values(record.value?.summary.approvals || {}).some(
      state =>
        state?.instanceCode ||
        ["uploading", "sending", "unknown"].includes(state?.status || "")
    )
);
async function returnToReview() {
  try {
    await ElMessageBox.confirm(
      "返回第二步将撤回本批次当前填写待办，旧任务链接失效；已保存的运营方案会保留。修改后需重新核对并分配。",
      "返回修改明细",
      {
        confirmButtonText: "确认返回修改",
        cancelButtonText: "继续填写",
        type: "warning"
      }
    );
  } catch {
    return;
  }
  busy.value = true;
  error.value = "";
  try {
    record.value = await returnClearanceToReview(props.recordId);
    step.value = record.value.step;
    work.value = undefined;
    prepared.value = undefined;
    emitter.emit("clearanceChanged");
    ElMessage.success("已返回第二步，可修改明细并重新核对");
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
async function returnToPlans() {
  busy.value = true;
  error.value = "";
  try {
    record.value = await returnClearanceToPlans(props.recordId);
    step.value = record.value.step;
    work.value = undefined;
    prepared.value = undefined;
    emitter.emit("clearanceChanged");
    ElMessage.success("已返回第三步，修改后请重新生成处置文件");
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
async function finishPlans() {
  await load();
  if (!record.value || busy.value) return;
  let withoutReturn = false;
  if (!record.value.summary.returnSupply) {
    try {
      await ElMessageBox.confirm(
        "本批次尚未上传退供表。是否确认本次无需退供表，直接生成五个处置文件？",
        "未上传退供表",
        {
          confirmButtonText: "确认无需退供表，继续",
          cancelButtonText: "返回上传",
          type: "warning"
        }
      );
      withoutReturn = true;
    } catch {
      return;
    }
  }
  busy.value = true;
  error.value = "";
  try {
    record.value = await prepareDisposal(props.recordId, withoutReturn);
    step.value = record.value.step;
    emitter.emit("clearanceChanged");
    ElMessage.success("已生成五个处置文件，可逐个或打包下载");
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
const reminderOpen = ref(false);
const reminderBusy = ref(false);
const reminderItems = ref<ReminderItem[]>([]);
const reminderWarning = ref("");
const reminderError = ref("");
const reminderResult = ref("");
const selectedReminders = ref<ReminderItem[]>([]);
let reminderRequest = "";
let reminderSignature = "";
let reminderTimer: ReturnType<typeof setTimeout>;
const deliveryLabels: Record<string, string> = {
  disabled: "尚未提醒",
  pending: "排队中",
  sending: "发送中",
  sent: "已发送",
  failed: "发送失败",
  unknown: "结果待核实",
  skipped: "已跳过"
};
async function refreshReminders() {
  clearTimeout(reminderTimer);
  try {
    const data = await clearanceReminderPreview(props.recordId);
    reminderItems.value = data.items;
    reminderWarning.value = data.warning;
    if (
      reminderOpen.value &&
      data.items.some(i => ["pending", "sending"].includes(i.deliveryStatus))
    )
      reminderTimer = setTimeout(() => void refreshReminders(), 5000);
  } catch (e) {
    reminderError.value = clearanceError(e);
    ElMessage.error(reminderError.value);
  }
}
async function openReminders() {
  reminderOpen.value = true;
  reminderRequest = "";
  reminderSignature = "";
  selectedReminders.value = [];
  reminderError.value = "";
  reminderResult.value = "";
  await refreshReminders();
}
async function sendReminders() {
  const tasks = selectedReminders.value
    .filter(i => i.eligible)
    .map(i => ({ id: i.id, version: i.version }));
  if (!tasks.length) return;
  reminderBusy.value = true;
  reminderError.value = "";
  reminderResult.value = "";
  try {
    const signature = JSON.stringify(
      [...tasks].sort((a, b) => a.id.localeCompare(b.id))
    );
    if (!reminderRequest || signature !== reminderSignature) {
      reminderRequest = createRequestId();
      reminderSignature = signature;
    }
    const result = await sendClearanceReminders(
      props.recordId,
      reminderRequest,
      tasks
    );
    reminderResult.value = result.repeat
      ? "该提醒请求已处理，请查看发送状态"
      : `已安排 ${result.queued} 个任务发送雅典娜卡片`;
    ElMessage.success(reminderResult.value);
    reminderRequest = "";
    selectedReminders.value = [];
    await refreshReminders();
  } catch (e) {
    reminderError.value = clearanceError(e);
    ElMessage.error(reminderError.value);
  } finally {
    reminderBusy.value = false;
  }
}
function stopReminderPolling() {
  clearTimeout(reminderTimer);
}
onBeforeUnmount(stopReminderPolling);
onMounted(() => {
  void load();
  // Assignee tasks do not need procurement-only snapshot intake metadata.
  if (props.taskId) return;
  void http
    .request<{ sources: typeof dailyPriceSources.value }>(
      "get",
      "/api/procurement-clearance/daily-resources"
    )
    .then(value => {
      dailyPriceSources.value = value.sources;
    })
    .catch(e => {
      error.value = clearanceError(e);
    });
  void clearanceLedgerSource()
    .then(value => {
      ledgerSource.value = value;
    })
    .catch(e => {
      error.value = clearanceError(e);
    });
});
</script>

<template>
  <el-dialog
    v-model="reminderOpen"
    title="提醒填写 · 雅典娜飞书"
    width="min(960px, 94vw)"
    class="clearance-dialog"
    :close-on-click-modal="false"
    :close-on-press-escape="!reminderBusy"
    :show-close="!reminderBusy"
    @closed="stopReminderPolling"
  >
    <el-alert
      title="请选择本次要提醒的填写人。卡片将发送到对应人员的飞书，点击卡片可进入门户填写；已完成任务无需提醒。"
      type="info"
      :closable="false"
    />
    <el-alert
      v-if="reminderWarning"
      :title="reminderWarning"
      type="warning"
      :closable="false"
    />
    <el-alert
      v-if="reminderError"
      :title="reminderError"
      type="error"
      :closable="false"
    />
    <el-alert
      v-if="reminderResult"
      :title="reminderResult"
      type="success"
      :closable="false"
    />
    <el-table
      class="clearance-data-table"
      :data="reminderItems"
      row-key="id"
      max-height="420"
      @selection-change="selectedReminders = $event"
    >
      <el-table-column
        type="selection"
        width="48"
        :selectable="(row: ReminderItem) => row.eligible && !reminderBusy"
      />
      <el-table-column prop="name" label="填写人" min-width="100" />
      <el-table-column prop="file" label="文件" min-width="100" />
      <el-table-column
        prop="scope"
        label="分配范围"
        min-width="160"
        show-overflow-tooltip
      />
      <el-table-column prop="rows" label="明细数" width="80" />
      <el-table-column label="发送状态" min-width="110"
        ><template #default="{ row }">{{
          deliveryLabels[row.deliveryStatus] || row.deliveryStatus
        }}</template></el-table-column
      >
      <el-table-column
        prop="note"
        label="说明"
        min-width="210"
        show-overflow-tooltip
      />
    </el-table>
    <template #footer>
      <el-button
        class="studio-ghost"
        :disabled="reminderBusy"
        @click="refreshReminders"
        >刷新状态</el-button
      >
      <el-button
        class="studio-ghost"
        :disabled="reminderBusy"
        @click="reminderOpen = false"
        >关闭</el-button
      >
      <el-button
        class="studio-primary"
        :loading="reminderBusy"
        :disabled="
          !!reminderWarning || !selectedReminders.some(i => i.eligible)
        "
        @click="sendReminders"
        >发送雅典娜卡片</el-button
      >
    </template>
  </el-dialog>
  <div class="clearance-process">
    <PageHeader
      :title="taskId ? '填写运营方案' : '滞销库存处理'"
      :subtitle="
        record
          ? `批次 ${record.id.slice(0, 8)} · ${record.inventoryName || '新建处理'}`
          : taskId
            ? '核对分配商品 → 填写处理方式 → 提交采购'
            : '上传文件 → 核对结果 → 填写运营方案'
      "
    >
      <BatchChanges
        v-if="record && actualStep >= 2 && !taskId"
        :id="record.id"
      />
      <el-button
        v-if="step === 1 && !taskId && !viewingHistory && !observer"
        class="studio-danger"
        :disabled="busy || !record"
        @click="cancelDraft"
        >取消</el-button
      >
      <el-button
        v-if="step === 3 && !taskId && actualStep === 3 && !observer"
        class="studio-ghost"
        :disabled="busy"
        @click="pullLatestLedger"
        >载入最新日常方案</el-button
      >
      <el-button
        v-if="step === 3 && !taskId && actualStep === 3 && !observer"
        class="studio-primary"
        :disabled="busy || !record"
        @click="openReminders"
        >提醒填写</el-button
      >
      <el-button
        class="studio-ghost"
        :disabled="busy || reviewBusy"
        @click="saveExit"
        >{{ taskLocked || observer ? "返回列表" : "保存并退出" }}</el-button
      >
    </PageHeader>
    <SectionCard v-if="!taskId">
      <el-steps :active="actualStep - 1" align-center finish-status="success">
        <el-step
          v-for="(item, index) in stages"
          :key="item.title"
          :status="stepStatus(index + 1)"
          :description="item.description"
        >
          <template #title
            ><el-button
              link
              :class="{ 'history-current': step === index + 1 }"
              :disabled="
                !!taskId || index + 1 > actualStep || busy || reviewBusy
              "
              @click="viewStep(index + 1)"
              >{{ item.title }}</el-button
            ></template
          >
        </el-step>
      </el-steps>
      <p v-if="!taskId" class="muted">
        点击步骤标题可查看已完成步骤及下载文件，实际处理进度不会回退。
      </p>
    </SectionCard>
    <el-alert
      v-if="record?.summary.liveInventory"
      :title="`${record.summary.liveInventory.source === 'ledger_snapshot' ? '使用每日库存，原取数时间' : '领星库存取数完成'}：${new Date(record.summary.liveInventory.queriedAt).toLocaleString('zh-CN')}；处理月份：${record.summary.liveInventory.processingMonth}。此为申请快照，日常库存可继续更新。`"
      type="info"
      :closable="false"
    />
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-alert
      v-if="uploadProgress"
      :title="uploadProgress"
      type="info"
      :closable="false"
    />
    <el-alert
      v-if="ledgerSource?.warning"
      :title="ledgerSource.warning"
      type="warning"
      :closable="false"
    />
    <el-alert
      v-if="observer"
      title="正在查看他人的采购记录，仅供查看和下载。"
      type="info"
      :closable="false"
    />
    <el-alert
      v-if="viewingHistory"
      :title="`正在查看第${step}步历史信息；实际进度为第${actualStep}步，本页仅供查看和下载。`"
      type="info"
      :closable="false"
    />
    <SectionCard
      v-if="
        step === 1 &&
        (viewingHistory || observer) &&
        record &&
        record.status === 'succeeded'
      "
      title="第一步 · 原始上传文件"
      subtitle="保留本批次上传的库存总表、SKU均价表及可选退供表。"
    >
      <div class="legacy-file">
        <span>库存总表：{{ record.inventoryName }}</span
        ><el-button
          class="studio-primary"
          :disabled="busy"
          @click="download('source_inventory', record.inventoryName)"
          >下载库存总表</el-button
        >
      </div>
      <template v-if="record.summary.priceFiles">
        <div v-for="scope in priceScopes" :key="scope.key" class="legacy-file">
          <span
            >{{ scope.label }}：{{
              record.summary.priceFiles[scope.key]?.name || "尚未上传"
            }}</span
          >
          <el-button
            v-if="record.summary.priceFiles[scope.key]"
            class="studio-primary"
            :disabled="busy"
            @click="
              download(
                'source_prices_' + scope.key,
                record.summary.priceFiles[scope.key].name
              )
            "
            >下载原文件</el-button
          >
        </div>
      </template>
      <div v-else class="legacy-file">
        <span>历史SKU均价表：{{ record.pricesName }}</span>
        <el-button
          class="studio-primary"
          :disabled="busy"
          @click="download('source_prices', record.pricesName)"
          >下载历史均价表</el-button
        >
      </div>
      <div v-if="record.summary.returnSupply" class="legacy-file">
        <span>退供表：{{ record.summary.returnSupply.name }}</span
        ><el-button
          class="studio-primary"
          :disabled="busy"
          @click="download('source_return', record.summary.returnSupply.name)"
          >下载退供表</el-button
        >
      </div>
      <p v-else class="muted">本批次未上传退供表。</p>
      <p v-if="prepared" class="muted">
        若下载未自动开始，<a
          :href="prepared.url"
          :download="prepared.name"
          @click.prevent="download(prepared.key, prepared.name)"
          >点击保存 {{ prepared.name }}</a
        >（两分钟内有效）。
      </p>
    </SectionCard>
    <SectionCard
      v-if="step === 2 && (viewingHistory || observer) && record"
      title="第二步 · 初次生成文件"
      subtitle="下载上传转换时生成的原始四个结果文件；后续补充与运营方案可在下方查看和下载。"
    >
      <div v-for="file in record.files" :key="file.key" class="legacy-file">
        <span>{{ file.name }} · {{ file.rows }} 行</span
        ><el-button
          class="studio-primary"
          :disabled="busy"
          @click="download(file.key, file.name)"
          >下载初始文件</el-button
        >
      </div>
      <div class="upload-action">
        <el-button
          class="studio-primary"
          :disabled="busy"
          @click="download('all', '初始结果文件.zip')"
          >打包下载初始四文件</el-button
        >
      </div>
    </SectionCard>
    <SectionCard
      v-if="!taskId && record && actualStep > 1 && !observer && !viewingHistory"
      title="分仓均价文件（审批前必填）"
      subtitle="新增流程默认沿用日常已上传均价，也可分别重新上传；已生成流程使用独立文件版本，不随日常文件更新。"
    >
      <div class="upload-grid">
        <label v-for="scope in priceScopes" :key="scope.key">
          <strong>{{ scope.label }}</strong>
          <span>{{ scope.warehouses }}</span>
          <span>{{
            record.summary.priceFiles?.[scope.key]?.name || "尚未上传"
          }}</span>
          <span v-if="record.summary.priceFiles?.[scope.key]">
            {{
              record.summary.priceFiles[scope.key].inheritedFromDaily
                ? "沿用日常文件 · "
                : ""
            }}上传时间：{{
              priceTime(record.summary.priceFiles[scope.key].uploadedAt)
            }}
          </span>
          <template v-if="priceUploadAllowed">
            <input
              type="file"
              accept=".xlsx"
              :aria-label="scope.label"
              :disabled="busy"
              @change="choose($event, scope.key)"
            />
            <el-button
              class="studio-primary"
              :loading="busy"
              :disabled="busy || !prices[scope.key]"
              @click="uploadPrices(scope.key)"
              >上传并更新{{
                scope.key === "multi" ? "多平台" : "亚马逊"
              }}</el-button
            >
          </template>
          <el-button
            v-if="record.summary.priceFiles?.[scope.key]"
            class="studio-ghost"
            @click="
              download(
                'source_prices_' + scope.key,
                record.summary.priceFiles[scope.key].name
              )
            "
            >下载原文件</el-button
          >
        </label>
      </div>
      <p v-if="record.summary.missingPriceRows" class="muted">
        仍有
        {{ record.summary.missingPriceRows }}
        条清仓明细缺少价格，请补齐对应文件。
      </p>
      <p class="muted">
        每份.xlsx不超过100MB，需包含“产品均价”和“子体均价”。上传成功后重算金额；已发起审批不可替换。
      </p>
    </SectionCard>
    <SectionCard
      v-if="!taskId && record && step <= 3 && !locked"
      title="退供表（选传）"
      subtitle="第一至三步均可上传或替换；第四步将作为附加工作表并入多平台文件。"
    >
      <p v-if="record.summary.returnSupply">
        已上传：{{ record.summary.returnSupply.name }}
      </p>
      <p v-else class="muted">
        尚未上传。没有退供表也可以继续，进入第四步时需确认。
      </p>
      <UploadTemplateLink kind="supplier-return" name="退供表参考模板" />
      <input
        type="file"
        accept=".xlsx"
        aria-label="选择退供表"
        :disabled="busy"
        @change="returnFile = ($event.target as HTMLInputElement).files?.[0]"
      />
      <div class="upload-action">
        <el-button
          class="studio-primary"
          :loading="busy"
          :disabled="!returnFile || busy"
          @click="uploadReturn"
          >{{
            record.summary.returnSupply ? "上传并替换退供表" : "上传退供表"
          }}</el-button
        >
      </div>
    </SectionCard>
    <SectionCard
      v-if="step === 4 && record?.summary.disposal"
      title="第四步 · 处置文件"
      subtitle="四个弃置文件和一个延长在仓文件已生成并保存；核对后可分别发起飞书审批。"
    >
      <template v-if="!taskId && !observer" #extra>
        <el-button
          class="studio-primary"
          :disabled="busy || reviewBusy || !canReturnToPlans"
          @click="returnToPlans"
          >返回第三步修改</el-button
        >
      </template>
      <p v-if="!taskId && !observer" class="muted">
        {{
          canReturnToPlans
            ? "需要调整运营方案时，点击“返回第三步修改”。顶部步骤标题仅用于只读回看；修改后需重新生成处置文件。"
            : "已有审批或提交结果待核实，暂不能返回修改运营方案。"
        }}
      </p>
      <el-alert
        :title="
          record.summary.disposal.withoutReturn
            ? '本批次已确认无需退供表。'
            : '退供表已附加到多平台弃置文件中。'
        "
        type="info"
        :closable="false"
      />
      <div
        v-for="file in record.summary.disposal.files"
        :key="file.key"
        class="legacy-file"
      >
        <span>{{ file.name }} · {{ file.rows }} 条库存明细</span
        ><el-button
          class="studio-primary"
          :disabled="busy"
          @click="download('disposal_' + file.key, file.name)"
          >下载文件</el-button
        >
      </div>
      <div class="upload-action">
        <el-button
          class="studio-primary"
          :disabled="busy"
          @click="download('disposal_all', '采购清仓处置文件.zip')"
          >打包下载五个文件</el-button
        >
      </div>
      <p v-if="prepared" class="muted">
        若未自动开始下载，<a
          :href="prepared.url"
          :download="prepared.name"
          @click.prevent="download(prepared.key, prepared.name)"
          >点击保存 {{ prepared.name }}</a
        >（两分钟内有效）。
      </p>
    </SectionCard>
    <ApprovalPanel
      v-if="step === 4 && record && !taskId"
      :record="record"
      :readonly="observer"
      @changed="load"
    />
    <TransferPanel
      v-if="
        step === 4 &&
        record &&
        !taskId &&
        record.summary.approvals?.disposal?.instanceCode
      "
      :record="record"
      :readonly="observer"
      @changed="load"
      @download="download"
      @working="reviewBusy = $event"
    />
    <SectionCard
      v-if="step === 1 && !viewingHistory && !observer"
      title="获取库存"
      subtitle="使用每日五仓快照，核对和审批仅处理超120天库存大于0的成品及子体；全部正库存分析另行下载。"
    >
      <el-radio-group
        v-model="inputMode"
        :disabled="busy || record?.status === 'processing'"
        ><el-radio-button value="ledger">使用每日库存与方案</el-radio-button
        ><el-radio-button value="upload"
          >上传库存文件（备用）</el-radio-button
        ></el-radio-group
      >
      <p v-if="inputMode === 'ledger'">
        Shein本地仓、Temu本地仓、演示业务组09、演示业务组08、演示业务组07。本次读取最近成功同步的库存，并带入负责人已保存的日常方案；请核对取数时间。处理月份仅用于归档。
      </p>
      <el-alert
        v-if="inputMode === 'ledger' && ledgerSource"
        :closable="false"
        :type="ledgerSource.ready ? 'info' : 'warning'"
        :title="
          ledgerSource.ready
            ? `库存取数时间：${new Date(ledgerSource.queriedAt).toLocaleString('zh-CN')} · ${ledgerSource.rows}条仓库/SKU记录`
            : ledgerSource.error
        "
      />
      <el-date-picker
        v-if="inputMode === 'ledger'"
        v-model="processingMonth"
        type="month"
        value-format="YYYY-MM"
        aria-label="处理月份"
        :disabled="busy || record?.status === 'processing'"
      />
      <div class="upload-grid">
        <label v-if="inputMode === 'upload'"
          ><strong>仓库库存总表</strong
          ><UploadTemplateLink kind="inventory" name="库存总表模板" /><span
            >包含五个仓库的待处理库存信息</span
          ><input
            type="file"
            accept=".xlsx"
            :disabled="busy || record?.status === 'processing'"
            @change="choose($event, 'inventory')"
          /><span v-if="inventory">已选择：{{ inventory.name }}</span></label
        >
        <label v-for="scope in priceScopes" :key="scope.key">
          <strong>{{ scope.label }}（可后补）</strong>
          <span>{{ scope.warehouses }}</span>
          <span>{{
            dailyPriceSources[scope.key]?.name
              ? `默认使用：${dailyPriceSources[scope.key].name}`
              : "日常尚未提供本范围均价，可在此上传"
          }}</span>
          <span v-if="dailyPriceSources[scope.key]"
            >上传时间：{{
              priceTime(dailyPriceSources[scope.key].uploadedAt)
            }}</span
          >
          <input
            type="file"
            accept=".xlsx"
            :aria-label="scope.label"
            :disabled="busy || record?.status === 'processing'"
            @change="choose($event, scope.key)"
          />
          <span v-if="prices[scope.key]"
            >本流程替换为：{{ prices[scope.key].name }}</span
          >
        </label>
      </div>
      <p v-if="record?.status === 'processing'" class="muted">
        正在处理库存快照并生成文件。本页每5秒更新状态；可保存退出后从待办继续查看，请勿重复提交。
      </p>
      <div class="upload-note">
        <p>
          支持
          .xlsx，SKU均价表不超过100MB，其他文件不超过30MB。流程仅处理超120天库存大于0的明细；全部正库存可通过额外库存分析下载查看。
        </p>
        <p>文件完成上传后保存在本批次；尚未上传就退出的文件，需要重新选择。</p>
      </div>
      <el-alert
        v-if="record?.error"
        :title="record.error"
        type="error"
        :closable="false"
      />
      <div class="upload-action">
        <el-button
          class="studio-primary"
          :loading="busy"
          :disabled="
            (inputMode === 'upload' ? !inventory : !processingMonth) ||
            (inputMode === 'ledger' && !ledgerSource?.ready) ||
            record?.status === 'processing'
          "
          @click="inputMode === 'ledger' ? fetchLedger() : upload()"
          >{{
            inputMode === "ledger"
              ? "按当前库存与方案生成核对文件"
              : "上传并生成结果"
          }}</el-button
        ><el-button
          v-if="record?.status === 'processing'"
          class="studio-ghost"
          :disabled="busy"
          @click="load"
          >刷新处理状态</el-button
        >
      </div>
    </SectionCard>
    <template v-else-if="record && step >= 2 && step <= 3">
      <div class="batch-summary">
        <span>读取 {{ record.summary.inputRows }} 行</span
        ><span>保留 {{ record.summary.retainedRows }} 行</span
        ><span>子体 {{ record.summary.childRows }} 行</span
        ><span>生成 4 个文件</span>
      </div>
      <SectionCard
        v-if="legacy"
        title="历史生成文件"
        subtitle="此记录使用早期筛选规则，仅保留原始文件下载；请新增处理应用当前规则。"
      >
        <el-button
          class="studio-ghost"
          :disabled="busy"
          @click="download('all', '历史清仓文件.zip')"
          >打包下载原始四文件</el-button
        >
        <div v-for="file in record.files" :key="file.key" class="legacy-file">
          <span>{{ file.name }} · {{ file.rows }} 行</span
          ><el-button
            class="studio-ghost"
            :disabled="busy"
            @click="download(file.key, file.name)"
            >下载原文件</el-button
          >
        </div>
      </SectionCard>
      <ReviewWorkflow
        v-else
        :id="record.id"
        ref="reviewEditor"
        :key="record.id"
        :refresh-token="`${ledgerReload}:${priceRevision}`"
        :stage="step"
        :readonly="locked"
        @changed="work = $event"
        @working="reviewBusy = $event"
        @download="download"
      />
      <p v-if="prepared" class="muted">
        若下载未自动开始，<a
          :href="prepared.url"
          :download="prepared.name"
          @click.prevent="download(prepared.key, prepared.name)"
          >点击保存 {{ prepared.name }}</a
        >（两分钟内有效）。
      </p>
      <el-alert
        v-if="step === 3 && !viewingHistory && !observer"
        title="采购可直接进入第四步，无需等待方案全部填写或提交。空白方案归入非弃置文件；尚未发起审批时，可返回第三步修改并重新生成文件。"
        type="info"
        :closable="false"
      />
    </template>
    <PlanEditor
      v-else-if="taskId"
      ref="editor"
      :task-id="taskId"
      @locked="taskLocked = $event"
    />
    <div class="process-footer">
      <el-button
        v-if="step === 3 && !taskId && actualStep === 3 && !observer"
        class="studio-primary"
        :disabled="busy || reviewBusy"
        @click="returnToReview"
        >上一步，修改明细</el-button
      >
      <el-button
        v-else-if="step === 4 && !taskId && canReturnToPlans && !observer"
        class="studio-primary"
        :disabled="busy || reviewBusy"
        @click="returnToPlans"
        >上一步，修改运营方案</el-button
      >
      <span v-else class="muted">{{
        observer
          ? "只读查看不会修改记录。"
          : viewingHistory
            ? "历史查看不会改变实际处理进度。"
            : step === 1
              ? "取消将清除本次草稿；保存并退出可稍后继续。"
              : step === 2
                ? nextNote
                : taskLocked
                  ? "本批次已锁定，填写任务已结束，历史方案仍可查看。"
                  : "当前进度会保留在我的待办。"
      }}</span>
      <div class="footer-actions">
        <el-button
          v-if="step === 2 && !viewingHistory && !observer && unresolvedRows"
          class="studio-primary"
          :disabled="busy || reviewBusy"
          @click="reviewEditor?.openMissingRecipients()"
          >处理未匹配填写人（{{ unresolvedRows }}条）</el-button
        >
        <el-button
          v-if="viewingHistory"
          class="studio-primary"
          :disabled="busy || reviewBusy"
          @click="viewStep(actualStep)"
          >返回当前第{{ actualStep }}步</el-button
        >
        <el-button
          v-if="step === 1 && !taskId && !viewingHistory && !observer"
          class="studio-danger"
          :disabled="busy || !record"
          @click="cancelDraft"
          >取消</el-button
        >
        <el-button
          class="studio-ghost"
          :disabled="busy || reviewBusy"
          @click="saveExit"
          >{{ taskLocked || observer ? "返回列表" : "保存并退出" }}</el-button
        ><el-button
          v-if="step === 2 && !viewingHistory && !observer"
          class="studio-primary"
          :disabled="busy || reviewBusy || (!ready && record?.step !== 3)"
          @click="next"
          >{{ record?.step === 3 ? "返回运营方案" : "确认，下一步" }}</el-button
        ><el-button
          v-if="step === 3 && !taskId && actualStep === 3 && !observer"
          class="studio-primary"
          :disabled="
            busy || reviewBusy || !work || !work.disposalAmountConfirmed
          "
          @click="finishPlans"
          >确认，进入第四步</el-button
        >
      </div>
    </div>
  </div>
</template>

<style scoped lang="scss">
@use "@/style/studio-mixins" as studio;
.history-current {
  color: var(--brand-600);
  font-weight: 600;
}
.clearance-process {
  padding: 16px;
  display: grid;
  gap: 20px;
  min-width: 0;
}
.clearance-process :deep(.portal-page-header) {
  margin-bottom: 0;
}
.upload-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 32px;
  padding-block: 12px 24px;
}
.upload-grid label {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
  font-size: var(--text-base);
}
.upload-grid span,
.muted,
.upload-note {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
input {
  font: inherit;
  width: 100%;
  padding: 12px;
  border: 1px dashed var(--line-strong);
  border-radius: var(--radius-control);
}
.upload-note {
  padding-block: 16px;
  border-top: 1px solid var(--line);
}
.upload-action {
  display: flex;
  gap: 12px;
  justify-content: flex-end;
}
.batch-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 12px 28px;
  font-size: var(--text-reading);
  color: var(--ink-muted);
  padding-inline: 4px;
}
.process-footer {
  @include studio.card;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  padding: 18px 20px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-card);
  position: sticky;
  bottom: 12px;
  z-index: 5;
}
.footer-actions {
  display: flex;
  gap: 12px;
  margin-left: auto;
  flex-wrap: wrap;
}
.legacy-file {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  align-items: center;
  padding-block: 16px;
  border-bottom: 1px solid var(--line);
}
@media (max-width: 700px) {
  .upload-grid {
    grid-template-columns: 1fr;
  }
  .clearance-process :deep(.el-step__description) {
    display: none;
  }
  .clearance-process :deep(.el-step__title) {
    font-size: var(--text-sm);
  }
}
</style>
