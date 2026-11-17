<script setup lang="ts">
import { computed, reactive, ref } from "vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import {
  saveTrackDecision,
  saveTrackLocalDecision,
  saveTrackBatchDecision,
  type TrackChannels,
  type TrackDecisionAction,
  type TrackDecisionBody,
  type TrackDecisionResult,
  type TrackTask
} from "@/api/restock-tracking";
import {
  canDecide,
  channels,
  todayInShanghai,
  validateDecision
} from "./decision";

const props = defineProps<{
  tasks: TrackTask[];
  batch: boolean;
  initialAction: TrackDecisionAction;
  localOnly?: boolean;
}>();
const emit = defineEmits<{
  close: [];
  settled: [results: TrackDecisionResult[]];
  reload: [];
}>();

const action = ref<TrackDecisionAction>(props.initialAction);
const reason = ref("");
const reviewDate = ref("");
const supplyChecked = ref(false);
const submitting = ref(false);
const results = ref<TrackDecisionResult[]>([]);
const formError = ref("");
const attempted = ref(false);
const groups = (
  [
    { key: "buy", label: "新采购" },
    { key: "local", label: "从本地仓发" }
  ] as const
).filter(group => !props.localOnly || group.key === "local");
const previous = props.batch ? null : props.tasks[0]?.decisionInfo;
const amounts = reactive({
  buy: {
    air: previous?.buy?.air,
    kahang: previous?.buy?.kahang,
    sea: previous?.buy?.sea
  },
  local: {
    air: previous?.local?.air,
    kahang: previous?.local?.kahang,
    sea: previous?.local?.sea
  }
});
const completed = computed(() => results.value.length > 0);
const failures = computed(() => results.value.filter(r => !r.ok).length);
const title = computed(() =>
  props.localOnly
    ? "复核本地发货量"
    : props.batch
      ? `批量记录决定 · ${props.tasks.length} 条`
      : "处理备货建议"
);

const draft = computed<TrackDecisionBody>(() => ({
  version: props.tasks[0].version,
  action: action.value,
  reason: reason.value.trim(),
  ...(action.value === "改量"
    ? {
        buy: { ...amounts.buy },
        local: { ...amounts.local },
        supplyChecked: supplyChecked.value
      }
    : action.value === "确认"
      ? { supplyChecked: supplyChecked.value }
      : { reviewDate: reviewDate.value })
}));
const errors = computed<ReturnType<typeof validateDecision>>(() =>
  attempted.value
    ? validateDecision(draft.value, todayInShanghai(), props.localOnly)
    : {}
);

function systemAmount(group: "buy" | "local", channel: keyof TrackChannels) {
  const value = props.tasks[0]?.latest?.[group]?.[channel];
  return value == null ? "未记录" : value.toLocaleString("zh-CN");
}

function disabledDate(date: Date) {
  const key = `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
  return key <= todayInShanghai();
}

function taskLabel(taskId: number) {
  const task = props.tasks.find(t => t.id === taskId);
  return task
    ? `${task.store} · ${task.sellerSku}（#${taskId}）`
    : `任务 #${taskId}`;
}

function resultMessage(result: TrackDecisionResult) {
  if (result.ok)
    return `${props.localOnly ? "本地发货量已复核" : "补货决定已保存"}${result.task ? ` · ${result.task.status}` : ""}`;
  if (result.status === 409)
    return `${result.detail || "任务版本或状态已变化"}；请重新加载后核对，再决定是否处理，不会自动重试。`;
  return result.detail || "尚未确认是否保存，请重新加载核对，避免重复处理";
}

function resultLabel(result: TrackDecisionResult) {
  if (result.ok) return "已保存";
  return result.status && result.status >= 400 && result.status < 500
    ? "未保存"
    : "结果待核实";
}

function close() {
  if (!submitting.value) emit("close");
}

