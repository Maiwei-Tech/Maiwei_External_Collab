<script setup lang="ts">
import "./clearance-ui.scss";
import { moneyText } from "./money";
import { computed, reactive, ref, watch, onBeforeUnmount } from "vue";
import dayjs from "dayjs";
import { ElMessage, ElMessageBox } from "element-plus";
import SectionCard from "@/components/portal/SectionCard.vue";
import {
  clearanceError,
  previewClearanceApproval,
  submitClearanceApproval,
  refreshClearanceApproval,
  type ClearanceResult,
  type ApprovalKind,
  type ApprovalPreview
} from "@/api/procurement-clearance";
const props = defineProps<{ record: ClearanceResult; readonly?: boolean }>();
const emit = defineEmits<{ changed: [] }>();
const kind = ref<ApprovalKind>("disposal");
const busy = ref(false);
const error = ref("");
const dialog = ref(false);
const preview = ref<ApprovalPreview>();
const forms = reactive({
  disposal: {
    title: `${dayjs().format("YYYY年M月")}滞销库存弃置`,
    reason: "月度滞销库存弃置",
    group: "",
    date: dayjs().format("YYYY-MM-DD")
  },
  extension: {
    title: "",
    reason: "超过120天库存申请延长在仓时间",
    group: "全仓",
    date: dayjs().format("YYYY-MM-DD")
  }
});
const activeForm = computed(() => forms[kind.value]);
const state = computed(() => props.record.summary.approvals?.[kind.value]);
const rowCount = computed(() =>
  (props.record.summary.disposal?.files || [])
    .filter(f =>
      kind.value === "extension" ? f.key === "other" : f.key !== "other"
    )
    .reduce((n, f) => n + f.rows, 0)
);
const blocked = computed(
  () =>
    !!state.value?.instanceCode ||
    ["uploading", "sending", "unknown"].includes(state.value?.status || "")
);
const labels: Record<string, string> = {
  uploading: "附件上传中",
  sending: "审批提交中",
  submitted: "已提交飞书",
  failed: "提交失败，可核对后重试",
  unknown: "结果待核实，请勿重复发起",
  PENDING: "审批中",
  APPROVED: "已通过",
  REJECTED: "已驳回",
  CANCELED: "已撤回",
  DELETED: "已删除",
  REVERTED: "已撤销"
};
async function openPreview() {
  busy.value = true;
  error.value = "";
  try {
    preview.value = await previewClearanceApproval(
      props.record.id,
      kind.value,
      activeForm.value
    );
    dialog.value = true;
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
async function submit() {
  if (!preview.value || busy.value) return;
  try {
    await ElMessageBox.confirm(
      `确认以${preview.value.applicantName}身份发起“${preview.value.name}”？将上传附件并通知飞书流程中的审批人。`,
      "提交真实飞书审批",
      {
        confirmButtonText: "确认发起审批",
        cancelButtonText: "返回核对",
        type: "warning"
      }
    );
  } catch {
    return;
  }
  busy.value = true;
  error.value = "";
  try {
    const result = await submitClearanceApproval(
      props.record.id,
      preview.value.kind,
      { ...preview.value.inputs, fingerprint: preview.value.fingerprint }
    );
    if (result.instanceCode) ElMessage.success("已提交飞书审批");
    else
      ElMessage.warning(
        result.error || labels[result.status] || "请核对提交结果"
      );
    dialog.value = false;
    emit("changed");
  } catch (e) {
    error.value = clearanceError(e);
    dialog.value = false;
    emit("changed");
  } finally {
    busy.value = false;
  }
}
async function refresh() {
  busy.value = true;
  error.value = "";
  try {
    await refreshClearanceApproval(props.record.id, kind.value);
    emit("changed");
    ElMessage.success("已读取飞书最新状态");
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
const syncing = ref(false);
let alive = true;
async function syncAll() {
  if (syncing.value || busy.value || document.hidden) return;
  const kinds = (["disposal", "extension"] as ApprovalKind[]).filter(
    k => props.record.summary.approvals?.[k]?.instanceCode
  );
  if (!kinds.length) return;
  syncing.value = true;
  try {
    for (const k of kinds) await refreshClearanceApproval(props.record.id, k);
    if (alive) {
      error.value = "";
      emit("changed");
    }
  } catch (e) {
    if (alive)
      error.value = "审批同步失败，以下为上次结果：" + clearanceError(e);
  } finally {
    syncing.value = false;
  }
}
watch(
  () =>
    Object.values(props.record.summary.approvals || {})
      .map(s => s?.instanceCode || "")
      .join(","),
  () => void syncAll(),
  { immediate: true }
);
const syncTimer = setInterval(() => void syncAll(), 30000);
document.addEventListener("visibilitychange", syncAll);
onBeforeUnmount(() => {
  alive = false;
  clearInterval(syncTimer);
  document.removeEventListener("visibilitychange", syncAll);
});
function taskTime(value: string) {
  const n = Number(value);
  return n > 0 ? dayjs(n).format("YYYY-MM-DD HH:mm:ss") : "—";
}
</script>

<template>
  <SectionCard
    title="发起飞书审批"
    subtitle="运营方案可留空，空白明细走延长在仓，不要求截止日期；仅发走方案按所选月份月末计算期限。审批由移除订单应用调用，发起人为当前采购本人；两份申请独立记录，点击确认后才会真实发起。"
  >
    <el-radio-group v-model="kind" :disabled="busy" aria-label="审批类型">
      <el-radio-button value="disposal">滞销弃置申请</el-radio-button>
      <el-radio-button value="extension">延长在仓时间申请</el-radio-button>
    </el-radio-group>
    <p>
      本次 {{ rowCount }} 条库存明细 ·
      {{
        kind === "disposal"
          ? "四个弃置文件"
          : "一个延长在仓文件（五个平台分页）"
      }}
    </p>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-alert
      v-if="state"
      :title="`${labels[state.remoteStatus || state.status] || state.remoteStatus || state.status} · 发起人：${state.applicantName}`"
      type="info"
      :closable="false"
    />
    <p v-if="state?.error">{{ state.error }}</p>
    <p v-if="state?.instanceCode">
      审批编号：{{ state.serialNumber || state.instanceCode }}
    </p>
    <p v-if="state?.instanceCode">
      页面打开时自动读取，之后每30秒更新审批详情；切回页面时立即更新。最近同步：{{
        state.lastSyncedAt
          ? dayjs(state.lastSyncedAt).format("YYYY-MM-DD HH:mm:ss")
          : "尚未读取"
      }}
      <span v-if="syncing"> · 更新中</span>
    </p>
    <el-table
      v-if="state?.tasks?.length"
      :data="state.tasks"
      class="clearance-data-table studio-table"
    >
      <el-table-column prop="node_name" label="审批节点" min-width="110" />
      <el-table-column prop="userName" label="审批人" min-width="130" />
      <el-table-column label="状态" width="110"
        ><template #default="{ row }">{{
          labels[row.status] || row.status
        }}</template></el-table-column
      >
      <el-table-column label="完成时间" min-width="175"
        ><template #default="{ row }">{{
          taskTime(row.end_time)
        }}</template></el-table-column
      >
    </el-table>
    <el-form
      v-if="!readonly && !blocked && rowCount"
      label-position="top"
      class="approval-form"
    >
      <el-form-item v-if="kind === 'disposal'" label="滞销弃置项目" required
        ><el-input v-model="activeForm.title" :disabled="busy" maxlength="1000"
      /></el-form-item>
      <el-form-item v-else label="小组" required
        ><el-input v-model="activeForm.group" :disabled="busy" maxlength="1000"
      /></el-form-item>
      <el-form-item label="日期" required
        ><el-date-picker
          v-model="activeForm.date"
          type="date"
          value-format="YYYY-MM-DD"
          :disabled="busy"
      /></el-form-item>
      <el-form-item
        :label="kind === 'disposal' ? '弃置原因（按平台生成明细）' : '周转原因'"
        required
        ><el-input
          v-model="activeForm.reason"
          :disabled="busy"
          maxlength="1000"
      /></el-form-item>
    </el-form>
    <p v-if="!rowCount" class="muted">当前没有该类型的库存，无需发起此申请。</p>
    <div class="approval-actions">
      <el-button
        v-if="state?.instanceCode"
        class="studio-ghost"
        :loading="busy"
        @click="refresh"
        >刷新审批状态</el-button
      >
      <a
        v-if="state?.link"
        :href="state.link"
        target="_blank"
        rel="noopener noreferrer"
        >查看飞书审批</a
      >
      <el-button
        v-if="!readonly && !blocked && rowCount"
        class="studio-primary"
        :loading="busy"
        @click="openPreview"
        >预览申请</el-button
      >
    </div>
  </SectionCard>
  <el-dialog
    v-model="dialog"
    title="核对飞书审批"
    width="min(900px, 94vw)"
    class="clearance-dialog"
    :close-on-click-modal="false"
    :show-close="!busy"
    :close-on-press-escape="!busy"
  >
    <template v-if="preview">
      <p>
        {{ preview.name }} · 发起人：{{ preview.applicantName }} ·
        {{ preview.rows }} 条库存
      </p>
      <p>日期：{{ preview.inputs.date }}</p>
      <p v-if="preview.kind === 'disposal'">项目：{{ preview.inputs.title }}</p>
      <p v-else>小组：{{ preview.inputs.group }}</p>
      <p>原因：{{ preview.inputs.reason }}</p>
      <el-table
        :data="preview.details"
        class="clearance-data-table studio-table"
        ><el-table-column prop="platform" label="平台" /><el-table-column
          prop="rows"
          label="明细数" /><el-table-column
          prop="quantity"
          label="总库存" /><el-table-column
          v-if="preview.kind === 'disposal'"
          prop="amount"
          label="弃置金额（人民币）"
          :formatter="row => moneyText(row.amount)"
      /></el-table>
      <p>附件：</p>
      <ul>
        <li v-for="file in preview.attachments" :key="file.name">
          {{ file.name }}
        </li>
      </ul>
    </template>
    <template #footer
      ><el-button class="studio-ghost" :disabled="busy" @click="dialog = false"
        >返回核对</el-button
      ><el-button class="studio-primary" :loading="busy" @click="submit"
        >提交飞书审批</el-button
      ></template
    >
  </el-dialog>
</template>

<style scoped>
.approval-form {
  margin-top: 20px;
}
.approval-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 16px;
  flex-wrap: wrap;
  margin-top: 16px;
}
.muted {
  color: var(--ink-muted);
}
</style>
