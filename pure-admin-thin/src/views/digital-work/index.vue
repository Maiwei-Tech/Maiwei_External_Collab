<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import DigitalWorkBadge from "@/layout/components/lay-sidebar/components/DigitalWorkBadge.vue";
import {
  getMeta,
  getDemands,
  getEntries,
  type Demand,
  type Entry,
  type Meta
} from "@/api/digital-work";
import InboxList from "./InboxList.vue";
import DepartmentOverview from "./DepartmentOverview.vue";
import TeamProgress from "./TeamProgress.vue";
import DeveloperProgress from "./DeveloperProgress.vue";
import CycleReport from "./CycleReport.vue";
import MonthlyPerformance from "./MonthlyPerformance.vue";
import RoiReport from "./RoiReport.vue";
import DemandDrawer from "./DemandDrawer.vue";
import SopDrawer from "./SopDrawer.vue";
import { statuses, formatTime, outcomes, today, errorText } from "./constants";

defineOptions({ name: "DigitalWorkIndex" });
const sopOpen = ref(false),
  unassigned = ref(false),
  pendingAssignment = ref(false);

const meta = ref<Meta | null>(null),
  tab = ref("inbox"),
  loading = ref(false),
  error = ref("");
const workManager = computed(() => meta.value?.workspace_role === "manager");
const recordMenuLabel = computed(
  () =>
    ({
      cycles: "周期统计",
      performance: "绩效统计",
      roi: "投入产出",
      communication: "沟通留档",
      time: "工时记录",
      feedback: "需求反馈"
    })[tab.value] || "统计与记录"
);
const isDemandTab = computed(() => ["inbox", "demands"].includes(tab.value));
const isRecordTab = computed(() =>
  ["communication", "time", "feedback"].includes(tab.value)
);
const isReportTab = computed(
  () =>
    ["cycles", "performance", "roi"].includes(tab.value) || isRecordTab.value
);
const route = useRoute();
const router = useRouter();
const query = ref(""),
  status = ref(""),
  mine = ref(false),
  month = ref(today().slice(0, 7)),
  page = ref(1),
  total = ref(0);
const demands = ref<Demand[]>([]),
  entries = ref<Entry[]>([]);
const drawer = ref(false),
  selectedId = ref<number | null>(null);
const teamRefresh = ref(0);
const developerView = ref("list");
let generation = 0;
async function load() {
  const request = ++generation;
  loading.value = true;
  error.value = "";
  try {
    const latestMeta = await getMeta();
    if (request !== generation) return;
    if (!latestMeta.can_access_workspace) {
      meta.value = null;
      await router.replace({
        path: "/digital-requests/index",
        query: { ...route.query, view: "list" }
      });
      return;
    }
    meta.value = latestMeta;
    if (
      ["overview", "team", "performance", "cycles", "roi"].includes(tab.value)
    ) {
      teamRefresh.value++;
    } else if (isDemandTab.value) {
      const result = await getDemands({
        q: query.value,
        status:
          tab.value === "demands" && pendingAssignment.value
            ? "submitted"
            : status.value,
        mine: tab.value === "demands" && mine.value,
        unassigned: unassigned.value,
        inbox: tab.value === "inbox",
        page: page.value
      });
      if (request !== generation) return;
      demands.value = result.items;
      total.value = result.total;
    } else {
      const result = await getEntries({
        kind: tab.value,
        month: month.value,
        page: page.value
      });
      if (request !== generation) return;
      entries.value = result.items;
      total.value = result.total;
    }
  } catch (e) {
    if (request === generation) error.value = errorText(e);
  } finally {
    if (request === generation) loading.value = false;
  }
}
function search() {
  page.value = 1;
  void load();
}
function changeTab() {
  if (tab.value === "inbox") {
    status.value = "";
    query.value = "";
    unassigned.value = false;
  }
  search();
}
function openDemand(id: number | null) {
  if (id === null) {
    void router.push("/digital-requests/index");
    return;
  }
  selectedId.value = id;
  drawer.value = true;
}
function openUtility(command: string) {
  if (command === "sop") sopOpen.value = true;
  if (command === "ai") void router.push("/digital-work/ai-scenarios");
  if (command === "requests") void router.push("/digital-requests/index");
}
function openLinkedDemand() {
  const id = Number(route.query.demand);
  if (meta.value && Number.isInteger(id) && id > 0) openDemand(id);
}
watch(() => route.query.demand, openLinkedDemand);
watch(
  () => route.query.view,
  value => {
    if (value === "inbox") {
      tab.value = "inbox";
      status.value = "";
      query.value = "";
      unassigned.value = false;
      search();
    }
  }
);
onMounted(async () => {
  if (route.query.view === "inbox") tab.value = "inbox";
  await load();
  openLinkedDemand();
});
</script>

