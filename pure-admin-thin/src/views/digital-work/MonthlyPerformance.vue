<script setup lang="ts">
import { computed, ref, watch } from "vue";
import {
  getMonthlyPerformance,
  type MonthlyPerformance
} from "@/api/digital-work";
import EmptyState from "@/components/portal/EmptyState.vue";
import PerformanceGuide from "./PerformanceGuide.vue";
import { today, errorText, statuses, formatTime } from "./constants";
const props = defineProps<{ refreshKey: number }>();
const month = ref(today().slice(0, 7));
const includeTrials = ref(false);
const data = ref<MonthlyPerformance | null>(null);
const loading = ref(false),
  error = ref("");
const view = ref("developers"),
  developer = ref<number | null>(null),
  department = ref("");
const detail = ref<"tasks" | "time" | "department" | "">("");
const page = ref(1);
const hours = (minutes: number, count: number) =>
  count ? (minutes / 60).toFixed(1) : "未登记";
const members = computed(
  () =>
    data.value?.developers.filter(
      r => !developer.value || r.id === developer.value
    ) ?? []
);
const depts = computed(
  () =>
    data.value?.departments.filter(
      r => !department.value || r.id === department.value
    ) ?? []
);
const taskRows = computed(
  () =>
    data.value?.tasks.filter(
      r => !developer.value || r.developer_id === developer.value
    ) ?? []
);
const timeRows = computed(
  () =>
    data.value?.time_records.filter(
      r => !developer.value || r.developer_id === developer.value
    ) ?? []
);
const deptRows = computed(
  () =>
    data.value?.department_tasks.filter(
      r => !department.value || r.department_id === department.value
    ) ?? []
);
const detailRows = computed(() =>
  detail.value === "tasks"
    ? taskRows.value
    : detail.value === "time"
      ? timeRows.value
      : deptRows.value
);
const detailTitle = computed(
  () =>
    `${month.value} · ${detail.value === "tasks" ? "开发任务明细" : detail.value === "time" ? "实际工时流水" : "部门需求明细"}`
);
const visible = computed({
  get: () => !!detail.value,
  set: (value: boolean) => {
    if (!value) detail.value = "";
  }
});
let generation = 0;
async function load() {
  const request = ++generation;
  loading.value = true;
  error.value = "";
  detail.value = "";
  try {
    const result = await getMonthlyPerformance(
      month.value,
      includeTrials.value
    );
    if (request === generation) {
      data.value = result;
      if (!result.developers.some(r => r.id === developer.value))
        developer.value = null;
      if (!result.departments.some(r => r.id === department.value))
        department.value = "";
    }
  } catch (e) {
    if (request === generation) {
      error.value = errorText(e);
      data.value = null;
    }
  } finally {
    if (request === generation) loading.value = false;
  }
}
function inspect(kind: "tasks" | "time" | "department", id: number | string) {
  if (kind === "department") department.value = String(id);
  else developer.value = Number(id);
  page.value = 1;
  detail.value = kind;
}
watch(() => props.refreshKey, load, { immediate: true });
</script>

