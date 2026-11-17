<script setup lang="ts">
import { computed, ref, watch } from "vue";
import {
  getTeamProgress,
  getProgressSummary,
  type ProgressSummary,
  getTeamProgressDetail,
  getWorkload,
  type Workload,
  type Meta,
  type TeamDemand
} from "@/api/digital-work";
import EmptyState from "@/components/portal/EmptyState.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import WorkflowTrail from "./WorkflowTrail.vue";
import MeetingLink from "./MeetingLink.vue";
import { formatTime, errorText } from "./constants";
const props = defineProps<{
  refreshKey: number;
  meta: Meta;
  fixedPerspective?: "developer" | "requester" | "all";
}>();
const emit = defineEmits<{ handle: [id: number] }>();
const appliedQuery = ref("");
const perspective = ref(props.fixedPerspective || "developer");
const requesterMine = computed(() => perspective.value === "requester");
const workspaceView = computed(() => props.meta.workspace_role !== "requester");
const summary = ref<ProgressSummary | null>(null);
const weekEnd = ref("");
const historyOpen = ref<string[]>([]);
function changePerspective() {
  owner.value = null;
  status.value = "";
  query.value = "";
  overdue.value = false;
  search();
}
function selectStatus(value: string) {
  status.value = value;
  search();
}
const workload = ref<Workload[]>([]);
const workloadError = ref("");
const rows = ref<TeamDemand[]>([]);
const page = ref(1);
const status = ref("");
const laneLabels: Record<string, string> = {
  submitted: "待分配",
  planned: "未开始",
  developing: "开发中",
  acceptance: "已交付 · 待测试验收",
  done: "已验收完成",
  returned: "退回 / 返工",
  cancelled: "已取消"
};
const developers = ref<{ id: number; name: string; count: number }[]>([]);
const owner = ref<number | null>(null),
  query = ref(""),
  overdue = ref(false);
const ownerOptions = computed(() => {
  const options = [...developers.value];
  if (owner.value !== null && !options.some(p => p.id === owner.value)) {
    options.push({
      id: owner.value,
      name: props.meta.people.find(p => p.id === owner.value)?.name || "待分配",
      count: 0
    });
  }
  return options;
});
const total = ref(0),
  loading = ref(false),
  error = ref("");
const open = ref(false),
  detail = ref<TeamDemand | null>(null),
  detailError = ref(""),
  detailLoading = ref(false);
let requestId = 0,
  detailId = 0;
async function load() {
  const request = ++requestId;
  loading.value = true;
  error.value = "";
  try {
    const ownerId =
      perspective.value === "developer"
        ? props.meta.user_id
        : (owner.value ?? undefined);
    const [result, stats] = await Promise.all([
      getTeamProgress({
        owner_id: ownerId,
        requester_mine: requesterMine.value,
        q: appliedQuery.value,
        status: status.value,
        overdue: overdue.value,
        include_closed: true,
        page: page.value,
        page_size: 20
      }),
      getProgressSummary({
        owner_id: ownerId,
        requester_mine: requesterMine.value,
        week_end: weekEnd.value || undefined
      })
    ]);
    if (request !== requestId) return;
    summary.value = stats;
    developers.value = result.developers;
    total.value = result.total;
    rows.value = result.items;
    if (props.meta.workspace_role === "manager") {
      try {
        const members = await getWorkload();
        if (request === requestId) {
          workload.value = members;
          workloadError.value = "";
        }
      } catch (e) {
        if (request === requestId) {
          workload.value = [];
          workloadError.value = errorText(e);
        }
      }
    }
  } catch (e) {
    if (request === requestId) error.value = errorText(e);
  } finally {
    if (request === requestId) loading.value = false;
  }
}
function search() {
  appliedQuery.value = query.value;
  page.value = 1;
  void load();
}
function selectOwner(id: number | null) {
  perspective.value = props.fixedPerspective || "all";
  owner.value = id;
  status.value = "";
  search();
}
async function inspect(id: number) {
  const request = ++detailId;
  open.value = true;
  detail.value = null;
  detailError.value = "";
  detailLoading.value = true;
  try {
    const result = await getTeamProgressDetail(id);
    if (request === detailId) detail.value = result;
  } catch (e) {
    if (request === detailId) detailError.value = errorText(e);
  } finally {
    if (request === detailId) detailLoading.value = false;
  }
}
watch(() => props.refreshKey, search, { immediate: true });
</script>