async function submit() {
  if (submitting.value || completed.value) return;
  formError.value = "";
  if (
    !props.tasks.length ||
    props.tasks.length > 50 ||
    props.tasks.some(t => (props.localOnly ? !t.canReviewLocal : !canDecide(t)))
  ) {
    formError.value = "只能处理 1–50 条可处理记录，请重新加载后核对选择。";
    return;
  }
  attempted.value = true;
  const body = draft.value;
  if (Object.keys(errors.value).length) return;
  submitting.value = true;
  try {
    if (props.batch) {
      // 批量只开放暂缓 / 不补，即便只有一条也不走改量。
      if (action.value !== "暂缓" && action.value !== "不补") return;
      const response = await saveTrackBatchDecision({
        items: props.tasks.map(t => ({ taskId: t.id, version: t.version })),
        action: action.value,
        reason: body.reason,
        reviewDate: body.reviewDate!
      });
      results.value = props.tasks.map(
        task =>
          response.results.find(r => r.taskId === task.id) || {
            taskId: task.id,
            ok: false,
            detail: "未收到此条结果，请重新加载核对；不会自动重试。"
          }
      );
    } else {
      const response = props.localOnly
        ? await saveTrackLocalDecision(props.tasks[0].id, {
            version: body.version,
            local: body.local!,
            reason: body.reason,
            supplyChecked: body.supplyChecked!
          })
        : await saveTrackDecision(props.tasks[0].id, body);
      results.value = [
        { taskId: response.task.id, ok: true, task: response.task }
      ];
    }
    emit("settled", results.value);
  } catch (error: any) {
    const detail = error?.response?.data?.detail;
    const message =
      typeof detail === "string"
        ? detail
        : "请求未完成或结果未确认，请重新加载核对后再操作；不会自动重试。";
    results.value = props.tasks.map(task => ({
      taskId: task.id,
      ok: false,
      status: error?.response?.status,
      detail: message
    }));
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <el-dialog
    :model-value="true"
    :title="title"
    width="680px"
    :style="{ maxWidth: 'calc(100vw - 32px)' }"
    append-to-body
    :close-on-click-modal="false"
    :close-on-press-escape="!submitting"
    :show-close="!submitting"
    @update:model-value="close"
  >
    <div class="decision-dialog">
      <NoticeBar v-if="localOnly" tone="info">
        这里只复核本地发货量，原采购量和已生成的发货计划保持不变。填写各渠道的总确认量，包含已安排到计划的部分；系统只会继续安排剩余数量。总确认量不能小于已有计划安排量。
      </NoticeBar>
      <NoticeBar v-else tone="info">
        这里只保存你的补货决定，不会创建采购计划或提交发货审批。保存后，需采购的继续点“办理采购
        / 结果”，需发货的到“发货计划”选货办理。
      </NoticeBar>
      <template v-if="!completed">
        <p v-if="!batch" class="decision-context">
          {{ tasks[0].store }} · {{ tasks[0].productName || tasks[0].asin }} ·
          {{ tasks[0].sellerSku }}
        </p>
        <details v-else class="decision-targets">
          <summary>查看本次 {{ tasks.length }} 条记录</summary>
          <ul>
            <li v-for="task in tasks" :key="task.id">
              {{ taskLabel(task.id) }}
            </li>
          </ul>
        </details>
        <el-form
          label-position="top"
          :disabled="submitting"
          @submit.prevent="submit"
        >
          <el-form-item
            v-if="!localOnly"
            label="处理决定"
            :error="errors.action"
          >
            <el-radio-group v-model="action" aria-label="处理决定">
              <el-radio-button v-if="!batch" value="确认"
                >按建议确认</el-radio-button
              >
              <el-radio-button v-if="!batch" value="改量"
                >修改数量</el-radio-button
              >
              <el-radio-button value="暂缓">暂缓处理</el-radio-button>
              <el-radio-button value="不补">本次不补</el-radio-button>
            </el-radio-group>
          </el-form-item>
          <p
            v-if="action === '暂缓' || action === '不补'"
            class="decision-hint"
          >
            {{
              action === "暂缓"
                ? "暂缓：先不办理，按所选日期重新核对。"
                : "本次不补：记录这次不安排补货的原因，仍须按所选日期重新核对。"
            }}
            这两种操作都不会关闭任务，也不会取消已有采购或发货计划。
          </p>
          <el-form-item
            v-if="action === '改量'"
            label="人工核对数量（件）"
            required
            :error="errors.quantities"
          >
            <div class="decision-amounts">
              <p v-if="localOnly" class="decision-hint">
                本地发货分空派、卡航、海派3项。填写总确认量，已安排的部分不会再次生成计划。原采购数量：空派
                {{ previous?.buy?.air ?? 0 }} / 卡航
                {{ previous?.buy?.kahang ?? 0 }} / 海派
                {{ previous?.buy?.sea ?? 0 }} 件，本次不修改。
              </p>
              <p v-else class="decision-hint">
                采购和本地发货各有空派、卡航、海派3项，共6个数量。无需安排的填0，至少一项大于0。
              </p>
              <table>
                <thead>
                  <tr>
                    <th scope="col">渠道</th>
                    <th scope="col">系统建议</th>
                    <th scope="col">
                      {{ localOnly ? "本地发货总确认量" : "本次确认数量" }}
                    </th>
                  </tr>
                </thead>
                <tbody>
                  <template v-for="group in groups" :key="group.key">
                    <tr v-for="channel in channels" :key="channel.key">
                      <th scope="row">
                        {{ group.label }} · {{ channel.label }}
                      </th>
                      <td>{{ systemAmount(group.key, channel.key) }}</td>
                      <td>
                        <el-input-number
                          v-model="amounts[group.key][channel.key]"
                          :min="0"
                          :step="1"
                          :controls="false"
                          :aria-label="`${group.label}${channel.label}本次确认数量`"
                          placeholder="整数"
                        />
                      </td>
                    </tr>
                  </template>
                </tbody>
              </table>
            </div>
          </el-form-item>
          <div v-if="action === '确认'" class="decision-amounts">
            <p class="decision-hint">
              按当前任务显示的建议数量保存补货决定。建议数据日期：{{
                tasks[0].latest.snapshot_date || "未记录"
              }}。
            </p>
            <table>
              <thead>
                <tr>
                  <th>渠道</th>
                  <th>新采购（件）</th>
                  <th>本地仓发（件）</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="channel in channels" :key="channel.key">
                  <th>{{ channel.label }}</th>
                  <td>{{ systemAmount("buy", channel.key) }}</td>
                  <td>{{ systemAmount("local", channel.key) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <el-form-item
            :label="action === '确认' ? '备注（选填）' : '处理原因'"
            :required="action !== '确认'"
            :error="errors.reason"
          >
            <el-input
              v-model="reason"
              type="textarea"
              :rows="3"
              :maxlength="1000"
              show-word-limit
              aria-label="处理原因"
              :placeholder="
                localOnly
                  ? '说明本地发货量的复核依据，以及已安排的数量'
                  : action === '确认'
                    ? '可补充安排说明，也可以留空'
                    : '说明改量、暂缓或不补的依据'
              "
            />
          </el-form-item>
          <el-form-item
            v-if="action === '暂缓' || action === '不补'"
            label="重新核对日期（北京时间）"
            required
            :error="errors.reviewDate"
          >
            <el-date-picker
              v-model="reviewDate"
              type="date"
              format="YYYY-MM-DD"
              value-format="YYYY-MM-DD"
              :disabled-date="disabledDate"
              aria-label="复核日"
              placeholder="选择未来日期"
            />
          </el-form-item>
          <el-form-item v-else required :error="errors.supplyChecked">
            <el-checkbox v-model="supplyChecked" class="decision-check">
              {{
                localOnly
                  ? "已核对库存和已有计划，确认填写的是本地发货总确认量"
                  : action === "确认"
                    ? "已核对已有采购、发货和在途，按上述建议数量安排"
                    : "已人工核对库存、在途及已有计划，并对改量依据负责"
              }}
            </el-checkbox>
          </el-form-item>
        </el-form>
        <p v-if="formError" role="alert" class="decision-error">
          {{ formError }}
        </p>
      </template>
      <div v-else class="decision-results" role="status" aria-live="polite">
        <p>
          已确认保存 {{ results.length - failures }} 条，另有
          {{ failures }} 条需核对结果。<template v-if="batch && failures"
            >这些任务仍保留选择，请先重新加载，确认是否已保存。</template
          >
        </p>
        <el-table :data="results" class="studio-table" max-height="360">
          <el-table-column label="任务" min-width="200">
            <template #default="{ row }">{{ taskLabel(row.taskId) }}</template>
          </el-table-column>
          <el-table-column label="结果" width="120">
            <template #default="{ row }"
              ><StatusBadge :tone="row.ok ? 'success' : 'warning'">{{
                resultLabel(row)
              }}</StatusBadge></template
            >
          </el-table-column>
          <el-table-column label="说明" min-width="240">
            <template #default="{ row }">{{ resultMessage(row) }}</template>
          </el-table-column>
        </el-table>
      </div>
    </div>
    <template #footer>
      <el-button class="studio-ghost" :disabled="submitting" @click="close">{{
        completed ? "关闭" : "取消"
      }}</el-button>
      <el-button
        v-if="!completed"
        class="studio-primary"
        :loading="submitting"
        :disabled="submitting"
        @click="submit"
        >{{ localOnly ? "保存本地发货量" : "保存补货决定" }}</el-button
      >
      <el-button
        v-else-if="failures"
        class="studio-primary"
        @click="emit('reload')"
        >重新加载并核对</el-button
      >
    </template>
  </el-dialog>
</template>

<style scoped lang="scss">
.decision-dialog {
  font-size: var(--text-reading);
  color: var(--ink-body);

  :deep(.el-form-item__label),
  :deep(.el-form-item__error),
  :deep(.el-radio-button__inner),
  :deep(.el-input__inner),
  :deep(.el-textarea__inner),
  :deep(.el-table) {
    font-size: var(--text-reading);
  }
}

.decision-context {
  overflow-wrap: anywhere;
}

.decision-targets {
  margin: 12px 0;

  summary {
    cursor: pointer;
  }

  ul {
    max-height: 160px;
    padding-left: 20px;
    overflow: auto;
  }
}

.decision-amounts {
  width: 100%;
  overflow-x: auto;

  table {
    width: 100%;
    border-collapse: collapse;
  }

  th,
  td {
    padding: 6px 8px;
    text-align: right;
    border-bottom: 1px solid var(--line);
  }

  th:first-child {
    text-align: left;
  }

  td {
    font-variant-numeric: tabular-nums;
  }

  .el-input-number {
    width: 110px;
    max-width: 100%;
  }
}

.decision-hint {
  margin: 0 0 8px;
  color: var(--ink-muted);
}

.decision-error {
  color: var(--danger-ink);
}

.decision-check {
  height: auto;
  white-space: normal;

  :deep(.el-checkbox__label) {
    font-size: var(--text-reading);
    line-height: 1.6;
  }
}
</style>
