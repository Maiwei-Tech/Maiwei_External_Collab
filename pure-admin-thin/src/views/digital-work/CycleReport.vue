<script setup lang="ts">
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import { ref, watch } from "vue";
import { getCycleTimes, type CycleReport } from "@/api/digital-work";
import CycleTimeline from "./CycleTimeline.vue";
import { duration } from "./cycleTimes";
import { errorText, statuses } from "./constants";
const props = defineProps<{ refreshKey: number }>();
const emit = defineEmits<{ handle: [id: number] }>();
const month = ref("");
const page = ref(1);
const loading = ref(false);
const error = ref("");
const data = ref<CycleReport | null>(null);
let generation = 0;
async function load() {
  const request = ++generation;
  loading.value = true;
  error.value = "";
  try {
    const value = await getCycleTimes({
      month: month.value || "",
      page: page.value
    });
    if (request === generation) data.value = value;
  } catch (e) {
    if (request === generation) error.value = errorText(e);
  } finally {
    if (request === generation) loading.value = false;
  }
}
watch(() => props.refreshKey, load, { immediate: true });
</script>
<template>
  <section v-loading="loading" class="cycle-report">
    <div class="cycle-toolbar">
      <span class="scope-label">需求提交月份</span>
      <el-date-picker
        v-model="month"
        type="month"
        value-format="YYYY-MM"
        clearable
        placeholder="全部月份"
        @change="
          page = 1;
          load();
        "
      />
      <el-button @click="load">刷新</el-button>
      <el-popover trigger="click" width="340">
        <template #reference><el-button text>统计口径</el-button></template>
        <p>
          按自然经过时间统计，包含夜间和周末，与实际工时分开。返工各轮累计，需求补充单列。
        </p>
        <p>
          平均值仅统计已完成且记录完整的需求。缺失历史节点不补造，不纳入平均。
        </p>
        <p>
          需求人与开发人为同一人时，本人验收仍计入完整闭环和总周期，但不纳入团队“交付至反馈”平均耗时。
        </p>
      </el-popover>
    </div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <template v-else-if="data">
      <MetricGrid>
        <MetricCard
          label="需求总量"
          :value="data.total"
          unit="条"
          caption="所选提交月份"
        />
        <MetricCard
          label="平均完成周期"
          :value="duration(data.summary.average_total_seconds)"
          tone="brand"
          caption="从提交到反馈完成"
        />
        <MetricCard
          label="完整闭环样本"
          :value="data.summary.completed_samples"
          unit="条"
          caption="纳入平均周期"
        />
        <MetricCard
          label="历史记录不完整"
          :value="data.summary.incomplete_records"
          unit="条"
          caption="保留已知时间，不纳入平均"
        />
      </MetricGrid>
      <div class="phase-panel">
        <div class="section-title">
          各阶段平均耗时<span>完整闭环样本 · 自然耗时</span>
        </div>
        <div class="phase-grid">
          <div
            v-for="(label, key) in data.phases"
            :key="key"
            class="phase-item"
          >
            <span>{{ label }}</span
            ><strong>{{ duration(data.summary.average_seconds[key]) }}</strong>
            <small>{{ data.summary.phase_samples[key] }} 个样本</small>
          </div>
        </div>
      </div>
      <div class="result-panel">
        <div class="section-title">
          需求周期明细<span>展开行查看各阶段耗时</span>
        </div>
        <EmptyState
          v-if="!data.total"
          icon="ri/time-line"
          title="暂无需求周期记录"
          description="请尝试其他提交月份。"
        />
        <el-table v-else :data="data.items" row-key="id">
          <el-table-column type="expand" width="42"
            ><template #default="{ row }">
              <CycleTimeline
                :cycle="row.cycle_times"
                :status="row.status"
              /> </template
          ></el-table-column>
          <el-table-column label="需求" min-width="300"
            ><template #default="{ row }">
              <button class="demand-link" @click="emit('handle', row.id)">
                {{ row.title }}
              </button>
              <div class="demand-code">DW-{{ row.id }}</div>
            </template></el-table-column
          >
          <el-table-column label="状态" width="140"
            ><template #default="{ row }">
              <el-tag
                effect="light"
                :type="
                  row.status === 'done'
                    ? 'success'
                    : row.status === 'cancelled'
                      ? 'info'
                      : 'primary'
                "
                >{{ statuses[row.status] }}</el-tag
              >
            </template></el-table-column
          >
          <el-table-column label="当前阶段" min-width="210"
            ><template #default="{ row }">
              {{
                row.cycle_times.current_phase
                  ? data.phases[row.cycle_times.current_phase]
                  : ["done", "cancelled"].includes(row.status)
                    ? "流程已结束"
                    : "节点记录不完整"
              }}
            </template></el-table-column
          >
          <el-table-column label="本阶段已耗时" min-width="150" align="right"
            ><template #default="{ row }"
              ><span class="time-value">{{
                duration(row.cycle_times.current_seconds)
              }}</span></template
            ></el-table-column
          >
          <el-table-column label="总周期 / 已经过" min-width="170" align="right"
            ><template #default="{ row }"
              ><strong class="time-value">{{
                duration(row.cycle_times.total_seconds)
              }}</strong>
              <div v-if="!row.cycle_times.complete" class="record-note">
                记录不完整
              </div></template
            ></el-table-column
          >
        </el-table>
      </div>
      <el-pagination
        v-if="data.total > 20"
        v-model:current-page="page"
        :total="data.total"
        :page-size="20"
        layout="total, prev, pager, next"
        @current-change="load"
      />
    </template>
  </section>
</template>
<style scoped>
.cycle-report {
  display: grid;
  gap: 20px;
  padding-top: 16px;
  min-width: 0;
  font-size: var(--text-md);
}
.cycle-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}
.scope-label,
.section-title {
  color: var(--ink-strong);
  font-weight: 600;
}
.phase-panel,
.result-panel {
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  overflow: hidden;
  min-width: 0;
}
.section-title {
  padding: 16px 20px;
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 12px;
}
.section-title span,
.phase-item > span,
.record-note,
.demand-code {
  color: var(--ink-muted);
  font-weight: 400;
}
.phase-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 20px;
  padding: 4px 20px 20px;
}
.phase-item {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.phase-item strong {
  color: var(--ink-strong);
  font-size: var(--text-lg);
  font-variant-numeric: tabular-nums;
}
.phase-item small {
  color: var(--ink-muted);
  font-size: var(--text-base);
}

.record-note {
  margin: 8px 0;
  font-size: var(--text-base);
}
.demand-link {
  appearance: none;
  background: transparent;
  border: 0;
  padding: 0;
  margin: 0;
  box-shadow: none;
  font: inherit;
  text-align: left;
  color: var(--ink-strong);
  font-weight: 600;
  line-height: 1.6;
  white-space: normal;
  overflow-wrap: anywhere;
  cursor: pointer;
}
.demand-link:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 3px;
  border-radius: var(--radius-sm);
}
.demand-link:hover {
  color: var(--brand-600);
}
.demand-code {
  margin-top: 4px;
  font-family: var(--font-mono);
  font-size: var(--text-base);
}
.time-value {
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
:deep(.el-table .cell) {
  padding-top: 10px;
  padding-bottom: 10px;
  font-size: var(--text-md);
}
:deep(.pm-label),
:deep(.pm-caption) {
  font-size: var(--text-base);
}
@media (max-width: 900px) {
  .phase-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