<template>
  <section
    class="team-progress"
    :class="{ 'is-workspace': workspaceView }"
    :aria-label="requesterMine ? '我的需求进度' : '团队开发进度'"
  >
    <p v-if="!workspaceView" class="intro">
      {{
        requesterMine
          ? "按需求人归属展示，包含他人代录给我的需求；在这里跟踪交付、开始测试并反馈问题。"
          : "先看未开始和开发中的任务；完成开发后提交测试，需求人验收通过才算需求完成。"
      }}
    </p>
    <div class="filters">
      <el-select
        v-if="!fixedPerspective"
        v-model="perspective"
        aria-label="需求范围"
        @change="changePerspective"
      >
        <el-option label="我参与开发" value="developer" />
        <el-option label="我提交的需求" value="requester" />
        <el-option label="全部需求" value="all" />
      </el-select>
      <el-select
        v-if="perspective !== 'developer'"
        v-model="owner"
        clearable
        filterable
        placeholder="全部开发人"
        aria-label="开发人筛选"
        @change="search"
        @clear="selectOwner(null)"
      >
        <el-option
          v-for="person in ownerOptions"
          :key="person.id"
          :label="person.name"
          :value="person.id"
        />
      </el-select>
      <el-input
        v-model="query"
        clearable
        :placeholder="requesterMine ? '搜索我的需求' : '搜索团队需求'"
        @keyup.enter="search"
        @clear="search"
      />
      <el-checkbox v-model="overdue" @change="search">仅看逾期</el-checkbox>
      <el-button @click="search">查询</el-button>
    </div>
    <el-alert
      v-if="error"
      :title="error"
      type="error"
      :closable="false"
      show-icon
    />
    <div v-loading="loading" :inert="loading || !!error" class="team-body">
      <template v-if="summary">
        <div class="status-filters" aria-label="历史任务状态">
          <button
            type="button"
            :class="{ active: status === '' }"
            :aria-pressed="status === ''"
            @click="selectStatus('')"
          >
            全部 <span>{{ summary.total }}</span>
          </button>
          <button
            v-for="(label, key) in laneLabels"
            :key="key"
            type="button"
            :class="{ active: status === key }"
            :aria-pressed="status === key"
            @click="selectStatus(key)"
          >
            {{ label }} <span>{{ summary.counts[key] || 0 }}</span>
          </button>
        </div>
        <p v-if="!workspaceView" class="intro">
          尚未验收完成
          {{ summary.unfinished }}
          条（含待分配、未开始、开发中、待验收和返工，不含取消）。状态数量按当前视角及开发人统计全部历史，不受关键词、状态及逾期筛选影响。
        </p>
        <div v-else class="result-summary">
          <span
            >尚未验收完成 <strong>{{ summary.unfinished }}</strong> 条 ·
            当前筛选 {{ total }} 条</span
          >
          <el-popover placement="bottom-end" :width="340" trigger="click">
            <template #reference><el-button text>统计口径</el-button></template>
            <p class="intro">
              未完成数量含待分配、未开始、开发中、待验收和返工，不含取消。状态数量按当前视角及开发人统计全部历史，不受关键词、状态及逾期筛选影响。
            </p>
          </el-popover>
        </div>
      </template>
      <p v-if="!workspaceView" class="intro">
        当前筛选共 {{ total }} 条 · 开发进度由开发人更新，验收通过后才归档
      </p>

      <p v-if="requesterMine" class="intro">
        当前仅显示我提交的需求（含代录）。开发交付后即可测试；进入“处理 /
        记录节点”开始测试并反馈，通过后归档，有问题选择返工。归档后可创建关联问题跟进。
      </p>
      <el-table
        :data="rows"
        row-key="id"
        aria-label="需求进度列表"
        class="studio-table progress-table"
      >
        <el-table-column label="需求" :min-width="workspaceView ? 290 : 260">
          <template #default="{ row }">
            <el-button link class="task-title" @click="inspect(row.id)">{{
              row.title
            }}</el-button>
            <div class="task-code">DW-{{ row.id }}</div>
            <div v-if="workspaceView" class="task-people">
              <span
                ><span class="field-label">需求人</span
                >{{ row.requester_name }}</span
              >
              <span
                ><span class="field-label">开发人</span>{{ row.owner_name
                }}{{
                  row.development_mode === "multiple" ? "（主）" : ""
                }}</span
              >
              <span v-if="row.development_mode === 'multiple'"
                >多人开发 · {{ row.developers.length }} 人</span
              >
            </div>
          </template>
        </el-table-column>
        <el-table-column
          v-if="!requesterMine && !workspaceView"
          prop="requester_name"
          label="需求人"
          width="100"
        />
        <el-table-column v-if="!workspaceView" label="开发人员" min-width="150">
          <template #default="{ row }">
            <span
              >{{ row.owner_name
              }}{{ row.development_mode === "multiple" ? "（主）" : "" }}</span
            >
            <div v-if="row.development_mode === 'multiple'">
              多人开发 · {{ row.developers.length }} 人
            </div>
          </template>
        </el-table-column>
        <el-table-column
          :label="workspaceView ? '当前节点 / 进度' : '状态 / 当前处理人'"
          :min-width="workspaceView ? 230 : 155"
        >
          <template #default="{ row }"
            ><StatusBadge
              :tone="
                row.status === 'done'
                  ? 'success'
                  : row.status === 'developing'
                    ? 'neutral'
                    : ['acceptance', 'returned'].includes(row.status)
                      ? 'warning'
                      : 'neutral'
              "
              >{{ laneLabels[row.status] }}</StatusBadge
            >
            <div
              v-if="!['done', 'cancelled'].includes(row.status)"
              class="intro"
            >
              {{ row.task_stage }} · {{ row.current_handler_name }}
            </div>
            <el-progress
              v-if="workspaceView"
              :percentage="row.progress"
              :stroke-width="4"
              color="var(--ink-muted)"
            />
          </template>
        </el-table-column>
        <el-table-column
          :label="workspaceView ? '时间安排' : '计划完成'"
          :width="workspaceView ? 180 : 125"
        >
          <template #default="{ row }"
            ><div v-if="workspaceView" class="field-label">计划完成</div>
            <span :class="{ late: row.overdue }"
              >{{ row.due_date || "未排期"
              }}{{ row.overdue ? " · 逾期" : "" }}</span
            >
            <details v-if="workspaceView" class="node-times">
              <summary>查看时间节点</summary>
              <dl>
                <dt>开发交付 / 可测试</dt>
                <dd>
                  {{
                    row.delivered_at
                      ? formatTime(row.delivered_at)
                      : "未记录时间"
                  }}
                </dd>
                <dt>开始测试</dt>
                <dd>
                  {{
                    row.testing_started_at
                      ? formatTime(row.testing_started_at)
                      : "未记录时间"
                  }}
                </dd>
                <dt>验收完成</dt>
                <dd>{{ formatTime(row.completed_at) }}</dd>
              </dl>
            </details>
          </template>
        </el-table-column>
        <el-table-column
          label="操作"
          :width="workspaceView ? 160 : 180"
          fixed="right"
        >
          <template #default="{ row }">
            <div class="row-actions">
              <el-button
                v-if="row.can_handle"
                link
                @click="emit('handle', row.id)"
                >{{
                  ["done", "cancelled"].includes(row.status)
                    ? "查看记录"
                    : "处理 / 记录节点"
                }}</el-button
              >
              <el-button v-else link @click="inspect(row.id)"
                >查看节点</el-button
              >
              <MeetingLink
                :demand="row"
                :user-id="meta.user_id"
                :manager="meta.workspace_role === 'manager'"
              />
            </div>
          </template>
        </el-table-column>
        <template #empty
          ><EmptyState
            size="compact"
            title="暂无符合筛选条件的需求"
            description="可调整顶部筛选条件后查询。"
        /></template>
      </el-table>
      <el-pagination
        v-if="total > 20"
        v-model:current-page="page"
        :total="total"
        :page-size="20"
        layout="total, prev, pager, next"
        :pager-count="5"
        @current-change="load"
      />
      <el-collapse v-if="summary" v-model="historyOpen">
        <el-collapse-item
          title="历史任务统计 / 每周完成需求数量"
          name="history"
        >
          <div class="filters">
            <span>查看截至该日期所在周的近 12 周</span>
            <el-date-picker
              v-model="weekEnd"
              type="date"
              value-format="YYYY-MM-DD"
              placeholder="默认本周"
              aria-label="周统计截止日期"
              @change="search"
            />
          </div>
          <p class="intro">
            按当前需求归属统计，含流程测试任务；周一至周日，同一需求同周重复交付只计一次，跨周返工交付各计一次。缺失交付时间
            {{ summary.missing_dates.delivered }} 条、验收时间
            {{ summary.missing_dates.completed }} 条未计入周统计。
          </p>
          <el-table
            :data="summary.weeks"
            max-height="230"
            aria-label="每周需求完成统计"
          >
            <el-table-column label="周期间" min-width="230"
              ><template #default="{ row }"
                >{{ row.start }} ～ {{ row.end }}</template
              ></el-table-column
            >
            <el-table-column
              prop="delivered"
              label="开发完成 / 提交测试（条）"
              min-width="190"
              align="right"
            />
            <el-table-column
              prop="completed"
              label="运营验收完成（条）"
              min-width="180"
              align="right"
            />
          </el-table>
        </el-collapse-item>
      </el-collapse>
      <el-collapse v-if="meta.workspace_role === 'manager'">
        <el-collapse-item
          title="成员任务量与工时汇总（全部历史，不受看板筛选影响）"
          name="workload"
        >
          <el-alert
            v-if="workloadError"
            :title="workloadError"
            type="error"
            :closable="false"
          />
          <p class="intro">
            需求数量按主负责人归属，含完成和取消；工时按实际登记人累计。未登记不代表没有投入。点击成员查看需求明细。
          </p>
          <el-table
            :data="workload"
            @row-click="
              (person: Workload) => {
                selectOwner(person.id);
              }
            "
          >
            <el-table-column prop="name" label="开发人" min-width="120" />
            <el-table-column prop="total" label="主负责需求" width="100" />
            <el-table-column prop="planned" label="待开发" width="90" />
            <el-table-column prop="developing" label="开发中" width="90" />
            <el-table-column prop="acceptance" label="待测试验收" width="110" />
            <el-table-column prop="returned" label="退回/返工" width="100" />
            <el-table-column prop="done" label="已完成" width="90" />
            <el-table-column prop="overdue" label="逾期" width="80" />
            <el-table-column label="预计工时(h)" width="120"
              ><template #default="{ row }">{{
                row.estimated_hours.toFixed(1)
              }}</template></el-table-column
            >
            <el-table-column label="已登记工时(h)" width="140"
              ><template #default="{ row }">{{
                row.time_entries ? (row.minutes / 60).toFixed(1) : "未登记"
              }}</template></el-table-column
            >
          </el-table>
        </el-collapse-item>
      </el-collapse>
    </div>
    <el-drawer
      v-model="open"
      :title="detail ? `进展 DW-${detail.id} · ${detail.title}` : '需求进展'"
      size="min(820px, 100vw)"
      class="studio-drawer"
      append-to-body
    >
      <div v-loading="detailLoading">
        <el-alert
          v-if="detailError"
          :title="detailError"
          type="error"
          :closable="false"
        />
        <template v-if="detail">
          <el-button
            v-if="detail.can_handle"
            @click="
              open = false;
              emit('handle', detail.id);
            "
            >处理需求 / 记录节点</el-button
          >
          <WorkflowTrail :demand="detail" />
          <p>
            开发人：{{ detail.owner_name }} · 进度 {{ detail.progress }}% ·
            计划完成：<span :class="{ late: detail.overdue }"
              >{{ detail.due_date || "未排期"
              }}{{ detail.overdue ? " · 已逾期" : "" }}</span
            >
          </p>
          <h3>需求说明</h3>
          <p class="record">{{ detail.description }}</p>
          <h3>验收标准</h3>
          <p class="record">{{ detail.acceptance || "尚未补充" }}</p>
          <h3>对接记录</h3>
          <article
            v-for="entry in detail.communication"
            :key="entry.id"
            class="communication"
          >
            <strong>{{ entry.author_name }}</strong> ·
            {{ formatTime(entry.created_at) }}
            <p class="record">{{ entry.content }}</p>
            <a
              v-if="entry.link"
              :href="entry.link"
              target="_blank"
              rel="noopener noreferrer"
              >查看关联资料</a
            >
          </article>
          <EmptyState
            v-if="!detail.communication?.length"
            title="暂无对接记录"
            description="后续沟通结论将在此留档。"
          />
        </template>
      </div>
    </el-drawer>
  </section>
