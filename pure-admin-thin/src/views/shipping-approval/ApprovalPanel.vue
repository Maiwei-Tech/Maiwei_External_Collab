<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import SectionCard from "@/components/portal/SectionCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import {
  getApprovalBatch,
  checkApprovalStockLinks,
  previewApprovalBatch,
  executeApprovalPlan,
  recoverApprovalPlan,
  downloadApprovalPlan,
  recentApprovalBatches,
  type ApprovalBatch,
  type ApprovalPlan,
  type ShippingApprovalSource,
  type ApprovalOptions
} from "@/api/shipping-approval";

const props = defineProps<{
  batchId: string;
  recordsOnly?: boolean;
  recordSource?: ShippingApprovalSource;
  createdOnly?: boolean;
  recoveryOnly?: boolean;
  currentBatchOnly?: boolean;
}>();
const emit = defineEmits<{ busy: [value: boolean] }>();
const batch = ref<ApprovalBatch>();
const recent = ref<Awaited<ReturnType<typeof recentApprovalBatches>>>([]);
const busy = ref(false);
const error = ref("");
const confirmed = ref(false);
const reviewed = ref(false);
const selectedBatch = ref("");
const recordViewVersion = ref(0);
const allRecords = computed(() => props.recordsOnly && !props.currentBatchOnly && recent.value.every(item => item.plans != null));
const planRecord = (plan: ApprovalPlan) => recent.value.find(item => item.plans?.some(value => value.id === plan.id))
  || recent.value.find(item => item.id === selectedBatch.value);
const recordTime = (plan: ApprovalPlan) => planRecord(plan)?.created_at.replace("T", " ") || "时间未记录";
const noteTouched = ref(false);
const missingNotes = ref<Record<string, string>>({});
const checkedLinks = ref<Awaited<ReturnType<typeof checkApprovalStockLinks>>["items"]>([]);
const noteRequired = "请填写 ERP 备注";
type Feedback = {
  type: "success" | "warning" | "info" | "error";
  text: string;
};
const feedback = ref<Feedback>();
const operation = ref("");
const mustRefresh = ref(false);
let alive = true;
let lastMessage: ReturnType<typeof ElMessage> | undefined;
const form = reactive<ApprovalOptions>({
  ship_date: "",
  battery: "",
  lane: "SEA",
  transport_preference: "cost",
  note: "",
  requirements: "",
  product_attribute: "",
  stock_links: []
});
const attempted = computed(() =>
  batch.value?.plans.some(
    p =>
      !["draft", "prepared"].includes(p.status) || Object.keys(p.result).length
  )
);
const remaining = computed(
  () => batch.value?.plans.filter(p => p.status !== "succeeded") ?? []
);
const complete = computed(
  () => Boolean(batch.value?.plans.length) && !remaining.value.length
);
const displayedPlans = computed(() => {
  const plans = allRecords.value ? recent.value.flatMap(item => item.plans ?? []) : batch.value?.plans ?? [];
  if (props.createdOnly)
    return plans.filter(
      plan => plan.status === "succeeded" && plan.result.instance_code?.trim()
    );
  if (props.recordsOnly)
    return plans.filter(
      plan =>
        ["submitting", "unknown", "succeeded"].includes(plan.status) ||
        (plan.status === "prepared" && plan.result.note != null)
    );
  return plans;
});
const noteError = computed(() =>
  batch.value?.enabled && noteTouched.value && !form.note.trim()
    ? noteRequired
    : ""
);
// Older previews may have different saved notes per ticket, or need a note
// supplied on the ticket itself. Show the batch field again for a new preview.
const showBatchNote = computed(
  () =>
    !attempted.value &&
    (!batch.value?.enabled ||
      !reviewed.value ||
      !!form.note ||
      noteTouched.value)
);
const canConfirm = computed(
  () =>
    !props.recordsOnly &&
    batch.value?.enabled &&
    reviewed.value &&
    !mustRefresh.value &&
    remaining.value.length > 0 &&
    remaining.value.every(
      p =>
        p.status === "prepared" &&
        (p.preview.note?.trim() || missingNotes.value[p.id]?.trim())
    )
);
const canSubmit = computed(() => canConfirm.value && confirmed.value);
const pendingHelp =
  "请查询原提交结果，暂勿在飞书手动新建同一票，以免重复审批。";
