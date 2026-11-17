<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import FactList from "@/components/portal/FactList.vue";
import FactItem from "@/components/portal/FactItem.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import StepList from "@/components/portal/StepList.vue";
import MaterialsPanel from "@/views/fba-invoice/MaterialsPanel.vue";
import {
  getAutomationJob,
  getAutomationProductProblems,
  retryAutomationJob,
  forceManualAutomationJob,
  reconcileAutomationJob,
  confirmAbsentAutomationJob,
  downloadAutomationFile,
  statusLabels,
  statusTones,
  type JobDetail,
  type ProductProblems
} from "@/api/fba-automation";

import {
  detailState,
  handoffLocation,
  recoveryActionState,
  groupedReconciliationEvents
} from "./detail-state";
import { portalRunPending, submissionState } from "./submission-state";
import { listLocation } from "./list-location";
import CatalogIssueList from "./CatalogIssueList.vue";
import { productProblemKey } from "./product-problems";

defineOptions({ name: "FbaAutomationJob" });
const route = useRoute();
const router = useRouter();
const job = ref<JobDetail | null>(null);
const loading = ref(false);
const busy = ref("");
const error = ref("");
let sequence = 0;
let alive = true;
let timer: ReturnType<typeof setTimeout> | undefined;
const jobId = computed(() => String(route.params.jobId || ""));
const productProblems = ref<ProductProblems | null>(null);
const problemLoading = ref(false);
const problemError = ref("");
const problemKey = computed(() => productProblemKey(job.value));
let problemSequence = 0;
async function loadProductProblems() {
  const key = problemKey.value;
  if (!key) return;
  const seq = ++problemSequence;
  problemLoading.value = true;
  problemError.value = "";
  try {
    const data = await getAutomationProductProblems(jobId.value);
    if (alive && seq === problemSequence && key === problemKey.value)
      productProblems.value = data;
  } catch (e: any) {
    if (alive && seq === problemSequence && key === problemKey.value)
      problemError.value = message(e);
  } finally {
    if (seq === problemSequence) problemLoading.value = false;
  }
}
watch(
  problemKey,
  () => {
    problemSequence++;
    productProblems.value = null;
    problemLoading.value = false;
    problemError.value = "";
    if (problemKey.value) void loadProductProblems();
  },
  { flush: "sync" }
);
function message(e: any) {
  const detail = e?.response?.data?.detail;
  return typeof detail === "string"
    ? detail
    : detail?.message || "请求未完成，请刷新查询结果";
}
function time(value: string | null) {
  return value ? value.replace("T", " ").slice(0, 19) : "尚未登记";
}
async function load(mask = true) {
  const seq = ++sequence;
  if (mask) loading.value = true;
  clearTimeout(timer);
  try {
    const data = await getAutomationJob(jobId.value);
    if (!alive || seq !== sequence) return;
    job.value = data;
    error.value = "";
  } catch (e: any) {
    if (alive && seq === sequence) error.value = message(e);
  } finally {
    if (seq === sequence) loading.value = false;
    if (
      alive &&
      seq === sequence &&
      (job.value?.status === "RUNNING" ||
        job.value?.status === "WAITING_DATA" ||
        job.value?.status === "QUEUED" ||
        portalRunPending(job.value?.manualRun) ||
        portalRunPending(job.value?.relatedManualRun))
    )
      timer = setTimeout(() => void load(false), 5000);
  }
}
async function action(kind: "retry" | "reconcile") {
  if (busy.value || !job.value?.allowedActions.includes(kind)) return;
  const id = jobId.value;
  busy.value = kind;
  sequence++;
  clearTimeout(timer);
  try {
    const result = await (kind === "retry"
      ? retryAutomationJob(id)
      : reconcileAutomationJob(id));
    if (!alive || jobId.value !== id) return;
    job.value = result;
    if (kind === "retry") ElMessage.success("已排队，从已保存步骤恢复");
    else if (result.allowedActions.includes("retry"))
      ElMessage.success("已核实，可以在下方继续执行");
    else ElMessage.warning("请在「下一步处理」中选择后续操作");
  } catch (e: any) {
    if (alive && jobId.value === id) ElMessage.error(message(e));
  } finally {
    busy.value = "";
    if (alive && jobId.value === id) await load(false);
  }
}
async function download(kind: "plan" | "label" | "invoice") {
  busy.value = "download";
  try {
    const blob = await downloadAutomationFile(jobId.value, kind);
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download =
      kind === "plan"
        ? job.value!.filename
        : job.value!.artifacts[kind]!.filename;
    link.click();
    URL.revokeObjectURL(url);
  } catch (e: any) {
    ElMessage.error(message(e));
  } finally {
    busy.value = "";
  }
}
async function confirmAbsent(target: "automatic" | "manual") {
  const current = job.value;
  if (busy.value || !current?.allowedActions.includes("confirmAbsent")) return;
  const checkId = current.inputs.createRecovery?.checkId;
  const manual = target === "manual";
  busy.value = "confirmAbsent";
  clearTimeout(timer);
  try {
    await ElMessageBox.prompt(
      `请先核对 ${current.shopName} 卖家后台的入仓计划和货件，确认「${current.inputs.createRecovery.expectedName}」未创建。误确认可能重复建单。输入审批编号 ${current.serialNumber}，系统会再次核实，${manual ? "停止原自动任务，允许你到 FBA 补货入库手动创建" : "按原文件恢复自动任务"}。`,
      manual ? "确认未创建并转人工" : "确认未创建并自动恢复",
      {
        confirmButtonText: manual ? "已核对，转人工" : "已核对，自动恢复",
        cancelButtonText: "取消",
        inputValidator: value =>
          value === current.serialNumber || "请输入当前审批编号",
        closeOnClickModal: false
      }
    );
    if (!alive || jobId.value !== current.jobId) return;
    const result = await confirmAbsentAutomationJob(
      current.jobId,
      checkId,
      target
    );
    if (!alive || jobId.value !== current.jobId) return;
    job.value = result;
    if (result.status === (manual ? "MANUAL_TAKEN_OVER" : "QUEUED"))
      ElMessage.success(
        manual
          ? "已转人工，点击查看门户货件后重新读取并预览"
          : "已排队，按原文件恢复"
      );
    else
      ElMessage.warning(
        result.error?.message || "当前结果仍待核实，尚未恢复或转人工"
      );
  } catch (e: any) {
    if (
      alive &&
      jobId.value === current.jobId &&
      e !== "cancel" &&
      e !== "close"
    )
      ElMessage.error(message(e));
  } finally {
    busy.value = "";
    if (alive) await load(false);
  }
}
const display = computed(() => (job.value ? detailState(job.value) : null));
const recoveryAction = computed(() =>
  job.value ? recoveryActionState(job.value) : null
);
const eventGroups = computed(() =>
  groupedReconciliationEvents(job.value?.events || [])
);
const compactOriginal = computed(() => {
  const current = job.value;
  if (!current?.originalError) return false;
  const original = current.originalError;
  return (
    current.status === "MANUAL_TAKEN_OVER" ||
    !!current.relatedManualRun ||
    (current.catalogReport && original.message === current.error?.message) ||
    current.events.some(
      event => event.catalogSummary && event.message === original.message
    )
  );
});
async function forceManual() {
  const current = job.value;
  if (busy.value || !current?.allowedActions.includes("forceManual")) return;
  busy.value = "forceManual";
  sequence++;
  clearTimeout(timer);
  try {
    const result = await forceManualAutomationJob(current.jobId);
    if (!alive || current.jobId !== jobId.value) return;
    job.value = result;
    ElMessage.success("已强制转人工，可以在门户创建");
    await router.push(handoffLocation(result));
  } catch (e: any) {
    if (alive && current.jobId === jobId.value) ElMessage.error(message(e));
  } finally {
    busy.value = "";
  }
}
const portalResult = computed(() =>
  job.value?.relatedManualRun
    ? submissionState(
        job.value.relatedManualRun,
        "",
        job.value.status === "MANUAL_TAKEN_OVER" ? "handoff" : "job"
      )
    : null
);
const manualResult = computed(
  () =>
    display.value?.manualInvoice ||
    (job.value?.manualRun
      ? submissionState(job.value.manualRun, "", "handoff")
      : null)
);
const progress = computed(() => {
  if (!job.value) return [];
  const j = job.value;
  const values: [string, string, boolean][] = [
    [
      "preflight",
      "预检查",
      Boolean(j.inputs.preflightPassed || j.steps.length)
    ],
    ["plan", "规划原货件", Boolean(j.inputs.proposal)],
    ["confirm", "确认方案", Boolean(j.inputs.confirmed)],
    ["label", "归档箱标", Boolean(j.artifacts.label)],
    ["labelComment", "发布箱标评论", Boolean(j.comments.label)],
    ["invoice", "生成发票", Boolean(j.artifacts.invoice)],
    ["invoiceComment", "发布发票评论", Boolean(j.comments.invoice)]
  ];
  // 自动步骤串行运行。旧记录可能缺少早期快照，但后续产物能证明前置步骤已经完成。
  const lastCompleted = values
    .map(([, , recorded]) => recorded)
    .lastIndexOf(true);
  let first = true;
  return values.map(([key, title], index) => {
    const done = index <= lastCompleted;
    let status: "done" | "run" | "fail" | "unknown" | "wait" = done
      ? "done"
      : "wait";
    let desc = "";
    if (!done && first) {
      first = false;
      status =
        j.status === "RUNNING"
          ? "run"
          : j.status === "NEEDS_RECONCILIATION"
            ? "unknown"
            : ["FAILED", "PARTIAL_SUCCESS"].includes(j.status)
              ? "fail"
              : "wait";
      desc = j.step;
    }
    if (!done && status === "wait" && display.value?.stopped)
      desc = "前一步未完成，尚未执行";
    return { key, title, status, desc };
  });
});
const operationNames: Record<string, string> = {
  create_inbound_plan: "创建入仓计划",
  set_prep_details: "设置预处理",
  generate_packing_options: "生成包装方案",
  confirm_packing_option: "确认包装方案",
  set_packing_information: "提交装箱信息",
  generate_placement_options: "生成入仓配置",
  generate_transportation_options: "生成运输方案",
  generate_delivery_window_options: "生成送达窗口",
  confirm_placement_option: "确认入仓配置",
  confirm_delivery_window_option: "确认送达窗口",
  confirm_transportation_options: "确认运输方案"
};
const stepLabels: Record<string, string> = {
  PREPARED: "请求已登记",
  SUBMITTED: "远端已接收",
  SUCCEEDED: "成功",
  FAILED: "明确失败",
  UNKNOWN: "待核实"
};
const noticeTone = computed(() =>
  job.value?.status === "FAILED" ? "danger" : "warning"
);
watch(jobId, () => {
  job.value = null;
  void load();
});
onMounted(() => void load());
onBeforeUnmount(() => {
  alive = false;
  sequence++;
  problemSequence++;
  clearTimeout(timer);
});
</script>