</template>

<style scoped lang="scss">
.team-progress {
  min-width: 0;
  font-size: var(--text-base);
  color: var(--ink-body);
}
.is-workspace {
  .filters {
    padding: 20px 20px 0;
  }
  .status-filters {
    padding: 10px 20px;
    border-top: 0;
  }
  .el-collapse {
    margin: 0 20px;
  }
  .el-collapse:last-child {
    margin-bottom: 16px;
  }
  :deep(.el-table__cell) {
    padding: 16px 0;
    vertical-align: top;
  }
  :deep(.el-table__cell .cell) {
    padding-inline: 20px;
  }
  :deep(.el-progress__text) {
    min-width: 34px;
    color: var(--ink-muted);
    font-size: var(--text-reading) !important;
  }
  .task-title {
    font-size: var(--text-md) !important;
    font-weight: 600;
  }
}
.result-summary {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  padding: 10px 20px;
  color: var(--ink-muted);
  font-size: var(--text-reading);
  strong {
    color: var(--ink-strong);
  }
}
.task-code {
  margin-top: 4px;
  color: var(--ink-muted);
  font: var(--text-sm) var(--font-mono);
}
.task-people {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 16px;
  margin-top: 8px;
  font-size: var(--text-reading);
  line-height: 1.7;
}
.field-label {
  color: var(--ink-muted);
  margin-right: 6px;
}
.row-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  gap: 8px;
  :deep(.el-button) {
    margin-left: 0;
    color: var(--ink-muted);
  }
}
.is-workspace .row-actions {
  flex-direction: column;
}
.node-times {
  margin-top: 10px;
  font-size: var(--text-reading);
  color: var(--ink-muted);
  summary {
    cursor: pointer;
  }
  dl {
    margin: 10px 0 0;
  }
  dt {
    margin-top: 8px;
  }
  dd {
    margin: 0;
    color: var(--ink-body);
  }
}
.intro {
  color: var(--ink-muted);
  line-height: 1.7;
  margin: 8px 0 14px;
}
.status-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding: 12px 0;
  border-top: 1px solid var(--line);
  border-bottom: 1px solid var(--line);
}
.status-filters button {
  appearance: none;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-height: 36px;
  padding: 6px 12px;
  border: 0;
  border-radius: var(--radius-md);
  background: transparent;
  color: var(--ink-muted);
  font: inherit;
  cursor: pointer;
}
.status-filters button:hover {
  background: var(--surface-sunken);
}
.status-filters button.active {
  background: color-mix(in srgb, var(--brand-600) 10%, transparent);
  color: var(--brand-600);
  font-weight: 600;
}
.status-filters button:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 2px;
}
.status-filters button span {
  font-variant-numeric: tabular-nums;
}
.filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
}
.filters .el-input {
  width: min(280px, 100%);
}
.filters .el-select {
  width: 170px;
}
.task-title {
  white-space: normal;
  text-align: left;
  height: auto;
  line-height: 1.6;
  justify-content: flex-start;
  color: var(--ink-strong);
}
.late {
  color: var(--danger-ink);
}
h3 {
  font-size: var(--text-base);
  margin-top: 24px;
}
.record {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  line-height: 1.7;
}
.communication {
  padding: 14px 0;
  border-bottom: 1px solid var(--line);
}
a {
  color: var(--brand-600);
}
.el-pagination {
  margin: 16px 20px;
  overflow: auto;
}
:deep(.el-button),
:deep(.el-table),
:deep(.el-input__inner),
:deep(.el-progress__text) {
  font-size: var(--text-base) !important;
}
:deep(.el-table__empty-text) {
  width: 100%;
  line-height: normal;
}
@media (max-width: 600px) {
  .is-workspace .filters {
    padding-inline: 16px;
    gap: 10px;
    .el-input {
      width: 100%;
    }
  }
}
</style>