<template>
  <section class="monthly-performance" aria-label="月度绩效统计">
    <div class="filters">
      <el-date-picker
        v-model="month"
        type="month"
        value-format="YYYY-MM"
        :clearable="false"
        aria-label="绩效月份"
        @change="load"
      />
      <el-radio-group v-model="view" aria-label="统计维度">
        <el-radio-button value="developers">开发任务与工时</el-radio-button>
        <el-radio-button value="departments">部门需求完成情况</el-radio-button>
      </el-radio-group>
      <el-select
        v-if="view === 'developers'"
        v-model="developer"
        clearable
        filterable
        placeholder="全部开发人"
        aria-label="绩效开发人"
      >
        <el-option
          v-for="r in data?.developers"
          :key="r.id"
          :value="r.id"
          :label="r.name"
        />
      </el-select>
      <el-select
        v-else
        v-model="department"
        clearable
        filterable
        placeholder="全部部门"
        aria-label="需求部门"
      >
        <el-option
          v-for="r in data?.departments"
          :key="r.id"
          :value="r.id"
          :label="r.name"
        />
      </el-select>
      <el-checkbox v-model="includeTrials" @change="load"
        >包含试运行</el-checkbox
      >
      <el-button @click="load">查询</el-button>
      <PerformanceGuide />
    </div>
    <el-alert
      v-if="error"
      :title="error"
      type="error"
      :closable="false"
      show-icon
    />
    <div v-loading="loading" :inert="loading || !!error">
      <p class="note">
        统计范围：{{
          data?.scope || "加载中"
        }}。月份按实际工作日期和节点发生时间归属；未登记工时不代表没有投入。
      </p>
      <template v-if="view === 'developers'">
        <p class="note">
          当月任务为有分配、开工、交付、验收或工时记录的去重需求。同一需求多人参与时分别计入各自任务，工时始终归登记人；未记录当月活动的存量任务可在看板池查看。
        </p>
        <el-table :data="members" row-key="id" aria-label="月度开发绩效">
          <el-table-column prop="name" label="开发人" min-width="120" />
          <el-table-column
            prop="tasks"
            label="当月任务"
            align="right"
            min-width="105"
          />
          <el-table-column
            prop="assigned"
            label="分配 / 调整"
            align="right"
            min-width="115"
          />
          <el-table-column
            prop="started"
            label="开工 / 返工"
            align="right"
            min-width="115"
          />
          <el-table-column
            prop="delivered"
            label="开发交付"
            align="right"
            min-width="105"
          />
          <el-table-column
            prop="completed"
            label="验收完成"
            align="right"
            min-width="105"
          />
          <el-table-column label="实际工时(h)" align="right" min-width="125"
            ><template #default="{ row }">{{
              hours(row.minutes, row.time_entries)
            }}</template></el-table-column
          >
          <el-table-column
            prop="unlogged"
            label="本月未登记工时任务"
            align="right"
            min-width="170"
          />
          <el-table-column label="查看依据" width="185" fixed="right"
            ><template #default="{ row }">
              <el-button link @click="inspect('tasks', row.id)"
                >任务明细</el-button
              >
              <el-button link @click="inspect('time', row.id)"
                >工时流水</el-button
              >
            </template></el-table-column
          >
          <template #empty
            ><EmptyState
              title="本月暂无开发活动记录"
              description="开发人记录节点或实际工时后，会自动汇总到对应月份。"
          /></template>
        </el-table>
      </template>
      <template v-else>
        <p class="note">
          完成率 = 本月提交且目前已验收的需求 ÷（本月提交 −
          已取消）。本月验收量包含往月提交需求。部门按需求人当前唯一所属部门统计，多部门及缺失归属单独列出，不重复计数。
        </p>
        <el-table :data="depts" row-key="id" aria-label="月度部门需求统计">
          <el-table-column prop="name" label="需求部门" min-width="165" />
          <el-table-column
            prop="submitted"
            label="本月提交"
            align="right"
            min-width="105"
          />
          <el-table-column
            prop="done"
            label="其中已验收"
            align="right"
            min-width="115"
          />
          <el-table-column
            prop="pending"
            label="其中未完成"
            align="right"
            min-width="115"
          />
          <el-table-column
            prop="cancelled"
            label="其中已取消"
            align="right"
            min-width="115"
          />
          <el-table-column
            label="提交需求当前完成率"
            align="right"
            min-width="185"
            ><template #default="{ row }">{{
              row.completion_rate === null
                ? "无有效需求"
                : `${row.completion_rate}%`
            }}</template></el-table-column
          >
          <el-table-column
            prop="accepted"
            label="本月验收（含往月）"
            align="right"
            min-width="175"
          />
          <el-table-column label="查看依据" width="115" fixed="right"
            ><template #default="{ row }"
              ><el-button link @click="inspect('department', row.id)"
                >需求明细</el-button
              ></template
            ></el-table-column
          >
          <template #empty
            ><EmptyState
              title="本月暂无部门需求记录"
              description="所选月份提交或验收的需求会自动汇总到这里。"
          /></template>
        </el-table>
      </template>
    </div>
    <el-drawer v-model="visible" :title="detailTitle" size="min(1100px, 100vw)">
      <p class="note">
        共
        {{ detailRows.length }}
        条。需求状态和进度为当前值；本月节点及工时以记录为准。
      </p>
      <el-table
        :data="detailRows.slice((page - 1) * 20, page * 20)"
        aria-label="绩效依据明细"
      >
        <el-table-column label="需求" min-width="250"
          ><template #default="{ row }"
            >DW-{{ row.demand_id || row.id }} · {{ row.title }}</template
          ></el-table-column
        >
        <template v-if="detail === 'time'">
          <el-table-column
            prop="developer_name"
            label="登记人"
            min-width="100"
          />
          <el-table-column prop="work_date" label="工作日期" width="120" />
          <el-table-column label="工时(h)" align="right" width="100"
            ><template #default="{ row }">{{
              (row.minutes / 60).toFixed(1)
            }}</template></el-table-column
          >
          <el-table-column prop="content" label="工作内容" min-width="240" />
        </template>
        <template v-else-if="detail === 'tasks'">
          <el-table-column
            prop="developer_name"
            label="开发人"
            min-width="100"
          />
          <el-table-column label="本月节点" min-width="200"
            ><template #default="{ row }">{{
              [
                row.assigned && "分配/调整",
                row.started && "开工",
                row.delivered && "交付",
                row.completed && "验收"
              ]
                .filter(Boolean)
                .join("、") || "工时记录"
            }}</template></el-table-column
          >
          <el-table-column label="当前状态" min-width="100"
            ><template #default="{ row }"
              >{{ statuses[row.status] }} · {{ row.progress }}%</template
            ></el-table-column
          >
          <el-table-column label="本月工时(h)" align="right" min-width="125"
            ><template #default="{ row }">{{
              hours(row.minutes, row.time_entries)
            }}</template></el-table-column
          >
        </template>
        <template v-else>
          <el-table-column
            prop="requester_name"
            label="需求人"
            min-width="100"
          />
          <el-table-column prop="owner_name" label="开发人" min-width="100" />
          <el-table-column label="统计归属" min-width="140"
            ><template #default="{ row }">{{
              [row.submitted && "本月提交", row.accepted && "本月验收"]
                .filter(Boolean)
                .join("、")
            }}</template></el-table-column
          >
          <el-table-column label="当前状态" min-width="100"
            ><template #default="{ row }">{{
              statuses[row.status]
            }}</template></el-table-column
          >
          <el-table-column label="验收时间" min-width="155"
            ><template #default="{ row }">{{
              formatTime(row.completed_at)
            }}</template></el-table-column
          >
        </template>
      </el-table>
      <el-pagination
        v-if="detailRows.length > 20"
        v-model:current-page="page"
        :page-size="20"
        :total="detailRows.length"
        layout="total, prev, pager, next"
      />
    </el-drawer>
  </section>
</template>

<style scoped lang="scss">
.monthly-performance {
  min-width: 0;
  font-size: var(--text-base);
  color: var(--ink-body);
}
.filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  margin: 16px 0;
}
.filters .el-select {
  width: 170px;
}
.note {
  color: var(--ink-muted);
  line-height: 1.7;
  margin: 12px 0;
}
.el-pagination {
  margin-top: 16px;
  overflow: auto;
}
:deep(.el-table),
:deep(.el-button),
:deep(.el-radio-button__inner) {
  font-size: var(--text-base);
}
</style>
