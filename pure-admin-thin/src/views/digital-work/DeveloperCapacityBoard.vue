<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import {
  confirmCapacityPlan,
  getCapacityBoard,
  previewCapacityPlan,
  type CapacityBoard,
  type CapacityPerson,
  type CapacityPlanInput
} from "@/api/digital-work";
import { errorText, priorities, statuses, today } from "./constants";

const props = withDefaults(
  defineProps<{
    refreshKey: number;
    readonly?: boolean;
    personal?: boolean;
  }>(),
  { readonly: false, personal: false }
);
const emit = defineEmits<{ handle: [id: number] }>();
const board = ref<CapacityBoard | null>(null);
const loading = ref(false);
const saving = ref(false);
const error = ref("");
const tableRef = ref();
const dialogOpen = ref(false);
const selected = ref<CapacityPerson | null>(null);
const editingHours = ref<Set<number>>(new Set());
const preview = ref<Awaited<ReturnType<typeof previewCapacityPlan>> | null>(
  null
);
const draft = ref<CapacityPlanInput>({
  start_date: today(),
  daily_hours: 6,
  note: "",
  items: []
});
let requestId = 0;

async function load() {
  const current = ++requestId;
  loading.value = true;
  error.value = "";
  try {
    const result = await getCapacityBoard();
    if (current === requestId) board.value = result;
  } catch (e) {
    if (current === requestId) error.value = errorText(e);
  } finally {
    if (current === requestId) loading.value = false;
  }
}

watch(() => props.refreshKey, load, { immediate: true });
watch(draft, () => (preview.value = null), { deep: true });

