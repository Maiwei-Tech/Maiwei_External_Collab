<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { ElConfigProvider } from "element-plus";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import "dayjs/locale/zh-cn";
import {
  getAssignmentProgress,
  type AssignmentProgress,
  type AssignmentTotals
} from "@/api/supply-chain";
import EmptyState from "@/components/portal/EmptyState.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import {
  RequestGate,
  errorMessage,
  localToday,
  taskStatusLabel,
  statusTone,
  uploadTime
} from "./logic";
import { shiftDay, weekStart, weekLabel } from "./assignment-week";

const props = defineProps<{
  revision: number;
  initialWeek?: string;
}>();
const emit = defineEmits<{
  open: [id: number];
}>();
const week = ref(props.initialWeek || weekStart(localToday()));
const anchor = ref(localToday());
const preset = computed(() =>
  week.value === weekStart(anchor.value)
    ? "thisWeek"
    : week.value === shiftDay(weekStart(anchor.value), -7)
      ? "lastWeek"
      : "custom"
);
const data = ref<AssignmentProgress | null>(null);
const assigneeId = ref<number>();
const loading = ref(false);
const error = ref("");
const opened = ref(false);
const category = ref<keyof AssignmentTotals>("assigned");
const detailDay = ref("");
const page = ref(1);
const gate = new RequestGate();
const labels: Record<keyof AssignmentTotals, string> = {
  assigned: "总分配",
  approved: "已通过",
  cancelled: "已取消",
  in_progress: "处理中",
  rejected: "已否决",
  failed: "未找到",
  direct: "转为直录",
  other: "其他"
};
const badgeTones = {
  info: "neutral",
  success: "success",
  warning: "warning",
  danger: "danger"
} as const;
const details = computed(() =>
  (data.value?.tasks || []).filter(
    row =>
      (category.value === "assigned" || row.outcome === category.value) &&
      (!detailDay.value || row.assigned_date === detailDay.value)
  )
);
const selectedName = computed(
  () => data.value?.people.find(p => p.user_id === assigneeId.value)?.name
);
async function load() {
  const request = gate.begin();
  data.value = null;
  loading.value = true;
  error.value = "";
  opened.value = false;
  try {
    const result = await getAssignmentProgress(
      week.value,
      assigneeId.value,
      request.signal
    );
    if (request.current()) data.value = result;
  } catch (e) {
    if (request.current()) error.value = errorMessage(e);
  } finally {
    if (request.current()) loading.value = false;
  }
}
function choosePreset(value: string) {
  anchor.value = localToday();
  week.value = shiftDay(weekStart(anchor.value), value === "lastWeek" ? -7 : 0);
}
function chooseWeek(value: string | null) {
  if (value) week.value = weekStart(value);
}
function showDetails(kind: keyof AssignmentTotals = "assigned", day = "") {
  category.value = kind;
  detailDay.value = day;
  page.value = 1;
  opened.value = true;
}
function openTask(id: number) {
  opened.value = false;
  emit("open", id);
}
watch(() => [week.value, assigneeId.value, props.revision], load, {
  immediate: true
});
onBeforeUnmount(() => gate.cancel());
defineExpose({ week });
</script>