function batchFeedback(plans: ApprovalPlan[]): Feedback | undefined {
  const done = plans.filter(p => p.status === "succeeded");
  const count = `已确认创建 ${done.length}/${plans.length} 张审批`;
  const pending = plans.find(p => ["unknown", "submitting"].includes(p.status));
  if (pending)
    return {
      type: "warning",
      text: `${plans.length > 1 ? count + "。" : ""}${pending.preview.store} 尚未确认是否创建。${pendingHelp}`
    };
  const failed = plans.find(p => p.status === "prepared" && p.result.note);
  if (failed)
    return {
      type: "error",
      text: `${plans.length > 1 ? count + "。" : ""}${failed.preview.store} 提交失败。${failed.result.note}`
    };
  if (done.length === 0) return;
  if (done.length < plans.length)
    return { type: "info", text: `${count}。其余计划需重新勾选确认后提交。` };
  const number = done.length === 1 ? done[0].result.serial_number : "";
  return {
    type: "success",
    text: number
      ? `飞书审批已创建，审批编号 ${number}。`
      : `${count}，可在飞书「已发起」查看。`
  };
}
const visibleFeedback = computed(
  () => feedback.value ?? batchFeedback(batch.value?.plans ?? [])
);
function report(result: Feedback) {
  if (!alive) return;
  feedback.value = result;
  lastMessage?.close();
  lastMessage = ElMessage({
    type: result.type,
    message: result.text,
    grouping: true,
    showClose: true,
    duration: 5000
  });
}
const statusText = {
  draft: "本地预览",
  prepared: "待确认提交",
  submitting: "正在提交，等待飞书回执",
  unknown: "尚未确认是否创建",
  succeeded: "飞书审批已创建"
};
const planStatus = (plan: ApprovalPlan) => plan.status === "prepared" && plan.result.note
  ? "提交失败，未创建审批" : statusText[plan.status];
const planTone = (plan: ApprovalPlan) => plan.status === "succeeded" ? "success"
  : plan.status === "prepared" && plan.result.note ? "danger" : "warning";
const laneText = { AIR: "空派", SEA: "海派", TRUCK: "卡航" };
const sourceText = {
  merchandising: "店铺经营复盘",
  restock: "产品经营",
  stock_check: "批量库存查询"
};
const failure = (e: any) =>
  e?.response?.data?.detail || e?.message || "操作失败，请刷新读取原记录";
watch(busy, value => emit("busy", value), { flush: "sync" });
async function loadRecent(id: string) {
  if (props.currentBatchOnly) {
    if (id) await load(id);
    return;
  }
  const result = await recentApprovalBatches(
    props.createdOnly
      ? { source: props.recordSource, created_only: true, with_plans: true }
      : props.recoveryOnly
        ? { source: props.recordSource, recovery_only: true }
        : props.recordsOnly
          ? { source: props.recordSource, submitted_only: true, with_plans: true }
          : undefined
  );
  if (!alive) return;
  recent.value = result;
  batch.value = undefined;
  selectedBatch.value = "";
  if (props.recordsOnly && result.length && result.every(item => item.plans != null)) {
    const first = result[0];
    batch.value = { id: first.id, source: first.source, enabled: false, applicant: "",
      plan_date: "", product_attribute: "", plans: result.flatMap(item => item.plans ?? []) };
    recordViewVersion.value++;
    return;
  }
  if (id || result.length) await load(id || result[0].id);
}
watch(
  form,
  () => {
    reviewed.value = false;
    confirmed.value = false;
  },
  { flush: "sync" }
);