<template>
  <div class="digital-page">
    <PageHeader
      title="数字化工作台"
      subtitle="受理需求、安排开发与跟进交付。"
      icon="ep/notebook"
    >
      <el-button class="studio-ghost" :loading="loading" @click="load"
        >刷新</el-button
      >
      <el-dropdown trigger="click" @command="openUtility">
        <el-button class="studio-ghost">
          更多<IconifyIconOffline icon="ph/caret-down" class="menu-caret" />
        </el-button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item command="requests"
              >提交数字化需求工具</el-dropdown-item
            >
            <el-dropdown-item command="ai">AI场景五步确认</el-dropdown-item>
            <el-dropdown-item command="sop" divided>流程 SOP</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
    </PageHeader>
    <div class="workspace-nav" aria-label="工作台导航">
      <el-tabs v-model="tab" @tab-change="changeTab">
        <el-tab-pane label="我的流程待办" name="inbox">
          <template #label> 我的流程待办<DigitalWorkBadge inline /> </template>
        </el-tab-pane>
        <el-tab-pane
          v-if="workManager || meta?.workspace_role === 'developer'"
          label="开发任务"
          name="team"
        />
        <el-tab-pane label="部门需求总览" name="overview" />
      </el-tabs>
      <el-dropdown
        v-if="workManager || meta?.can_view_cycles || meta?.can_view_roi"
        trigger="click"
        @command="
          value => {
            tab = value;
            search();
          }
        "
      >
        <el-button
          text
          :class="['records-trigger', { 'is-active': isReportTab }]"
        >
          {{ recordMenuLabel
          }}<IconifyIconOffline icon="ph/caret-down" class="menu-caret" />
        </el-button>
        <template #dropdown
          ><el-dropdown-menu>
            <el-dropdown-item v-if="meta?.can_view_cycles" command="cycles"
              >周期统计</el-dropdown-item
            >
            <el-dropdown-item v-if="workManager" command="performance"
              >绩效统计</el-dropdown-item
            >
            <el-dropdown-item v-if="meta?.can_view_roi" command="roi"
              >投入产出</el-dropdown-item
            >
            <el-dropdown-item v-if="workManager" command="communication" divided
              >沟通留档</el-dropdown-item
            >
            <el-dropdown-item v-if="workManager" command="time"
              >工时记录</el-dropdown-item
            >
            <el-dropdown-item v-if="workManager" command="feedback"
              >需求反馈</el-dropdown-item
            >
          </el-dropdown-menu></template
        >
      </el-dropdown>
    </div>
    <el-alert
      v-if="error && !isDemandTab && !isRecordTab"
      :title="error"
      type="error"
      :closable="false"
      show-icon
    />
    <DepartmentOverview
      v-if="tab === 'overview' && meta"
      :refresh-key="teamRefresh"
      :meta="meta"
      @handle="openDemand"
    />
    <div
      v-if="tab === 'team' && meta?.can_view_cycles"
      class="developer-view-switch"
    >
      <span>开发任务</span>
      <label class="view-control">
        <span>查看方式</span>
        <el-select v-model="developerView" aria-label="查看方式">
          <el-option label="需求列表" value="list" />
          <el-option label="按开发人" value="people" />
        </el-select>
      </label>
    </div>
    <DeveloperProgress
      v-if="
        tab === 'team' && meta?.can_view_cycles && developerView === 'people'
      "
      :refresh-key="teamRefresh"
      @handle="openDemand"
    />
    <SectionCard
      v-if="
        tab === 'team' &&
        meta &&
        (!meta.can_view_cycles || developerView === 'list')
      "
      class="development-panel"
      flush
    >
      <TeamProgress
        key="developer"
        :fixed-perspective="workManager ? undefined : 'developer'"
        :meta="meta!"
        :refresh-key="teamRefresh"
        @handle="openDemand"
      />
    </SectionCard>
    <CycleReport
      v-if="tab === 'cycles' && meta?.can_view_cycles"
      :refresh-key="teamRefresh"
      @handle="openDemand"
    />
    <KeepAlive>
      <MonthlyPerformance
        v-if="tab === 'performance' && meta?.can_manage"
        :refresh-key="teamRefresh"
      />
    </KeepAlive>
    <RoiReport
      v-if="tab === 'roi' && meta?.can_view_roi"
      :refresh-key="teamRefresh"
    />
    <SectionCard
      v-if="isDemandTab || isRecordTab"
      class="queue-panel"
      variant="strong"
      flush
      :title="
        isDemandTab
          ? tab === 'inbox'
            ? '待我处理'
            : '需求受理'
          : recordMenuLabel
      "
      :subtitle="isDemandTab ? '完成当前步骤后，任务自动流转。' : undefined"
    >
      <template #extra
        ><span class="result-count">{{
          loading ? "加载中…" : error ? "加载失败" : `共 ${total} 条`
        }}</span></template
      >
      <div class="toolbar">
        <template v-if="isDemandTab"
          ><el-input
            v-model="query"
            clearable
            placeholder="搜索需求名称"
            aria-label="搜索需求"
            @keyup.enter="search"
            @clear="search"
          /><el-select
            v-model="status"
            clearable
            placeholder="全部状态"
            aria-label="需求状态"
            @change="search"
            ><el-option
              v-for="(label, key) in statuses"
              :key="key"
              :value="key"
              :label="label" /></el-select
          ><el-checkbox
            v-if="tab === 'demands' && workManager"
            v-model="pendingAssignment"
            @change="search"
            >待分配</el-checkbox
          ><el-checkbox v-if="tab === 'demands'" v-model="mine" @change="search"
            >与我相关</el-checkbox
          ><el-checkbox v-model="unassigned" @change="search"
            >人员待确认</el-checkbox
          ><el-button @click="search">查询</el-button
          ><span v-if="tab === 'demands'" class="muted"
            >按提交时间 · 新到旧</span
          ></template
        >
        <template v-else
          ><el-date-picker
            v-model="month"
            type="month"
            value-format="YYYY-MM"
            :clearable="false"
            aria-label="记录月份"
            @change="search"
          /><span class="muted">{{
            tab === "time" ? "按工作日期归月" : "按记录日期归月"
          }}</span></template
        >
      </div>
      <el-alert
        v-if="error"
        :title="error"
        type="error"
        :closable="false"
        show-icon
        class="queue-error"
      />
      <div v-loading="loading" class="results" :inert="loading || !!error">
        <template v-if="isDemandTab">
          <InboxList
            v-if="demands.length && meta"
            :assignment="tab === 'demands'"
            :demands="demands"
            :meta="meta"
            @open="openDemand"
            @changed="load"
          />
          <EmptyState
            v-else-if="!loading && !error"
            size="compact"
            :title="tab === 'inbox' ? '当前没有交到你这里的任务' : '暂无需求'"
            :description="
              tab === 'inbox'
                ? '任务按受理、开发、需求人反馈自动流转；可在开发任务或部门总览查看进展。'
                : '提交需求后自动进入受理负责人的待分配。'
            "
            ><el-button @click="openDemand(null)"
              >打开需求工具</el-button
            ></EmptyState
          >
        </template>
        <template v-else>
          <el-table
            v-if="entries.length"
            :data="entries"
            row-key="id"
            class="studio-table"
          >
            <el-table-column label="关联需求" min-width="220"
              ><template #default="{ row }"
                ><el-button
                  link
                  class="title-link"
                  @click="openDemand(row.demand_id)"
                  >DW-{{ row.demand_id }} · {{ row.demand_title }}</el-button
                ></template
              ></el-table-column
            >
            <el-table-column prop="content" label="记录内容" min-width="300"
              ><template #default="{ row }"
                ><div class="record-text">{{ row.content }}</div>
                <a
                  v-if="row.link"
                  :href="row.link"
                  target="_blank"
                  rel="noopener noreferrer"
                  >关联资料</a
                ></template
              ></el-table-column
            >
            <el-table-column prop="author_name" label="记录人" width="110" />
            <el-table-column
              v-if="tab === 'time'"
              prop="work_date"
              label="工作日期"
              width="120"
            /><el-table-column
              v-if="tab === 'time'"
              label="实际工时"
              width="100"
              align="right"
              ><template #default="{ row }"
                >{{ (row.minutes / 60).toFixed(1) }} h</template
              ></el-table-column
            >
            <el-table-column
              v-if="tab === 'feedback'"
              label="反馈结果"
              min-width="150"
              ><template #default="{ row }"
                >{{ outcomes[row.outcome]
                }}<span v-if="row.rating">
                  · {{ row.rating }} / 5</span
                ></template
              ></el-table-column
            >
            <el-table-column label="记录时间" width="160"
              ><template #default="{ row }">{{
                formatTime(row.created_at)
              }}</template></el-table-column
            >
          </el-table>
          <EmptyState
            v-else-if="!loading && !error"
            size="compact"
            title="本月暂无记录"
            description="打开需求详情，追加沟通、工时或反馈记录。"
          />
        </template>
        <el-pagination
          v-if="total > 20"
          v-model:current-page="page"
          :total="total"
          :page-size="20"
          layout="total, prev, pager, next"
          @current-change="load"
        />
      </div>
    </SectionCard>
    <DemandDrawer
      v-if="meta"
      :id="selectedId"
      v-model:open="drawer"
      :meta="meta"
      @changed="load"
    />
    <SopDrawer v-model:open="sopOpen" />
  </div>