<template>
  <div class="automation-detail">
    <PageHeader
      title="FBA 自动任务详情"
      icon="ri/task-line"
      :subtitle="job ? job.serialNumber + ' · ' + job.shopName : '正在读取任务'"
    >
      <el-button
        class="studio-ghost"
        @click="router.push(listLocation(route.query))"
        >任务列表</el-button
      >
      <el-button
        class="studio-ghost"
        :loading="loading"
        :disabled="!!busy"
        @click="load()"
        >刷新</el-button
      >
    </PageHeader>
    <NoticeBar
      v-if="error"
      tone="danger"
      title="查询未完成"
      :description="error"
    />
    <div
      v-loading="loading"
      :inert="loading || busy ? true : undefined"
      class="body"
    >
      <template v-if="job && display">
        <NoticeBar
          v-if="
            !job.relatedManualRun &&
            (job.status === 'FAILED' || job.status === 'MANUAL_TAKEN_OVER') &&
            job.warnings.length
          "
          tone="warning"
          title="处理提示"
          :description="job.warnings.join('；')"
        />
        <NoticeBar
          v-if="job.relatedManualRun && portalResult"
          :tone="
            portalResult.tone === 'danger'
              ? 'danger'
              : portalResult.tone === 'warning'
                ? 'warning'
                : 'info'
          "
          :title="portalResult.label"
          :description="portalResult.description"
        >
          <template #actions>
            <el-button
              class="studio-ghost"
              @click="
                router.push({
                  path: '/fba-inbound/index',
                  query: { runId: job.relatedManualRun.runId }
                })
              "
              >查看门户货件</el-button
            >
          </template>
        </NoticeBar>
        <NoticeBar
          v-else-if="job.status === 'MANUAL_TAKEN_OVER'"
          tone="info"
          title="已转门户人工处理"
          :description="
            display.manualInvoice?.description ||
            (job.manualRun
              ? '货件号和目的仓显示门户记录的最新结果；下方保留自动执行历史。'
              : '可用本次审批编号进入 FBA 补货入库，选择打包表继续。')
          "
        >
          <template v-if="job.manualRun || !display.manualInvoice" #actions>
            <el-button
              class="studio-ghost"
              @click="
                router.push(
                  job.manualRun
                    ? {
                        path: '/fba-inbound/index',
                        query: { runId: job.manualRun.runId }
                      }
                    : handoffLocation(job)
                )
              "
              >{{ job.manualRun ? "查看门户货件" : "进入补货入库" }}</el-button
            >
          </template>
        </NoticeBar>
        <NoticeBar
          v-else-if="job.status === 'QUEUED' || job.status === 'RUNNING'"
          tone="info"
          :title="job.status === 'QUEUED' ? '任务正在排队' : '自动任务执行中'"
          :description="
            job.status === 'QUEUED'
              ? '等待自动服务接单，页面会自动更新。'
              : job.step
          "
        />
        <NoticeBar
          v-else-if="problemKey"
          stacked
          :tone="noticeTone"
          title="Amazon 拒绝了本次入仓操作"
        >
          <span class="problem-report">
            <template v-if="productProblems?.items.length">
              <span
                v-for="item in productProblems.items"
                :key="item.msku"
                class="problem-item"
              >
                <strong v-if="item.msku"
                  >MSKU <span class="identifier">{{ item.msku }}</span></strong
                >
                <strong v-else>Amazon 未提供具体 MSKU</strong>
                <span class="problem-reasons">
                  <span v-for="reason in item.reasons" :key="reason.code">
                    {{ reason.reason }}（{{ reason.code }}）
                  </span>
                </span>
              </span>
              <span
                ><strong>处理建议</strong> · {{ job.shopName }} ·
                {{ productProblems.nextStep }}</span
              >
            </template>
            <span
              v-else-if="problemLoading"
              class="problem-pending"
              role="status"
            >
              <span>正在读取商品拒收原因…</span>
              <span
                class="motion-skeleton problem-placeholder"
                aria-hidden="true"
              />
            </span>
            <span v-else>{{ job.error?.message }}</span>
            <span v-if="problemError">{{ problemError }}</span>
          </span>
          <template #actions>
            <el-button
              class="studio-ghost"
              :loading="problemLoading"
              @click="loadProductProblems"
            >
              重新查询商品问题
            </el-button>
          </template>
        </NoticeBar>
        <NoticeBar
          v-else-if="job.error"
          :tone="noticeTone"
          :title="
            job.step && job.step !== statusLabels[job.status]
              ? statusLabels[job.status] + ' · ' + job.step
              : statusLabels[job.status]
          "
          :description="job.catalogReport?.summary || job.error.message"
        />
        <SectionCard
          v-if="job.materialRequestId && job.invoiceId"
          title="发票产品资料"
        >
          <MaterialsPanel
            :invoice-id="job.invoiceId"
            :updated-at="job.updatedAt"
            @resumed="load(false)"
          />
        </SectionCard>
        <SectionCard
          v-if="!job.relatedManualRun && job.catalogReport?.groups.length"
          title="商品包装检查明细"
        >
          <CatalogIssueList :groups="job.catalogReport.groups" />
        </SectionCard>
        <SectionCard
          v-if="recoveryAction"
          title="下一步处理"
          :subtitle="problemKey ? undefined : recoveryAction.title"
        >
          <p v-if="job.catalogReport && job.allowedActions.includes('retry')">
            {{ job.catalogReport.nextStep }}
          </p>
          <p v-if="!problemKey || job.shipmentCodes.length">
            {{ recoveryAction.description }}
          </p>
          <p v-else-if="job.allowedActions.includes('forceManual')">
            转人工会停止原自动任务。请先确认这票是否已有货件。
          </p>
          <FactList v-if="job.inputs.createRecovery?.state === 'BLOCKED'">
            <FactItem label="待核对的计划">{{
              job.inputs.createRecovery.candidateIds?.join("、")
            }}</FactItem>
          </FactList>
          <el-space wrap>
            <el-button
              v-if="job.allowedActions.includes('retry')"
              class="studio-primary"
              :loading="busy === 'retry'"
              @click="action('retry')"
              >{{
                problemKey && recoveryAction.retryLabel === "重试失败步骤"
                  ? "处理后重试"
                  : recoveryAction.retryLabel
              }}</el-button
            >
            <el-button
              v-if="job.allowedActions.includes('confirmAbsent')"
              class="studio-primary"
              @click="confirmAbsent('automatic')"
              >确认未创建并自动恢复</el-button
            >
            <el-button
              v-if="job.allowedActions.includes('reconcile')"
              :class="
                job.allowedActions.includes('retry') ||
                job.allowedActions.includes('confirmAbsent')
                  ? 'studio-ghost'
                  : 'studio-primary'
              "
              :loading="busy === 'reconcile'"
              @click="action('reconcile')"
              >核实处理结果</el-button
            >
            <el-button
              v-if="job.allowedActions.includes('forceManual')"
              class="studio-ghost"
              :loading="busy === 'forceManual'"
              @click="forceManual"
              >强制转人工创建</el-button
            >
          </el-space>
        </SectionCard>
        <SectionCard
          v-if="job.relatedManualRun && portalResult"
          title="门户处理结果"
          variant="strong"
        >
          <template #extra>
            <StatusBadge :tone="portalResult.tone">{{
              portalResult.label
            }}</StatusBadge>
          </template>
          <FactList>
            <FactItem label="处理状态">{{ portalResult.step }}</FactItem>
            <FactItem label="货件号">{{ portalResult.shipment }}</FactItem>
            <FactItem label="目的仓">{{ portalResult.warehouse }}</FactItem>
            <FactItem label="入仓计划">{{
              job.relatedManualRun.inboundPlanId || "门户尚未返回入仓计划"
            }}</FactItem>
            <FactItem label="箱标 / 发票"
              >请到门户货件查看文件及审批评论</FactItem
            >
          </FactList>
        </SectionCard>
        <SectionCard
          :title="job.relatedManualRun ? '原自动执行结果' : '执行结果'"
          :variant="job.relatedManualRun ? 'default' : 'strong'"
        >
          <template #extra
            ><StatusBadge :tone="statusTones[job.status]">{{
              statusLabels[job.status]
            }}</StatusBadge></template
          >
          <FactList>
            <FactItem
              v-if="
                job.relatedManualRun &&
                job.error &&
                (job.catalogReport?.summary ||
                  job.error.message !== job.originalError?.message)
              "
              label="原失败原因"
              >{{ job.catalogReport?.summary || job.error.message }}</FactItem
            >
            <FactItem label="当前步骤">{{ job.step }}</FactItem>
            <FactItem v-if="manualResult" label="门户处理状态">{{
              manualResult.step
            }}</FactItem>
            <FactItem label="货件号">{{ display.shipment }}</FactItem>
            <FactItem label="目的仓">{{ display.warehouse }}</FactItem>
            <FactItem label="箱标">
              <el-button
                v-if="job.artifacts.label"
                text
                class="row-action"
                @click="download('label')"
                >{{ job.artifacts.label.filename }}</el-button
              >
              <span v-else class="muted">{{ display.missingFile }}</span>
            </FactItem>
            <FactItem label="发票">
              <el-button
                v-if="job.artifacts.invoice"
                text
                class="row-action"
                @click="download('invoice')"
                >{{ job.artifacts.invoice.filename }}</el-button
              >
              <span v-else class="muted">{{
                display.manualInvoice?.invoice || display.missingFile
              }}</span>
            </FactItem>
            <FactItem label="审批评论"
              >箱标：{{ display.comment("label") }}；发票：{{
                display.comment("invoice")
              }}</FactItem
            >
          </FactList>
          <el-button
            v-if="!recoveryAction && job.allowedActions.includes('forceManual')"
            class="studio-ghost"
            :loading="busy === 'forceManual'"
            @click="forceManual"
            >强制转人工创建</el-button
          >
        </SectionCard>
        <SectionCard
          v-if="job.relatedManualRun && job.catalogReport?.groups.length"
          title="原自动任务包装检查"
        >
          <details>
            <summary>查看原自动任务失败时的商品明细</summary>
            <CatalogIssueList :groups="job.catalogReport.groups" />
          </details>
        </SectionCard>
        <SectionCard v-if="problemKey" title="诊断记录">
          <details>
            <summary>查看操作号和原始报错</summary>
            <FactList>
              <FactItem v-if="productProblems?.operationId" label="原操作号">{{
                productProblems.operationId
              }}</FactItem>
              <FactItem v-if="productProblems?.failedAt" label="拒收时间">{{
                time(productProblems.failedAt)
              }}</FactItem>
              <FactItem v-if="job.error" label="当次报错">{{
                job.error.message
              }}</FactItem>
              <template v-if="job.originalError">
                <FactItem label="首次报错时间">{{
                  time(job.originalError.at)
                }}</FactItem>
                <FactItem v-if="job.originalError.step" label="当时步骤">{{
                  job.originalError.step
                }}</FactItem>
                <FactItem
                  v-if="job.originalError.message !== job.error?.message"
                  label="原始报错"
                  >{{ job.originalError.message }}</FactItem
                >
              </template>
            </FactList>
            <p v-if="productProblems" class="muted">
              {{ productProblems.note }}
            </p>
          </details>
        </SectionCard>
        <SectionCard v-else-if="job.originalError" title="原始报错">
          <component :is="compactOriginal ? 'details' : 'div'">
            <summary v-if="compactOriginal">查看当时的完整记录</summary>
            <FactList>
              <FactItem label="发生时间">{{
                time(job.originalError.at)
              }}</FactItem>
              <FactItem v-if="job.originalError.step" label="当时步骤">{{
                job.originalError.step
              }}</FactItem>
              <FactItem label="原因">{{ job.originalError.message }}</FactItem>
            </FactList>
          </component>
        </SectionCard>
        <div class="detail-grid">
          <SectionCard
            :title="job.relatedManualRun ? '原自动任务输入' : '固定输入'"
          >
            <FactList>
              <FactItem label="原件"
                ><el-button text class="row-action" @click="download('plan')">{{
                  job.filename
                }}</el-button></FactItem
              >
              <FactItem label="服务商">{{
                job.inputs.vendorDisplay || job.vendor || display.missingInput
              }}</FactItem>
              <FactItem label="发货人（审批发起人）">{{
                job.approvalInitiator || "暂未获取审批发起人姓名"
              }}</FactItem>
              <FactItem label="部门 / 目的国">{{
                [job.inputs.department, job.inputs.country]
                  .filter(Boolean)
                  .join(" / ") || display.missingInput
              }}</FactItem>
              <FactItem label="发货日期">{{ job.inputs.shipDate }}</FactItem>
              <FactItem label="发货地址">{{ display.address }}</FactItem>
              <FactItem label="调用方">{{ job.clientId }}</FactItem>
              <FactItem label="任务号"
                ><span class="identifier">{{ job.jobId }}</span></FactItem
              >
              <FactItem label="入仓计划">{{ display.plan }}</FactItem>
              <FactItem label="接收 / 更新"
                >{{ time(job.createdAt) }} / {{ time(job.updatedAt) }}</FactItem
              >
              <FactItem label="最近心跳">{{ time(job.heartbeatAt) }}</FactItem>
            </FactList>
          </SectionCard>
          <SectionCard
            :title="
              job.relatedManualRun || job.status === 'MANUAL_TAKEN_OVER'
                ? '自动执行历史'
                : '执行进度'
            "
            ><StepList :steps="progress"
          /></SectionCard>
        </div>
        <SectionCard
          v-if="job.steps.length"
          title="Amazon 写步骤"
          subtitle="请求与异步结果记录"
          flush
        >
          <el-table :data="job.steps" class="studio-table">
            <el-table-column label="步骤" min-width="200"
              ><template #default="{ row }">{{
                operationNames[row.step_key.split(":")[0]] || row.step_key
              }}</template></el-table-column
            >
            <el-table-column label="结果" width="140"
              ><template #default="{ row }">{{
                stepLabels[row.state] || row.state
              }}</template></el-table-column
            >
            <el-table-column
              label="操作号"
              prop="operation_id"
              min-width="300"
            />
            <el-table-column
              label="次数"
              prop="attempt"
              width="75"
              align="right"
            />
          </el-table>
        </SectionCard>
        <SectionCard
          title="事件与群通知"
          subtitle="连续相同的核实结果合并显示，可展开查看每次记录；原始报错保留"
          flush
        >
          <ol class="events">
            <li v-for="{ event, repeats } in eventGroups" :key="event.id">
              <div>
                {{ event.catalogSummary || event.message
                }}<span v-if="repeats.length > 1"
                  >（连续 {{ repeats.length }} 次核实结果相同）</span
                >
              </div>
              <div class="muted">
                {{ time(event.created_at)
                }}<template v-if="event.notify_state !== 'NONE'">
                  · 群通知：{{
                    {
                      PENDING: "待发送",
                      SENDING: "发送中",
                      RETRY: "等待重试",
                      SENT: "已发送",
                      FAILED: "发送失败"
                    }[event.notify_state] || event.notify_state
                  }}
                  · 已尝试 {{ event.notify_attempts }} 次</template
                >
              </div>
              <details v-if="event.catalogSummary">
                <summary>查看当次报错原文</summary>
                <p>{{ event.message }}</p>
              </details>
              <details v-if="repeats.length > 1">
                <summary>查看每次核实记录</summary>
                <div v-for="record in repeats" :key="record.id">
                  {{ time(record.created_at) }} · {{ record.message }}
                </div>
              </details>
              <div v-if="event.detail?.notifyError" class="warning">
                {{ event.detail.notifyError }}
              </div>
            </li>
          </ol>
          <EmptyState
            v-if="!job.events.length"
            size="compact"
            title="暂无执行事件"
            description="执行进程开始处理后会记录步骤"
          />
        </SectionCard>
      </template>
      <EmptyState
        v-else-if="!loading"
        title="无法读取任务"
        description="请确认任务号和管理员权限后刷新"
      />
    </div>
  </div>