function currentTasks(person: CapacityPerson) {
  return person.tasks.filter(task =>
    ["developing", "returned"].includes(task.status)
  );
}
function planningStatus(person: CapacityPerson) {
  if (!person.schedulable_count) return "暂无待排需求";
  if (person.confirmed_count === person.schedulable_count) {
    return person.confirmed_through
      ? `已确认至 ${person.confirmed_through}`
      : "已确认，暂无排期";
  }
  if (person.confirmed_count)
    return `已确认 ${person.confirmed_count}/${person.schedulable_count} 项`;
  return "待核实";
}
function scheduleText(task: CapacityPerson["tasks"][number]) {
  if (!task.schedulable) return "等待需求人验收";
  if (!task.schedule?.confirmed) return "待核实";
  if (task.schedule.remaining_hours === 0) return "暂不排期";
  return `${task.schedule.start_date} ～ ${task.schedule.end_date}`;
}
function openPlan(person: CapacityPerson) {
  selected.value = person;
  draft.value = {
    start_date: today(),
    daily_hours: 6,
    note: "",
    items: person.tasks
      .filter(task => task.schedulable)
      .map(task => ({
        demand_id: task.id,
        version: task.version,
        remaining_hours:
          task.schedule?.remaining_hours ?? task.estimated_hours ?? 0
      }))
  };
  editingHours.value = new Set(
    draft.value.items
      .filter(item => item.remaining_hours === 0)
      .map(item => item.demand_id)
  );
  preview.value = null;
  dialogOpen.value = true;
}
function taskFor(id: number) {
  return selected.value?.tasks.find(task => task.id === id);
}
function editHours(id: number) {
  editingHours.value = new Set([...editingHours.value, id]);
}
function hourSource(id: number) {
  return taskFor(id)?.schedule?.remaining_hours != null
    ? "沿用上次核实的剩余工时"
    : "已从需求预计工时带入";
}
function move(index: number, offset: number) {
  const target = index + offset;
  if (target < 0 || target >= draft.value.items.length) return;
  const items = [...draft.value.items];
  [items[index], items[target]] = [items[target], items[index]];
  draft.value.items = items;
}
const deferredCount = computed(
  () => draft.value.items.filter(item => item.remaining_hours === 0).length
);
const previewDates = computed(
  () => new Map(preview.value?.items.map(item => [item.demand_id, item]) || [])
);
async function calculate() {
  if (!selected.value) return;
  saving.value = true;
  try {
    preview.value = await previewCapacityPlan(selected.value.id, draft.value);
  } catch (e) {
    ElMessage.error(errorText(e));
  } finally {
    saving.value = false;
  }
}
async function confirm() {
  if (!selected.value || !preview.value) return;
  saving.value = true;
  try {
    board.value = await confirmCapacityPlan(selected.value.id, draft.value);
    dialogOpen.value = false;
    ElMessage.success(
      preview.value.through
        ? `排期已确认至 ${preview.value.through}`
        : "已确认，本轮需求暂不排期"
    );
  } catch (e) {
    ElMessage.error(errorText(e));
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <section
    class="capacity"
    :aria-label="personal ? '我的排期状态' : '开发负荷与排期'"
  >
    <div class="section-head">
      <div>
        <span class="eyebrow">CAPACITY / SCHEDULE</span>
        <h3>{{ personal ? "我的排期状态" : "开发负荷与排期" }}</h3>
        <p>
          {{
            personal
              ? "查看我的当前任务、剩余队列和负责人已核实的排期。"
              : "先看正在开发和待开始数量；确认整组排期后，才显示可靠的“排期至”日期。"
          }}
        </p>
      </div>
      <el-button :loading="loading" @click="load">刷新排期</el-button>
    </div>
    <el-alert
      v-if="error"
      :title="error"
      type="error"
      :closable="false"
      show-icon
    />
    <el-table
      v-else
      ref="tableRef"
      v-loading="loading"
      :data="board?.people || []"
      class="capacity-table"
      row-key="id"
      empty-text="暂无开发队列"
      aria-label="开发负荷与排期汇总"
    >
      <el-table-column type="expand" width="42">
        <template #default="{ row: person }">
          <div class="task-list">
            <div v-for="task in person.tasks" :key="task.id" class="task-row">
              <el-button link type="primary" @click="emit('handle', task.id)">
                DW-{{ task.id }} · {{ task.title }}
              </el-button>
              <div class="task-stage">
                <span class="stage-mark">{{ statuses[task.status] }}</span>
                <span>进度 {{ task.progress }}%</span>
              </div>
              <div class="task-hours">
                <span>剩余 / 预计</span>
                <strong :class="{ warning: !task.remaining_hours }">
                  {{
                    task.remaining_hours > 0
                      ? `${task.remaining_hours} 小时`
                      : "待补充"
                  }}
                </strong>
              </div>
              <div class="task-dates">
                <span :class="{ danger: task.overdue }">
                  目标 {{ task.due_date || "未排期" }}
                </span>
                <span>计划 {{ scheduleText(task) }}</span>
              </div>
            </div>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="开发人" min-width="150" fixed>
        <template #default="{ row }">
          <div class="developer-cell">
            <strong>{{ row.name }}</strong>
            <span>{{ row.schedulable_count }} 项待排</span>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="当前开发" min-width="300">
        <template #default="{ row }">
          <div v-if="currentTasks(row).length" class="current-work">
            <span class="current-title">{{ currentTasks(row)[0].title }}</span>
            <span v-if="currentTasks(row).length > 1" class="muted">
              等 {{ currentTasks(row).length }} 项
            </span>
          </div>
          <span v-else class="muted">暂无进行中的需求</span>
        </template>
      </el-table-column>
      <el-table-column label="本月进展" min-width="210">
        <template #default="{ row }">
          <div class="month-metrics">
            <span
              >本月需求 <strong>{{ row.month_assigned || 0 }}</strong></span
            >
            <span
              >已完成 <strong>{{ row.month_completed || 0 }}</strong></span
            >
          </div>
        </template>
      </el-table-column>
      <el-table-column label="任务队列" min-width="360">
        <template #default="{ row }">
          <div class="queue-metrics">
            <span class="queue-total"
              >当前总数 <strong>{{ row.tasks.length }}</strong></span
            >
            <span
              >待开始 <strong>{{ row.counts.planned || 0 }}</strong></span
            >
            <span
              >开发中 <strong>{{ currentTasks(row).length }}</strong></span
            >
            <span
              >待验收 <strong>{{ row.counts.acceptance || 0 }}</strong></span
            >
          </div>
        </template>
      </el-table-column>
      <el-table-column label="风险提示" min-width="190">
        <template #default="{ row }">
          <div class="metric-pair">
            <span :class="{ warning: row.unestimated }">
              缺工时 <strong>{{ row.unestimated }}</strong>
            </span>
            <span :class="{ danger: row.overdue }">
              逾期 <strong>{{ row.overdue }}</strong>
            </span>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="排期状态" min-width="215">
        <template #default="{ row }">
          <span
            class="schedule-state"
            :class="{
              confirmed:
                row.schedulable_count &&
                row.confirmed_count === row.schedulable_count
            }"
          >
            {{ planningStatus(row) }}
          </span>
        </template>
      </el-table-column>
      <el-table-column label="操作" :width="readonly ? 110 : 215" fixed="right">
        <template #default="{ row }">
          <div class="row-actions">
            <el-button link @click="tableRef?.toggleRowExpansion(row)">
              展开明细
            </el-button>
            <el-button
              v-if="!readonly"
              type="primary"
              plain
              :disabled="!row.schedulable_count"
              @click="openPlan(row)"
              >核实排期</el-button
            >
          </div>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog
      v-model="dialogOpen"
      :title="`${selected?.name || ''} · 核实开发排期`"
      width="min(920px, 95vw)"
      append-to-body
      :close-on-click-modal="false"
      :close-on-press-escape="!saving"
      :show-close="!saving"
    >
      <p class="dialog-note">
        工时已从需求预计工时或上次核实结果自动带入，无需重复填写；实际剩余工作量有变化时再调整。填
        0
        表示暂不排期，本轮日历计算会跳过。正数工时按下方顺序连续排期；已在开发或返工的需求保留原开始日期，只重算结束日期和后续队列。公司日历会自动跳过节假日并纳入调休补班。
      </p>
      <div class="plan-settings">
        <el-form-item label="剩余工时重排起点">
          <el-date-picker
            v-model="draft.start_date"
            value-format="YYYY-MM-DD"
            :disabled-date="
              date => date.getTime() < new Date(today()).setHours(0, 0, 0, 0)
            "
          />
        </el-form-item>
        <el-form-item label="每日可开发（小时）">
          <el-input-number
            v-model="draft.daily_hours"
            :min="0.5"
            :max="24"
            :step="0.5"
            :precision="1"
          />
        </el-form-item>
      </div>
      <div class="plan-list">
        <div
          v-for="(item, index) in draft.items"
          :key="item.demand_id"
          class="plan-row"
          :class="{ 'is-deferred': item.remaining_hours === 0 }"
        >
          <span class="order">{{ index + 1 }}</span>
          <div class="plan-title">
            <strong
              >DW-{{ item.demand_id }} ·
              {{ taskFor(item.demand_id)?.title }}</strong
            >
            <span
              >{{ statuses[taskFor(item.demand_id)?.status || ""] }} ·
              {{
                priorities[taskFor(item.demand_id)?.priority || "normal"]
              }}</span
            >
          </div>
          <div class="hours-field">
            <template v-if="editingHours.has(item.demand_id)">
              <el-input-number
                v-model="item.remaining_hours"
                :min="0"
                :max="100000"
                :step="0.5"
                :precision="1"
                aria-label="剩余工时"
              />
              <span :class="{ warning: item.remaining_hours === 0 }">
                {{
                  item.remaining_hours === 0
                    ? "0 表示暂不排期"
                    : "调整后请重新预览"
                }}
              </span>
            </template>
            <template v-else>
              <div class="hours-value">
                <strong>{{ item.remaining_hours }} 小时</strong>
                <el-button
                  link
                  type="primary"
                  @click="editHours(item.demand_id)"
                >
                  调整
                </el-button>
              </div>
              <span>{{ hourSource(item.demand_id) }}</span>
            </template>
          </div>
          <span class="plan-date">
            <template
              v-if="
                previewDates.get(item.demand_id)?.start_date &&
                previewDates.get(item.demand_id)?.end_date
              "
            >
              {{ previewDates.get(item.demand_id)?.start_date }} ～
              {{ previewDates.get(item.demand_id)?.end_date }}
            </template>
            <template
              v-else-if="
                previewDates.get(item.demand_id)?.remaining_hours === 0
              "
              >暂不排期</template
            >
            <template v-else>待预览</template>
          </span>
          <div class="order-actions">
            <el-button
              text
              :disabled="index === 0"
              :aria-label="`上移 DW-${item.demand_id}`"
              @click="move(index, -1)"
              >↑</el-button
            >
            <el-button
              text
              :disabled="index === draft.items.length - 1"
              :aria-label="`下移 DW-${item.demand_id}`"
              @click="move(index, 1)"
              >↓</el-button
            >
          </div>
        </div>
      </div>
      <el-form-item label="核实说明（选填）">
        <el-input
          v-model="draft.note"
          maxlength="2000"
          placeholder="例如：已与开发人确认优先级和剩余工作量"
        />
      </el-form-item>
      <p v-if="preview" class="preview-summary">
        已按公司日历预览（含节假日与调休补班）。本轮共
        {{ preview.items.length }} 项，其中 {{ deferredCount }} 项暂不排期；
        <template v-if="preview.through">
          预计排期至 <strong>{{ preview.through }}</strong>
        </template>
        <template v-else>本轮暂无需要排期的工时</template>
      </p>
      <template #footer>
        <el-button :disabled="saving" @click="dialogOpen = false"
          >取消</el-button
        >
        <el-button type="primary" plain :loading="saving" @click="calculate">
          预览排期
        </el-button>
        <el-button
          type="primary"
          :loading="saving"
          :disabled="!preview"
          @click="confirm"
          >确认整组排期</el-button
        >
      </template>
    </el-dialog>
  </section>
</template>

<style scoped>
.capacity {
  position: relative;
  margin-top: 24px;
  padding-top: 18px;
  border-top: 1px solid var(--line);
}
.capacity::before {
  position: absolute;
  top: -2px;
  left: 0;
  width: 32px;
  height: 4px;
  content: "";
  background: var(--brand-600);
}
.section-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 16px;
}
.section-head h3 {
  margin: 3px 0 6px;
  color: var(--ink-strong);
}
.eyebrow {
  color: var(--brand-600);
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.08em;
}
.section-head p,
.dialog-note {
  color: var(--ink-muted);
  line-height: 1.7;
  margin: 0;
}
.task-list {
  margin: 0 18px 8px 48px;
  border-top: 1px solid var(--line);
}
.task-row {
  display: grid;
  grid-template-columns:
    minmax(260px, 2fr) minmax(150px, 0.8fr) minmax(130px, 0.7fr)
    minmax(230px, 1.2fr);
  align-items: center;
  gap: 20px;
  min-height: 64px;
  border-bottom: 1px solid var(--line);
  font-size: var(--text-base);
}
.task-row :deep(.el-button) {
  justify-content: flex-start;
  min-width: 0;
  overflow: hidden;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.task-stage,
.task-hours,
.task-dates {
  display: grid;
  gap: 4px;
  color: var(--ink-muted);
}
.stage-mark {
  width: fit-content;
  padding: 2px 8px;
  color: var(--brand-600);
  background: color-mix(in srgb, var(--brand-600) 9%, transparent);
}
.task-hours strong {
  color: var(--ink-strong);
  font-weight: 600;
}
.developer-cell,
.current-work {
  display: grid;
  gap: 5px;
}
.developer-cell strong {
  color: var(--ink-strong);
  font-size: 15px;
}
.developer-cell span {
  color: var(--ink-muted);
  font-family: var(--font-mono);
  font-size: 11px;
}
.current-title {
  color: var(--ink-strong);
  font-weight: 600;
}
.muted {
  color: var(--ink-muted);
}
.warning {
  color: var(--warning);
  font-weight: 600;
}
.danger {
  color: var(--danger);
  font-weight: 600;
}
.metric-pair {
  display: flex;
  align-items: center;
  gap: 18px;
  color: var(--ink-muted);
  white-space: nowrap;
}
.queue-metrics {
  display: flex;
  align-items: center;
  gap: 18px;
  color: var(--ink-muted);
  white-space: nowrap;
}
.month-metrics {
  display: flex;
  align-items: center;
  gap: 18px;
  color: var(--ink-muted);
  white-space: nowrap;
}
.month-metrics strong {
  margin-left: 4px;
  color: var(--ink-strong);
  font-family: var(--font-mono);
  font-size: 16px;
}
.month-metrics span:last-child strong {
  color: var(--brand-600);
}
.queue-metrics strong {
  margin-left: 4px;
  color: var(--ink-strong);
  font-family: var(--font-mono);
  font-size: 16px;
}
.queue-total {
  padding-right: 18px;
  border-right: 1px solid var(--line);
}
.queue-total strong {
  color: var(--brand-600);
}
.metric-pair strong {
  margin-left: 4px;
  color: var(--ink-strong);
  font-family: var(--font-mono);
  font-size: 16px;
}
.metric-pair .warning strong,
.metric-pair .warning {
  color: var(--warning);
}
.metric-pair .danger strong,
.metric-pair .danger {
  color: var(--danger);
}
.schedule-state {
  display: inline-flex;
  align-items: center;
  min-height: 28px;
  padding: 0 10px;
  color: var(--ink-body);
  background: color-mix(in srgb, var(--ink-muted) 8%, transparent);
  border-left: 3px solid var(--ink-muted);
  white-space: nowrap;
}
.schedule-state.confirmed {
  color: var(--success);
  background: color-mix(in srgb, var(--success) 8%, transparent);
  border-left-color: var(--success);
}
.row-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  white-space: nowrap;
}
.row-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}
.capacity-table :deep(.el-table__header th) {
  color: var(--ink-muted);
  font-weight: 500;
  background: color-mix(in srgb, var(--ink-muted) 4%, transparent);
}
.capacity-table :deep(.el-table__cell) {
  padding: 14px 0;
}
.capacity-table :deep(.el-table__row:hover > td.el-table__cell) {
  background: color-mix(in srgb, var(--brand-600) 4%, transparent);
}
.plan-settings {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
  margin-top: 16px;
}
.plan-list {
  border-top: 1px solid var(--line);
  margin-bottom: 18px;
}
.plan-row {
  display: grid;
  grid-template-columns: 30px minmax(240px, 1fr) 190px 210px 80px;
  align-items: center;
  gap: 12px;
  min-height: 64px;
  border-bottom: 1px solid var(--line);
}
.plan-row.is-deferred {
  background: color-mix(in srgb, var(--ink-muted) 5%, transparent);
}
.hours-field {
  display: grid;
  gap: 3px;
}
.hours-field span {
  color: var(--ink-muted);
  font-size: var(--text-sm);
}
.hours-field span.warning {
  color: var(--warning);
}
.hours-value {
  display: flex;
  align-items: center;
  gap: 10px;
}
.hours-value strong {
  color: var(--ink-strong);
}
.order {
  color: var(--ink-muted);
  font-family: var(--font-mono);
}
.plan-title {
  display: grid;
  gap: 4px;
  min-width: 0;
}
.plan-title strong {
  color: var(--ink-strong);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.plan-title span,
.plan-date {
  color: var(--ink-muted);
  font-size: var(--text-base);
}
.order-actions {
  display: flex;
  gap: 2px;
}
.order-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}
.preview-summary {
  border-left: 3px solid var(--brand-600);
  background: color-mix(in srgb, var(--brand-600) 6%, transparent);
  color: var(--ink-body);
  padding: 10px 12px;
}
:deep(.el-table),
:deep(.el-form-item__label),
:deep(.el-input__inner) {
  font-size: var(--text-base);
}
@media (max-width: 900px) {
  .task-row,
  .plan-row {
    grid-template-columns: minmax(0, 1fr);
    padding: 12px 0;
  }
  .order {
    display: none;
  }
  .plan-settings {
    grid-template-columns: minmax(0, 1fr);
  }
  .task-list {
    margin-left: 18px;
  }
}
</style>