async function run(action: () => Promise<void>, name = "") {
  if (busy.value) return;
  lastMessage?.close();
  busy.value = true;
  operation.value = name;
  error.value = "";
  try {
    await action();
  } catch (e) {
    error.value = failure(e);
  } finally {
    busy.value = false;
    operation.value = "";
  }
}
async function load(id: string) {
  const loaded = await getApprovalBatch(id, Boolean(props.recordsOnly));
  if (!alive) return;
  feedback.value = undefined;
  mustRefresh.value = false;
  noteTouched.value = false;
  missingNotes.value = {};
  checkedLinks.value = [];
  batch.value = loaded;
  recordViewVersion.value++;
  selectedBatch.value = id;
  const p = loaded.plans[0]?.preview;
  Object.assign(
    form,
    p
      ? {
          ...Object.fromEntries(Object.keys(form).map(k => [k, p[k]])),
          note: loaded.plans.every(
            plan =>
              (plan.preview.user_note ?? plan.preview.note) ===
              (p.user_note ?? p.note)
          )
            ? (p.user_note ?? p.note ?? "")
            : "",
          stock_links: p.stock_links ?? []
        }
      : {
          ship_date: loaded.plan_date,
          product_attribute: loaded.product_attribute || "",
          battery: "",
          lane: "SEA",
          transport_preference: "cost",
          note: "",
          requirements: "",
          stock_links: []
        }
  );
  reviewed.value = loaded.plans.length > 0;
  confirmed.value = false;
}
watch(
  () => props.batchId,
  id =>
    run(async () => {
      await loadRecent(id);
    }),
  { immediate: true }
);
async function preview() {
  await run(async () => {
    reviewed.value = false;
    confirmed.value = false;
    noteTouched.value = true;
    if (noteError.value) return;
    if (!form.ship_date || !form.battery)
      throw new Error("请选择发货日期和是否带电");
    batch.value = await previewApprovalBatch(batch.value!.id, {
      ...form,
      note: form.note.trim()
    });
    missingNotes.value = {};
    feedback.value = undefined;
    reviewed.value = true;
  }, "preview");
}
async function matchStockLinks() {
  await run(async () => {
    const result = await checkApprovalStockLinks(batch.value!.id);
    if (!alive) return;
    const previous = new Map((form.stock_links ?? []).map(row => [row.sku, row]));
    checkedLinks.value = result.items.map(row => {
      const old = previous.get(row.sku);
      return row.manual_fnsku_allowed && old?.msku === row.msku && old.asin === row.asin
        ? { ...row, fnsku: old.fnsku } : row;
    });
    form.stock_links = checkedLinks.value.map(({ sku, msku, asin, fnsku }) => ({ sku, msku, asin, fnsku }));
    reviewed.value = false;
    confirmed.value = false;
  }, "links");
}
function updatePlanFnsku(index: number, value: string) {
  if (form.stock_links?.[index]) form.stock_links[index].fnsku = value;
}
async function submit() {
  if (!canSubmit.value) return;
  await run(async () => {
    const current = batch.value!;
    confirmed.value = false;
    // A failure or ambiguous receipt stops the batch; successful plans are never posted again.
    for (const plan of current.plans) {
      if (!alive || plan.status === "succeeded") continue;
      feedback.value = {
        type: "info",
        text: `正在向飞书提交第 ${plan.position + 1}/${current.plans.length} 张发货计划（${plan.preview.store}），请稍候…`
      };
      try {
        const result = await executeApprovalPlan(
          plan,
          plan.preview.note?.trim()
            ? undefined
            : missingNotes.value[plan.id].trim()
        );
        Object.assign(plan, result);
        if (result.status !== "succeeded") break;
      } catch (e: any) {
        // A disconnected HTTP response is not proof that the server did not submit.
        let saved: ApprovalPlan | undefined;
        try {
          await load(current.id);
          saved = batch.value?.plans.find(p => p.id === plan.id);
        } catch {
          /* Keep this batch locked until the user can read its saved state. */
        }
        if (
          saved &&
          (saved.status !== "prepared" ||
            (saved.version !== plan.version && saved.result.note))
        ) {
          const outcome = batchFeedback(batch.value!.plans);
          if (outcome) {
            report(outcome);
            return;
          }
        }
        if (saved && [400, 403, 404, 409, 422].includes(e?.response?.status)) {
          report({ type: "error", text: `本次提交被拦截。${failure(e)}` });
        } else {
          mustRefresh.value = true;
          report({
            type: "warning",
            text: "未取得本次提交的回执。请刷新提交记录核对，暂勿再次提交或在飞书手动新建。"
          });
        }
        return;
      }
    }
    const outcome = batchFeedback(current.plans);
    if (outcome) report(outcome);
  }, "submit");
}
async function recover(plan: ApprovalPlan) {
  await run(async () => {
    confirmed.value = false;
    feedback.value = {
      type: "info",
      text: `正在向飞书查询 ${plan.preview.store} 的原提交回执…`
    };
    try {
      Object.assign(plan, await recoverApprovalPlan(plan.id));
      const outcome =
        plan.status === "succeeded"
          ? batchFeedback([plan])
          : batchFeedback(batch.value!.plans);
      if (outcome) report(outcome);
    } catch (e) {
      const status =
        plan.status === "succeeded"
          ? "审批已创建，本次未取得审批编号。"
          : "本次查询未能确认审批已创建。";
      report({ type: "warning", text: status + failure(e) });
    }
  }, plan.id);
}
async function refresh() {
  if (props.recordsOnly || props.recoveryOnly) {
    await run(() => loadRecent(""));
    return;
  }
  await run(async () => {
    try {
      await load(batch.value!.id);
      const outcome = batchFeedback(batch.value!.plans);
      report({
        type: outcome?.type ?? "info",
        text: "已刷新门户提交记录。" + (outcome?.text ?? "本批尚无提交结果。")
      });
    } catch (e) {
      report({ type: "error", text: `提交记录刷新失败。${failure(e)}` });
    }
  }, "refresh");
}
onBeforeUnmount(() => {
  alive = false;
  lastMessage?.close();
});
</script>

