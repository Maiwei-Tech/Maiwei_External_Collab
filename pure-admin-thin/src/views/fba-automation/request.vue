<script setup lang="ts">
import { computed, ref, watch, onBeforeUnmount } from "vue";
import { useRoute, useRouter } from "vue-router";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import FactList from "@/components/portal/FactList.vue";
import FactItem from "@/components/portal/FactItem.vue";
import {
  getSubmission,
  resubmitSubmission,
  type SubmissionDetail
} from "@/api/fba-automation";
import { portalRunPending, submissionState } from "./submission-state";
import { listLocation } from "./list-location";

defineOptions({ name: "FbaAutomationRequest" });
const route = useRoute();
const router = useRouter();
const data = ref<SubmissionDetail | null>(null);
const view = computed(() =>
  submissionState(data.value?.manualRun, data.value?.error.message)
);
const canResubmit = computed(() =>
  data.value?.allowedActions?.includes("resubmit")
);
const banner = computed(() => {
  if (data.value?.relatedJobId)
    return { tone: "info" as const, title: "自动服务已接单" };
  if (canResubmit.value)
    return { tone: "warning" as const, title: "未找到已接单的自动任务" };
  return {
    tone:
      view.value.tone === "danger"
        ? ("danger" as const)
        : view.value.tone === "warning"
          ? ("warning" as const)
          : ("info" as const),
    title: data.value?.manualRun
      ? view.value.label
      : "未接单 · 未进入自动发货执行",
    description: view.value.description
  };
});
const error = ref("");
const loading = ref(false);
const submitting = ref(false);
const needsFile = ref(false);
const submitError = ref("");
const original = ref<HTMLInputElement>();
function openJob(id: string) {
  return router.push({
    path: "/fba-automation/jobs/" + id,
    query: listLocation(route.query).query
  });
}
async function resubmit(file?: File) {
  if (!data.value || submitting.value) return;
  const eventId = data.value.eventId;
  submitting.value = true;
  submitError.value = "";
  try {
    const result = await resubmitSubmission(eventId, file);
    if (alive && data.value?.eventId === eventId) await openJob(result.jobId);
  } catch (e: any) {
    if (alive && data.value?.eventId === eventId) {
      const detail = e?.response?.data?.detail;
      needsFile.value = needsFile.value || detail?.code === "ORIGINAL_REQUIRED";
      submitError.value =
        detail?.message ||
        "暂时没收到提交结果，请再点一次，系统会先查已有任务。";
      if (detail?.code === "RESUBMIT_BLOCKED") await load(false);
    }
  } finally {
    if (data.value?.eventId === eventId) submitting.value = false;
  }
}
function selected(event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = "";
  if (file) void resubmit(file);
}
let sequence = 0;
let alive = true;
let timer: ReturnType<typeof setTimeout> | undefined;
async function load(mask = true) {
  const current = ++sequence;
  clearTimeout(timer);
  if (mask) loading.value = true;
  error.value = "";
  try {
    const result = await getSubmission(String(route.params.requestId));
    if (current === sequence) data.value = result;
  } catch (e: any) {
    if (current === sequence)
      error.value =
        e?.response?.data?.detail?.message || "无法读取提交记录，请刷新重试";
  } finally {
    if (alive && current === sequence) {
      loading.value = false;
      if (portalRunPending(data.value?.manualRun))
        timer = setTimeout(() => void load(false), 5000);
    }
  }
}
watch(
  () => route.params.requestId,
  () => {
    data.value = null;
    needsFile.value = false;
    submitting.value = false;
    submitError.value = "";
    void load();
  },
  { immediate: true }
);
onBeforeUnmount(() => {
  alive = false;
  sequence++;
  clearTimeout(timer);
});
</script>

<template>
  <div class="submission-page gap-4">
    <PageHeader
      title="FBA 提交详情"
      icon="ri/task-line"
      :subtitle="
        data ? data.serialNumber + ' · ' + data.shopName : '读取提交记录'
      "
    >
      <el-button
        class="studio-ghost"
        @click="router.push(listLocation(route.query))"
        >提交列表</el-button
      >
      <el-button class="studio-ghost" :loading="loading" @click="load()"
        >刷新</el-button
      >
    </PageHeader>
    <NoticeBar
      v-if="error"
      tone="danger"
      title="读取失败"
      :description="error"
    />
    <template v-if="data">
      <NoticeBar v-bind="banner" />
      <SectionCard v-if="data.manualRun" title="门户处理结果" variant="strong">
        <FactList>
          <FactItem label="处理状态">{{ view.step }}</FactItem>
          <FactItem label="货件号">{{ view.shipment }}</FactItem>
          <FactItem label="入仓仓库">{{ view.warehouse }}</FactItem>
          <FactItem label="门户记录">{{ data.manualRun.runId }}</FactItem>
        </FactList>
      </SectionCard>
      <SectionCard title="下一步处理" variant="strong">
        <p v-if="!needsFile && !submitError">{{ data.nextStep }}</p>
        <p v-if="submitError" role="alert">{{ submitError }}</p>
        <p v-if="data.manualRunId">关联人工记录：{{ data.manualRunId }}</p>
        <el-button
          v-if="data.relatedJobId"
          class="studio-primary"
          @click="openJob(data.relatedJobId)"
          >查看自动任务</el-button
        >
        <template v-if="canResubmit">
          <input
            ref="original"
            type="file"
            hidden
            accept=".xls,.xlsx"
            @change="selected"
          />
          <el-button
            class="studio-primary"
            :loading="submitting"
            @click="needsFile ? original?.click() : resubmit()"
            >{{
              needsFile ? "选择原 Excel 并重新提交" : "重新提交自动发货"
            }}</el-button
          >
        </template>
        <el-button
          v-if="data.relatedUrl"
          class="studio-primary"
          @click="router.push(data.relatedUrl)"
          >查看门户货件记录</el-button
        >
      </SectionCard>
      <SectionCard
        title="原自动提交信息"
        subtitle="此处保留提交时的校验结果，不代表门户当前处理结果"
      >
        <FactList>
          <FactItem label="审批编号">{{ data.serialNumber }}</FactItem>
          <FactItem label="店铺">{{ data.shopName }}</FactItem>
          <FactItem label="原件名称">{{ data.filename }}</FactItem>
          <FactItem label="提交时间">{{
            data.createdAt.replace("T", " ")
          }}</FactItem>
          <FactItem label="请求号">{{ data.requestId }}</FactItem>
          <FactItem label="提交时原因">{{ data.error.message }}</FactItem>
        </FactList>
      </SectionCard>
      <SectionCard
        v-if="data.duplicateMskus?.length"
        :title="'原件重复 MSKU（' + data.duplicateMskus.length + ' 个）'"
        subtitle="行号对应当次上传文件中发货计划所在工作表；修改后的门户原件可能不同"
        flush
      >
        <el-table :data="data.duplicateMskus" class="studio-table">
          <el-table-column label="MSKU" prop="msku" min-width="180" />
          <el-table-column label="重复所在行" min-width="180">
            <template #default="{ row }"
              >第 {{ row.rows.join("、") }} 行</template
            >
          </el-table-column>
        </el-table>
      </SectionCard>
    </template>
  </div>
</template>

<style scoped>
.submission-page {
  display: grid;
  color: var(--ink-body);
  font-size: var(--text-reading);
  overflow-wrap: anywhere;
}
</style>