</template>

<style scoped lang="scss">
.automation-detail,
.body {
  display: grid;
  gap: 16px;
  color: var(--ink-body);
  font-size: var(--text-base);
}
.detail-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr);
  gap: 16px;
}
.muted {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.problem-report {
  display: grid;
  gap: 8px;
  min-block-size: 4em;
  overflow-wrap: anywhere;
}
.problem-pending {
  display: grid;
  align-content: start;
  gap: 8px;
}
.problem-placeholder {
  inline-size: 70%;
  block-size: var(--text-base);
}
.problem-item {
  display: grid;
  grid-template-columns: minmax(12em, 0.3fr) minmax(0, 1fr);
  gap: 4px 16px;
}
.problem-reasons {
  display: grid;
  gap: 4px;
}
summary {
  cursor: pointer;
  color: var(--brand-ink);
}
.identifier {
  overflow-wrap: anywhere;
  font-family: var(--font-mono);
}
.row-action {
  color: var(--ink-muted);
  white-space: normal;
  height: auto;
  text-align: left;
  padding: 0;
}
.events {
  list-style: none;
  padding: 0;
  margin: 0;
}
.events li {
  padding: 14px 16px;
  border-bottom: 1px solid var(--line);
  overflow-wrap: anywhere;
}
.events li:last-child {
  border-bottom: 0;
}
.warning {
  color: var(--warning-ink);
}
@media (max-width: 900px) {
  .detail-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
@media (max-width: 640px) {
  .problem-item {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