<template>
  <div class="approval-panel" :aria-busy="busy">
    <template v-if="recordsOnly || recoveryOnly">
      <p>
        {{
          createdOnly
            ? "仅显示已在飞书创建的发货审批；管理员可查看所有人，普通员工仅看本人。审批进度请在飞书查看。"
            : recoveryOnly
              ? "这里可以查询原提交结果，或继续处理同批尚未提交的计划。"
              : "最近30个提交批次；管理员可查看所有人，普通员工仅看本人。不含纯预览与下载草稿。已创建审批不代表审批通过，审批进度请在飞书查看。"
        }}
      </p>
      <el-button class="studio-ghost" :disabled="busy" @click="refresh"
        >刷新提交记录</el-button
      >
    </template>
    <el-alert
      v-if="error"
      class="approval-error"
      tabindex="0"
      :title="error"
      type="error"
      :closable="false"
      show-icon
    />
    <el-alert
      v-if="batch && !batch.enabled && !recordsOnly && !complete"
      title="正式审批未开启或当前账号未获提交授权。可生成预览和下载附件，不会上传或发起审批。"
      type="info"
      :closable="false"
      show-icon
    />
    <el-select
      v-if="recent.length && !allRecords"
      v-model="selectedBatch"
      aria-label="读取最近审批批次"
      :disabled="busy"
      @change="id => run(() => load(id))"
    >
      <el-option
        v-for="item in recent"
        :key="item.id"
        :value="item.id"
        :label="`${sourceText[item.source]} · ${item.created_at.replace('T', ' ')} · ${item.id.slice(0, 8)}`"
      />
    </el-select>
    <template v-if="batch && (!createdOnly || displayedPlans.length)">
      <p v-if="!allRecords">
        来源：{{ sourceText[batch.source] }} · 发起人：{{ batch.applicant }} ·
        批次：{{ batch.id.slice(0, 8) }}
      </p>
      <el-form
        v-if="!recordsOnly && !recoveryOnly && !complete"
        label-position="top"
        :disabled="busy || !!attempted"
        class="approval-form"
      >
        <el-form-item label="发货日期" required
          ><el-date-picker
            v-model="form.ship_date"
            type="date"
            value-format="YYYY-MM-DD"
        /></el-form-item>
        <el-form-item label="是否带电" required
          ><el-select v-model="form.battery" placeholder="请核对后选择"
            ><el-option label="不带电" value="否" /><el-option
              label="带电"
              value="是" /></el-select
        ></el-form-item>
        <el-form-item
          v-if="batch.source === 'stock_check'"
          label="运输方式"
          required
          ><el-select v-model="form.lane"
            ><el-option
              v-for="(label, value) in laneText"
              :key="value"
              :label="label"
              :value="value" /></el-select
        ></el-form-item>
        <el-form-item label="运输要求"
          ><el-select v-model="form.transport_preference"
            ><el-option label="性价比优先" value="cost" /><el-option
              label="速度优先"
              value="speed" /><el-option
              label="稳定专线"
              value="stable" /><el-option
              label="急补专线"
              value="urgent" /></el-select
        ></el-form-item>
        <el-form-item label="产品属性">
          <el-input
            v-model="form.product_attribute"
            maxlength="80"
            placeholder="保留原属性；未填时按是否带电填写"
          />
        </el-form-item>
        <el-form-item
          v-if="showBatchNote"
          label="ERP 备注（审批必填）"
          required
          :error="noteError"
        >
          <el-input
            v-model="form.note"
            aria-label="ERP 备注"
            maxlength="500"
            :aria-required="batch.enabled"
            :aria-invalid="Boolean(noteError)"
            :placeholder="batch.enabled ? '请输入 ERP 备注' : '仅生成预览时可留空'"
            @blur="noteTouched = true"
          />
        </el-form-item>
        <el-form-item label="发货要求"
          ><el-input v-model="form.requirements" maxlength="500"
        /></el-form-item>
      </el-form>
      <template v-if="!recordsOnly && batch.source === 'stock_check' && !attempted">
        <div class="approval-actions">
          <el-button class="studio-ghost" :disabled="busy" :loading="operation === 'links'" @click="matchStockLinks">
            匹配领星链接／补填FNSKU
          </el-button>
          <span v-if="operation === 'links'">正在读取领星最新配对链接…</span>
        </div>
        <template v-if="checkedLinks.length">
          <p>先匹配目标店铺唯一链接；FNSKU缺失时可补填，仅用于本次计划，不回写领星。</p>
          <el-table :data="checkedLinks" class="studio-table" max-height="320">
            <el-table-column prop="sku" label="SKU" min-width="150" show-overflow-tooltip />
            <el-table-column prop="msku" label="领星MSKU" min-width="160" show-overflow-tooltip />
            <el-table-column label="FNSKU" min-width="210">
              <template #default="{ row, $index }">
                <el-input v-if="row.manual_fnsku_allowed" v-model="row.fnsku" :disabled="busy" maxlength="80"
                  :aria-label="`${row.sku} 本次计划FNSKU`" placeholder="补填本次计划FNSKU"
                  @update:model-value="value => updatePlanFnsku($index, value)" />
                <span v-else>{{ row.fnsku || '—' }}</span>
              </template>
            </el-table-column>
            <el-table-column prop="status" label="匹配结果" min-width="240" />
          </el-table>
        </template>
      </template>
      <el-button
        v-if="!recordsOnly && !recoveryOnly && !attempted"
        class="studio-ghost"
        :loading="operation === 'preview'"
        :disabled="busy"
        @click="preview"
        >{{
          batch.plans.length ? "重新核对并生成预览" : "核对库存并生成预览"
        }}</el-button
      >
      <p v-if="!recordsOnly && batch.plans.length && !reviewed">
        内容已修改，请重新生成预览。
      </p>
      <component
        v-for="plan in displayedPlans"
        :is="recordsOnly ? 'details' : 'div'"
        :key="recordsOnly ? `${recordViewVersion}-${plan.id}` : plan.id"
        :class="{ 'approval-record': recordsOnly }"
        :inert="recordsOnly && busy ? true : undefined"
      >
        <summary v-if="recordsOnly">
          <span class="approval-record-summary">
            <span>{{ recordTime(plan) }}<span class="record-secondary">{{ plan.preview.applicant || batch.applicant }}</span></span>
            <span>{{ plan.preview.store }} · {{ laneText[plan.preview.lane] }}<span class="record-secondary">{{ new Set(plan.preview.lines.map(line => line.sku)).size }} 个SKU · {{ plan.preview.lines.reduce((sum, line) => sum + line.quantity, 0) }} 件</span></span>
            <span><StatusBadge :tone="planTone(plan)">{{ planStatus(plan) }}</StatusBadge></span>
            <span>{{ plan.result.serial_number || '—' }}<span class="record-secondary">展开明细</span></span>
          </span>
        </summary>
      <SectionCard
        variant="plain"
        :title="`${plan.position + 1}. ${plan.preview.store} · ${laneText[plan.preview.lane]} · ${planStatus(plan)}`"
      >
        <p>
          {{ plan.preview.country }} · {{ plan.preview.ship_date }} ·
          {{ plan.preview.warehouse }} ·
          {{ plan.preview.lines.reduce((sum, line) => sum + line.quantity, 0) }}
          件
        </p>
        <p>
          审批：{{ plan.preview.approval_name }} · 发起人：{{
            plan.preview.applicant
          }}
          · 部门：{{ plan.preview.department_name }}
        </p>
        <p>附件：{{ plan.preview.file_name }}</p>
        <el-form-item
          v-if="
            !recordsOnly &&
            batch.enabled &&
            reviewed &&
            plan.status === 'prepared' &&
            !plan.preview.note?.trim()
          "
          label="本票 ERP 备注（必填）"
          required
          :error="missingNotes[plan.id]?.trim() ? '' : noteRequired"
        >
          <el-input
            v-model="missingNotes[plan.id]"
            :aria-label="`第 ${plan.position + 1} 张计划的 ERP 备注`"
            aria-required="true"
            :disabled="busy"
            maxlength="500"
            placeholder="补填后可确认提交本票"
            @update:model-value="confirmed = false"
          />
        </el-form-item>
        <p v-else>本票 ERP 备注：{{ plan.preview.note || "未填写" }}</p>
        <p v-if="plan.preview.transfer_note" class="approval-transfer-note">备注说明：{{ plan.preview.transfer_note }}</p>
        <el-table
          :data="plan.preview.lines"
          class="studio-table"
          max-height="280"
        >
          <el-table-column
            prop="sku"
            label="SKU"
            min-width="130"
          /><el-table-column prop="name" label="品名" min-width="160" />
          <el-table-column
            prop="msku"
            label="MSKU"
            min-width="150"
          /><el-table-column label="FNSKU" min-width="130">
            <template #default="{ row }">
              {{ row.fnsku }}<span v-if="row.fnsku_source === 'manual'" class="record-secondary">本次计划人工补填</span>
            </template>
          </el-table-column>
          <el-table-column
            prop="quantity"
            label="数量"
            width="80"
            align="right"
          />
        </el-table>
        <p v-if="plan.status === 'succeeded'">
          飞书审批编号：<strong>{{
            plan.result.serial_number || "待查询"
          }}</strong>
        </p>
        <p v-if="plan.result.instance_code">
          审批回执：{{ plan.result.instance_code }}
        </p>
        <p
          v-if="
            plan.status !== 'succeeded' &&
            plan.result.note &&
            (recordsOnly || batch.plans.length > 1 || plan.status === 'unknown')
          "
        >
          {{ plan.result.note }}
        </p>
        <el-button
          class="studio-ghost"
          :disabled="busy"
          @click="run(() => downloadApprovalPlan(plan, Boolean(recordsOnly)))"
          >下载本张审批附件</el-button
        >
        <el-button
          v-if="
            !recordsOnly &&
            (['submitting', 'unknown'].includes(plan.status) ||
              (plan.status === 'succeeded' && !plan.result.serial_number))
          "
          class="studio-ghost"
          :loading="operation === plan.id"
          :disabled="busy || !batch.enabled"
          @click="recover(plan)"
          >{{
            operation === plan.id
              ? "正在查询飞书回执…"
              : plan.status === "succeeded"
                ? "查询审批编号"
                : "查询原提交结果"
          }}</el-button
        >
      </SectionCard>
      </component>
      <el-alert
        v-if="visibleFeedback && !recordsOnly"
        class="action-feedback"
        :type="visibleFeedback.type"
        :title="visibleFeedback.text"
        :closable="false"
        show-icon
        aria-live="polite"
      />
      <div v-if="batch.plans.length && !recordsOnly" class="approval-actions">
        <el-checkbox
          v-if="remaining.length"
          v-model="confirmed"
          :disabled="busy || !canConfirm"
          >已核对发起人、部门、日期、运输方式与每张附件，确认发起
          {{ remaining.length }} 张审批</el-checkbox
        >
        <el-button
          v-if="remaining.length"
          class="studio-primary"
          :disabled="busy || !canSubmit"
          :loading="operation === 'submit'"
          @click="submit"
          >{{
            operation === "submit"
              ? "正在上传并发起审批…"
              : "确认上传并发起审批"
          }}</el-button
        >
        <el-button
          v-if="!recoveryOnly"
          class="studio-ghost"
          :disabled="busy"
          :loading="operation === 'refresh'"
          @click="refresh"
          >刷新提交记录</el-button
        >
      </div>
    </template>
    <el-empty
      v-else-if="!busy && !error"
      :description="
        createdOnly
          ? '暂无已创建的发货审批'
          : recoveryOnly
            ? '暂无未完成的审批提交'
            : recordsOnly
              ? '暂无提交发货审批记录'
              : '暂无审批批次，请先在发货计划入口选择商品'
      "
    />
  </div>