<template>
  <section
    class="sc-assignment-progress"
    aria-label="按分配周追踪寻源结果"
    :aria-busy="loading"
  >
    <div class="sc-performance-heading">
      <h3>每周寻源进度</h3>
      <el-button text :disabled="loading" @click="load">刷新</el-button>
    </div>
    <el-radio-group
      :model-value="preset"
      aria-label="寻源统计周"
      @change="choosePreset(String($event))"
    >
      <el-radio-button value="thisWeek">本周</el-radio-button
      ><el-radio-button value="lastWeek">上周</el-radio-button>
    </el-radio-group>
    <div class="sc-week-picker">
      <el-button aria-label="前一周" @click="week = shiftDay(week, -7)"
        >上一周</el-button
      >
      <ElConfigProvider :locale="zhCn">
        <el-date-picker
          :model-value="week"
          type="week"
          value-format="YYYY-MM-DD"
          format="YYYY-MM-DD"
          :clearable="false"
          aria-label="选择统计周"
          placeholder="选择周"
          :disabled-date="
            (d: Date) =>
              weekStart(
                `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
              ) > weekStart(localToday())
          "
          @update:model-value="chooseWeek"
        />
      </ElConfigProvider>
      <el-button
        aria-label="后一周"
        :disabled="week >= weekStart(localToday())"
        @click="week = shiftDay(week, 7)"
        >下一周</el-button
      >
    </div>
    <p class="sc-week-range">{{ weekLabel(week) }}</p>
    <p class="sc-muted">
      统计这一周分配的 SKU，查看截至当前的结果。同 SKU 周内重复分配只计 1 个。
    </p>
    <el-alert v-if="error" :title="error" type="error" :closable="false"
      ><el-button text @click="load">重试</el-button></el-alert
    >
    <p v-if="assigneeId" class="sc-muted">
      分配归属：{{ selectedName || "所选采购" }}
      <el-button text @click="assigneeId = undefined">查看全部采购</el-button>
    </p>
    <MetricGrid plain>
      <MetricCard
        v-for="key in ['assigned', 'approved', 'cancelled'] as const"
        :key="key"
        :label="labels[key]"
        :value="data ? data.totals[key] : '--'"
        :clickable="!!data"
        @click="data && showDetails(key)"
      />
    </MetricGrid>
    <p v-if="data" class="sc-muted">
      处理中 {{ data.totals.in_progress }} · 已否决 {{ data.totals.rejected }} ·
      未找到 {{ data.totals.failed }} · 转为直录 {{ data.totals.direct }} · 其他
      {{ data.totals.other }}
    </p>
    <template v-if="data">
      <div class="sc-performance-heading">
        <h3>按日分配</h3>
        <el-button text @click="showDetails()">全部明细</el-button>
      </div>
      <p class="sc-muted">通过、取消均归到该 SKU 的分配日。</p>
      <el-table :data="data.daily" class="sc-week-daily" size="default">
        <el-table-column label="分配日期" min-width="94"
          ><template #default="{ row }">{{
            row.date.slice(5)
          }}</template></el-table-column
        >
        <el-table-column
          v-for="key in ['assigned', 'approved', 'cancelled'] as const"
          :key="key"
          :label="key === 'assigned' ? '分配' : labels[key]"
          min-width="65"
          align="center"
        >
          <template #default="{ row }"
            ><el-button
              text
              :disabled="!row[key]"
              :aria-label="`${row.date} ${labels[key]} ${row[key]} 个SKU`"
              @click="showDetails(key, row.date)"
              >{{ row[key] }}</el-button
            ></template
          >
        </el-table-column>
      </el-table>
      <div class="sc-performance-heading"><h3>按分配采购</h3></div>
      <div
        v-for="person in data.people"
        :key="person.user_id ?? 'unknown'"
        class="sc-week-person"
      >
        <el-button
          text
          :disabled="person.user_id === null"
          :aria-pressed="assigneeId === person.user_id"
          @click="
            assigneeId =
              assigneeId === person.user_id
                ? undefined
                : (person.user_id ?? undefined)
          "
          >{{ person.name }}</el-button
        >
        <span
          >分配 {{ person.assigned }} · 通过 {{ person.approved }} · 取消
          {{ person.cancelled }}</span
        >
      </div>
      <EmptyState
        v-if="!data.totals.assigned"
        title="这周没有符合条件的分配记录"
        size="compact"
      />
      <p class="sc-muted">
        结果更新于
        {{
          uploadTime(data.as_of)
        }}；采购归属取周内首次分配记录，当前接手人可在明细中查看。
      </p>
    </template>
    <el-dialog
      v-model="opened"
      :title="`${detailDay || weekLabel(week)} · ${labels[category]}明细`"
      width="min(1160px, calc(100vw - 32px))"
      align-center
      append-to-body
      class="sc-artwork-dialog sc-assignment-dialog"
    >
      <template #header="{ titleId }">
        <div class="sc-assignment-title-row">
          <h2 :id="titleId">{{ labels[category] }}明细</h2>
          <StatusBadge :dot="false">{{ details.length }} 个 SKU</StatusBadge>
        </div>
        <p class="sc-assignment-period">
          {{ detailDay || weekLabel(week) }}
          <span v-if="selectedName"> · {{ selectedName }}</span>
        </p>
      </template>
      <div class="sc-assignment-context">
        <span>所选周分配的 SKU，查看截至当前的处理结果。</span>
        <span>更新于 {{ data ? uploadTime(data.as_of) : "待查询" }}</span>
      </div>
      <el-table
        :data="details.slice((page - 1) * 20, page * 20)"
        row-key="task_id"
        max-height="55vh"
        class="studio-table sc-assignment-table"
      >
        <el-table-column
          type="index"
          label="序号"
          width="64"
          :index="(index: number) => (page - 1) * 20 + index + 1"
        />
        <el-table-column label="产品信息" min-width="320">
          <template #default="{ row }">
            <el-button
              text
              class="sc-assignment-product"
              :aria-label="`查看 ${row.sku} ${row.product_name} 的寻源资料`"
              @click="openTask(row.task_id)"
            >
              <span class="sc-assignment-sku">{{ row.sku }}</span>
              <span class="sc-assignment-name">{{ row.product_name }}</span>
            </el-button>
          </template>
        </el-table-column>
        <el-table-column prop="assigned_date" label="分配日期" width="120" />
        <el-table-column prop="name" label="当时分配给" width="116" />
        <el-table-column
          prop="current_assignee_name"
          label="当前采购"
          width="116"
        />
        <el-table-column label="当前结果" width="142"
          ><template #default="{ row }">
            <StatusBadge
              :tone="
                row.workflow_version === 3
                  ? 'neutral'
                  : badgeTones[statusTone(row.status)]
              "
              >{{
                row.workflow_version === 3
                  ? "已转直接录入"
                  : taskStatusLabel(row)
              }}</StatusBadge
            ></template
          ></el-table-column
        >
        <template #empty
          ><EmptyState title="没有符合条件的 SKU" size="compact"
        /></template>
      </el-table>
      <template #footer>
        <div class="sc-assignment-footer">
          <span class="sc-assignment-hint">点击产品查看寻源资料</span>
          <el-pagination
            v-model:current-page="page"
            :total="details.length"
            :page-size="20"
            :pager-count="5"
            layout="total, prev, pager, next"
          />
        </div>
      </template>
    </el-dialog>
  </section>
</template>

<style scoped lang="scss">
.sc-assignment-progress {
  font-size: var(--text-reading);
  min-width: 0;
}
.sc-assignment-progress p {
  margin-block: 10px;
  line-height: 1.6;
}
.sc-week-picker {
  display: flex;
  gap: 6px;
  margin-top: 12px;
  align-items: center;
}
.sc-week-picker :deep(.el-date-editor) {
  width: 100%;
  min-width: 0;
  flex: 1;
}
.sc-week-range {
  font-weight: 600;
  color: var(--ink-strong);
}
.sc-week-daily {
  margin-bottom: 16px;
}
.sc-week-person {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
  border-bottom: 1px solid var(--line);
  padding-block: 8px;
}
.sc-week-person span {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.sc-week-person [aria-pressed="true"] {
  color: var(--brand-ink);
}

.sc-assignment-title-row {
  display: flex;
  gap: 12px;
  align-items: center;
  padding-right: 32px;

  h2 {
    margin: 0;
    color: var(--ink-strong);
    font-size: var(--text-lg);
    font-weight: 600;
  }
}
.sc-assignment-period {
  margin: 8px 0 0;
  color: var(--ink-muted);
  font-size: var(--text-base);
  font-variant-numeric: tabular-nums;
}
.sc-assignment-context {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 6px 16px;
  padding: 14px 24px;
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.6;
}
.sc-assignment-table {
  font-size: var(--text-base);

  :deep(.el-table__cell) {
    padding-block: 12px;
  }
  :deep(.cell) {
    padding-inline: 16px;
    line-height: 1.6;
  }
  :deep(.el-table__empty-text) {
    width: 100%;
    line-height: normal;
  }
  :deep(.portal-status) {
    font-size: var(--text-reading);
  }
  .sc-assignment-product.el-button {
    width: 100%;
    height: auto;
    padding: 6px 8px;
    text-align: left;
    white-space: normal;
    color: var(--ink-body);
    border-radius: var(--radius-control);
    transition: background-color var(--motion-fast) var(--ease-out);

    :deep(> span) {
      display: flex;
      width: 100%;
      min-width: 0;
      flex-direction: column;
      align-items: flex-start;
      gap: 4px;
    }
    &:hover {
      color: var(--ink-strong);
      background: var(--surface-sunken);
    }
    &:focus-visible {
      outline: 2px solid var(--brand-600);
      outline-offset: 2px;
    }
  }
}
.sc-assignment-sku {
  color: var(--ink-strong);
  font-family: var(--font-mono);
  font-size: var(--text-base);
  font-weight: 600;
  line-height: 1.5;
  overflow-wrap: anywhere;
}
.sc-assignment-name {
  font-size: var(--text-base);
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.sc-assignment-footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.sc-assignment-hint {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
@media (max-width: 600px) {
  .sc-assignment-context {
    padding: 12px 16px;
  }
  .sc-assignment-footer {
    justify-content: flex-start;
  }
}
</style>

<style lang="scss">
// Dialog content is teleported to body; keep these rules local to this dialog.
.sc-artwork-dialog.sc-assignment-dialog {
  padding: 0;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: var(--radius-panel);
  background: var(--surface-panel);
  box-shadow: var(--studio-shadow);

  .el-dialog__header {
    padding: 20px 24px;
  }
  .el-dialog__body {
    padding: 0;
  }
  .el-dialog__footer {
    padding: 14px 24px;
    border-top: 1px solid var(--line);
  }
  @media (max-width: 600px) {
    .el-dialog__header {
      padding: 16px;
    }
    .el-dialog__footer {
      padding: 12px 16px;
    }
  }
}
</style>
