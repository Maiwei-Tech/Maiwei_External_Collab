<script setup lang="ts">
import { computed, ref, watch } from "vue";
import {
  getSchedulingContext,
  updateDevelopmentSchedule,
  type SchedulingContext,
  type DevelopmentSchedule
} from "@/api/digital-work";
import { emptySchedule, suggestSchedule } from "./scheduling";
import { errorText, statuses, today } from "./constants";
const props = defineProps<{ demandId: number; userIds: number[] }>();
const emit = defineEmits<{ refresh: [] }>();
const plans = ref<Record<number, DevelopmentSchedule>>({});
const contexts = ref<SchedulingContext[]>([]);
const loading = ref(false),
  error = ref("");
const daily = ref(6),
  available = ref(today()),
  excluded = ref<string[]>([]);
const edit = ref<{
  id: number;
  version: number;
  plan: DevelopmentSchedule;
} | null>(null);
const saving = ref(false);
const skipSchedule = ref(false);
let generation = 0;
function clean(
  raw: DevelopmentSchedule | null,
  uid: number
): DevelopmentSchedule {
  const base = emptySchedule(uid);
  if (raw) for (const key of Object.keys(base)) base[key] = raw[key];
  base.confirmed = !!base.confirmed;
  return base;
}
async function load() {
  const current = ++generation;
  loading.value = true;
  error.value = "";
  try {
    const result = await Promise.all(
      [...new Set(props.userIds)].map(uid =>
        getSchedulingContext(props.demandId, uid)
      )
    );
    if (current !== generation) return;
    contexts.value = result;
    for (const item of result)
      if (!plans.value[item.user_id])
        plans.value[item.user_id] = clean(item.current, item.user_id);
  } catch (e) {
    if (current === generation) error.value = errorText(e);
  } finally {
    if (current === generation) loading.value = false;
  }
}
watch(() => props.userIds.join(","), load, { immediate: true });
const suggestions = computed(() =>
  Object.fromEntries(
    contexts.value.map(c => [
      c.user_id,
      suggestSchedule(
        c,
        plans.value[c.user_id]?.remaining_hours,
        available.value,
        daily.value,
        excluded.value || []
      )
    ])
  )
);
function apply(uid: number) {
  const suggestion = suggestions.value[uid];
  if (!suggestion.start || !suggestion.end) return;
  Object.assign(plans.value[uid], {
    start_date: suggestion.start,
    end_date: suggestion.end,
    confirmed: false
  });
}
function count(c: SchedulingContext, status: string) {
  return c.items.filter(t => t.status === status).length;
}
async function saveExisting() {
  if (!edit.value) return;
  saving.value = true;
  try {
    await updateDevelopmentSchedule(edit.value.id, {
      ...edit.value.plan,
      version: edit.value.version
    });
    edit.value = null;
    emit("refresh");
    await load();
  } catch (e) {
    error.value = errorText(e);
  } finally {
    saving.value = false;
  }
}
function values() {
  if (error.value && skipSchedule.value) return undefined;
  if (loading.value || error.value)
    throw new Error("排期资料未加载成功，请刷新排期后再分配");
  return [...new Set(props.userIds)].map(uid => clean(plans.value[uid], uid));
}
defineExpose({ values });
</script>
<template>
  <section v-if="userIds.length" v-loading="loading" class="schedule-panel">
    <div class="schedule-heading">
      <strong>负荷与排期</strong
      ><el-button text @click="load">刷新排期</el-button>
    </div>
    <p class="muted">
      建议按顺序排队、整工作日估算。周末不排开发；请假、节假日及其他占用请填不可用日期，尚未自动读取请假。建议须人工核实，不自动承诺交期。
    </p>
    <div class="schedule-fields">
      <el-form-item label="最早可开始"
        ><el-date-picker
          v-model="available"
          type="date"
          value-format="YYYY-MM-DD"
      /></el-form-item>
      <el-form-item label="每日可开发（小时）"
        ><el-input-number v-model="daily" :min="0.5" :max="12" :step="0.5"
      /></el-form-item>
      <el-form-item label="不可用日期"
        ><el-date-picker
          v-model="excluded"
          type="dates"
          value-format="YYYY-MM-DD"
      /></el-form-item>
    </div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-checkbox v-if="error" v-model="skipSchedule"
      >排期资料暂不可用，本次仅保存原有分配，不保存排期</el-checkbox
    >
    <section
      v-for="context in contexts"
      :key="context.user_id"
      class="person-plan"
    >
      <strong>{{ context.name }}</strong>
      <p class="muted">
        待开发 {{ count(context, "planned") }} · 开发中
        {{ count(context, "developing") }} · 返工/补充
        {{ count(context, "returned") }} · 待验收
        {{ count(context, "acceptance") }} · 逾期
        {{
          context.items.filter(t => t.due_date && t.due_date < today()).length
        }}
        · 未排期 {{ context.items.filter(t => !t.schedule?.start_date).length }}
      </p>
      <el-collapse
        ><el-collapse-item
          :title="`已有任务 ${context.items.length} 条 · 查看并核实`"
        >
          <div
            v-for="task in context.items"
            :key="task.id"
            class="existing-task"
          >
            <strong>DW-{{ task.id }} · {{ task.title }}</strong>
            <span
              >{{ statuses[task.status] }} · 计划
              {{ task.schedule?.start_date || "未记录开始" }} ～
              {{ task.schedule?.end_date || task.due_date || "未排期" }}</span
            >
            <span
              >剩余 {{ task.schedule?.remaining_hours ?? "待核实" }} 小时 ·
              {{ task.schedule?.confirmed ? "已核实" : "待核实" }}
              <template v-if="task.schedule?.updated_at"
                >· 记录于
                {{
                  task.schedule.updated_at.replace("T", " ").slice(0, 16)
                }}</template
              ></span
            >
            <el-button
              v-if="task.can_edit"
              link
              type="primary"
              @click="
                edit = {
                  id: task.id,
                  version: task.version,
                  plan: clean(task.schedule, context.user_id)
                }
              "
              >核实工时与排期</el-button
            >
          </div>
        </el-collapse-item></el-collapse
      >
      <div class="schedule-fields">
        <el-form-item label="本次个人预计剩余（小时）"
          ><el-input-number
            v-model="plans[context.user_id].remaining_hours"
            :min="0"
            :max="100000"
            :precision="1"
            @change="plans[context.user_id].confirmed = false"
        /></el-form-item>
        <el-form-item label="需求期望完成日"
          ><el-date-picker
            v-model="plans[context.user_id].expected_date"
            type="date"
            value-format="YYYY-MM-DD"
        /></el-form-item>
      </div>
      <p class="suggestion">
        {{
          suggestions[context.user_id]?.reason ||
          `建议：${suggestions[context.user_id]?.start} ～ ${suggestions[context.user_id]?.end}`
        }}
        <el-button
          v-if="suggestions[context.user_id]?.start"
          link
          type="primary"
          @click="apply(context.user_id)"
          >采用建议</el-button
        >
      </p>
      <div class="schedule-fields">
        <el-form-item label="计划开始日"
          ><el-date-picker
            v-model="plans[context.user_id].start_date"
            type="date"
            value-format="YYYY-MM-DD"
            @change="plans[context.user_id].confirmed = false"
        /></el-form-item>
        <el-form-item label="计划交付日"
          ><el-date-picker
            v-model="plans[context.user_id].end_date"
            type="date"
            value-format="YYYY-MM-DD"
            @change="plans[context.user_id].confirmed = false"
        /></el-form-item>
      </div>
      <p
        v-if="
          plans[context.user_id].expected_date &&
          plans[context.user_id].end_date &&
          plans[context.user_id].end_date! >
            plans[context.user_id].expected_date!
        "
        class="late"
      >
        计划交付晚于需求期望，请与需求人协商。
      </p>
      <el-checkbox v-model="plans[context.user_id].confirmed"
        >我已与该开发人核实以上工时和排期</el-checkbox
      >
      <el-input
        v-model="plans[context.user_id].note"
        type="textarea"
        :rows="2"
        placeholder="核实说明 / 排期调整原因；确认时必填"
        maxlength="2000"
      />
    </section>
    <el-dialog
      :model-value="!!edit"
      title="核实已有任务排期"
      width="min(520px, 95vw)"
      append-to-body
      :close-on-click-modal="false"
      @close="edit = null"
    >
      <template v-if="edit"
        ><el-form label-position="top">
          <el-form-item label="剩余开发工时"
            ><el-input-number
              v-model="edit.plan.remaining_hours"
              :min="0"
              :max="100000"
              :precision="1"
          /></el-form-item>
          <el-form-item label="计划开始日"
            ><el-date-picker
              v-model="edit.plan.start_date"
              type="date"
              value-format="YYYY-MM-DD"
          /></el-form-item>
          <el-form-item label="计划交付日"
            ><el-date-picker
              v-model="edit.plan.end_date"
              type="date"
              value-format="YYYY-MM-DD"
          /></el-form-item>
          <el-checkbox v-model="edit.plan.confirmed"
            >我已与开发人核实</el-checkbox
          >
          <el-input
            v-model="edit.plan.note"
            type="textarea"
            placeholder="核实说明 / 调整原因"
            maxlength="2000"
          /> </el-form
        ><el-button type="primary" :loading="saving" @click="saveExisting"
          >保存核实</el-button
        ></template
      >
    </el-dialog>
  </section>
</template>
<style scoped>
.schedule-panel {
  border-top: 1px solid var(--line);
  margin-top: 16px;
  padding-top: 16px;
  font-size: var(--text-base);
}
.schedule-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.muted {
  color: var(--ink-muted);
  line-height: 1.7;
  margin: 8px 0 16px;
}
.person-plan {
  border-top: 1px solid var(--line);
  padding: 16px 0;
}
.schedule-fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  margin-top: 16px;
}
.schedule-fields :deep(.el-date-editor),
.schedule-fields :deep(.el-input-number) {
  width: 100%;
}
.existing-task {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 8px;
  border-bottom: 1px solid var(--line);
  padding: 12px 0;
}
.suggestion {
  background: var(--surface-sunken);
  padding: 12px;
  line-height: 1.6;
}
.late {
  color: var(--danger);
}
@media (max-width: 600px) {
  .schedule-fields {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