</template>

<style scoped lang="scss">
.approval-panel {
  display: grid;
  gap: 16px;
  color: var(--ink-strong);
  font-size: var(--text-base);
}
.approval-panel p {
  margin: 8px 0;
  overflow-wrap: anywhere;
}
.approval-record {
  border-bottom: 1px solid var(--line);
  font-size: var(--text-reading);
}
.approval-record > summary {
  padding: 12px 0;
  cursor: pointer;
}
.approval-record[open] {
  background: var(--surface-sunken);
}
.approval-record-summary {
  display: inline-grid;
  grid-template-columns: minmax(0, 1.5fr) minmax(0, 1.3fr) minmax(0, 1.3fr) minmax(0, 1fr);
  align-items: center;
  gap: 12px;
  width: calc(100% - 24px);
  vertical-align: middle;
  overflow-wrap: anywhere;
}
.record-secondary {
  display: block;
  color: var(--ink-muted);
}
@media (max-width: 640px) {
  .approval-record-summary { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
.approval-error {
  align-items: flex-start;
  max-height: 280px;
  overflow-y: auto;
}
.approval-error :deep(.el-alert__title) {
  font-size: var(--text-reading);
  white-space: pre-line;
  overflow-wrap: anywhere;
}
.action-feedback :deep(.el-alert__title) {
  font-size: var(--text-reading);
  overflow-wrap: anywhere;
}
.approval-form {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 0 16px;
}
.approval-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
}
.approval-actions :deep(.el-checkbox) {
  height: auto;
  white-space: normal;
}
.approval-actions :deep(.el-checkbox__label) {
  white-space: normal;
}
</style>