</template>

<style scoped lang="scss">
.developer-view-switch {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  padding: 4px 0 16px;
  color: var(--ink-strong);
  font-size: var(--text-base);
}
.view-control {
  display: flex;
  align-items: center;
  gap: 12px;
  color: var(--ink-muted);
  .el-select {
    width: 150px;
  }
}

.digital-page {
  min-width: 0;
  font: var(--text-base) var(--font-sans);
  line-height: 1.65;
  color: var(--ink-body);
}
.workspace-nav {
  display: flex;
  align-items: flex-start;
  gap: 16px;
  margin-bottom: 20px;
  border-bottom: 1px solid var(--line);
  .el-tabs {
    flex: 1;
    min-width: 0;
  }
  :deep(.el-tabs__header) {
    margin: 0;
  }
  :deep(.el-tabs__nav-wrap::after) {
    display: none;
  }
}
.records-trigger {
  color: var(--ink-muted);
  &.is-active {
    color: var(--brand-ink);
    background: var(--surface-sunken);
  }
}
.menu-caret {
  margin-left: 8px;
  font-size: var(--text-base);
}
.result-count {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  font-variant-numeric: tabular-nums;
}
.queue-panel {
  :deep(.psc-head) {
    padding: 20px 20px 0;
  }
  :deep(.psc-body) {
    padding-top: 16px;
  }
}
.queue-error {
  width: auto;
  margin: 0 20px 16px;
}
.toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  padding-inline: 20px;
  margin: 0 0 20px;
  .el-input {
    width: 260px;
    max-width: 100%;
  }
  .el-select {
    width: 160px;
  }
}
.results {
  min-height: 220px;
}
.muted {
  color: var(--ink-muted);
  font-size: var(--text-base);
  line-height: 1.7;
}
.title-link {
  white-space: normal;
  height: auto;
  text-align: left;
  font-size: var(--text-base);
  line-height: 1.6;
  color: var(--ink-strong);
  justify-content: flex-start;
}
.record-text {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  max-height: 130px;
  overflow: auto;
  line-height: 1.7;
}

a {
  color: var(--brand-600);
}
:deep(.el-table),
:deep(.el-button),
:deep(.el-input__inner),
:deep(.el-select__wrapper),
:deep(.el-checkbox__label),
:deep(.el-tabs__item) {
  font-size: var(--text-base);
}

:deep(.el-button:not(.is-link):not(.is-text)) {
  min-height: 36px;
}

.el-pagination {
  margin: 16px 20px 20px;
  overflow-x: auto;
}
@media (max-width: 600px) {
  .workspace-nav {
    flex-wrap: wrap;
    gap: 0;
    .el-tabs {
      flex-basis: 100%;
    }
    .el-dropdown {
      margin: 4px 0 8px auto;
    }
  }
  .queue-panel :deep(.psc-head) {
    padding: 16px 16px 0;
  }
  .toolbar {
    gap: 10px;
    padding-inline: 16px;
    .el-input {
      width: 100%;
    }
  }
}
</style>
