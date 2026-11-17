<script setup lang="ts">
import {
  computed,
  onActivated,
  onBeforeUnmount,
  onDeactivated,
  onMounted,
  reactive,
  ref
} from "vue";
import { useRoute } from "vue-router";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import {
  getWeeklyMeta,
  getWeeklyReport,
  getWeeklyReports,
  type WeeklyMeta,
  type WeeklyReport
} from "@/api/listing-weekly";
import ReportDetail from "./ReportDetail.vue";
import SettingsDrawer from "./SettingsDrawer.vue";
import TestRunDrawer from "./TestRunDrawer.vue";
import { formatTime, messageOf, statusNames, tone } from "./format";

defineOptions({ name: "ListingWeekly" });
const route = useRoute();
const meta = ref<WeeklyMeta>({
  admin: false,
  default_week: "",
  weeks: [],
  shops: []
});
const filters = reactive({ week_start: "", shop: "", page: 1 });
const rows = ref<WeeklyReport[]>([]);
const total = ref(0);
const loading = ref(false);
const error = ref("");
const detail = ref<WeeklyReport>();
const detailId = ref<number>();
const detailLoading = ref(false);
const detailError = ref("");
const settingsVisible = ref(false);
const testVisible = ref(false);
const table = ref<{
  toggleRowExpansion: (row: WeeklyReport, expanded: boolean) => void;
}>();
const groupedShops = computed(() =>
  Object.entries(
    meta.value.shops.reduce(
      (groups, item) => {
        (groups[item.person] ||= []).push(item.shop);
        return groups;
      },
      {} as Record<string, string[]>
    )
  )
);
const selectedWeek = computed(() =>
  meta.value.weeks.find(w => w.week_start === filters.week_start)
);
let listSequence = 0;
let detailSequence = 0;
let timer: ReturnType<typeof setTimeout>;
let active = true;
let initialized = false;
function closeDetail() {
  ++detailSequence;
  detailId.value = undefined;
  detail.value = undefined;
  detailError.value = "";
  detailLoading.value = false;
}
async function loadDetail(id: number) {
  const seq = ++detailSequence;
  detailLoading.value = true;
  try {
    const data = await getWeeklyReport(id);
    if (active && seq === detailSequence) {
      detail.value = data;
      detailError.value = "";
    }
  } catch (e) {
    if (seq === detailSequence) {
      detail.value = undefined;
      detailError.value = messageOf(e);
    }
  } finally {
    if (seq === detailSequence) detailLoading.value = false;
  }
}
async function expand(row: WeeklyReport, expanded: WeeklyReport[]) {
  if (!expanded.some(item => item.id === row.id)) {
    if (detailId.value === row.id) closeDetail();
    return;
  }
  detail.value = undefined;
  detailId.value = row.id;
  await loadDetail(row.id);
}
async function loadList(silent = false) {
  const seq = ++listSequence;
  if (!silent) loading.value = true;
  try {
    const data = await getWeeklyReports({
      week_start: filters.week_start || undefined,
      shop: filters.shop || undefined,
      page: filters.page
    });
    if (!active || seq !== listSequence) return;
    rows.value = data.items;
    total.value = data.total;
    error.value = "";
    if (detailId.value && !rows.value.some(r => r.id === detailId.value))
      closeDetail();
  } catch (e) {
    if (active && seq === listSequence) {
      error.value = messageOf(e);
      rows.value = [];
      total.value = 0;
      closeDetail();
    }
  } finally {
    if (seq === listSequence) loading.value = false;
  }
}
async function search() {
  filters.page = 1;
  closeDetail();
  await loadList();
}
async function init() {
  loading.value = true;
  try {
    const data = await getWeeklyMeta();
    if (!active) return;
    meta.value = data;
    filters.week_start = data.weeks.some(w => w.week_start === route.query.week)
      ? String(route.query.week)
      : data.default_week;
    filters.shop = data.shops.some(s => s.shop === route.query.shop)
      ? String(route.query.shop)
      : "";
    await loadList();
    initialized = true;
  } catch (e) {
    if (active) error.value = messageOf(e);
  } finally {
    loading.value = false;
  }
}
function schedule() {
  clearTimeout(timer);
  if (!active) return;
  timer = setTimeout(async () => {
    if (active && !document.hidden && initialized && !loading.value) {
      await loadList(true);
      if (detailId.value) await loadDetail(detailId.value);
    }
    schedule();
  }, 15000);
}
onMounted(async () => {
  await init();
  schedule();
});
onActivated(() => {
  active = true;
  if (initialized) {
    loadList();
    schedule();
  }
});
function pause() {
  active = false;
  ++listSequence;
  ++detailSequence;
  clearTimeout(timer);
  settingsVisible.value = false;
  testVisible.value = false;
}
onDeactivated(pause);
onBeforeUnmount(pause);
</script>
<template>
  <div class="weekly-page">
    <PageHeader
      title="每周 Listing 异常监控"
      icon="ri/file-list-3-line"
      subtitle="上一自然周对比再上一周 · 周二上午发送"
    >
      <el-button
        v-if="meta.admin"
        class="studio-ghost"
        @click="settingsVisible = true"
        >任务配置</el-button
      >
      <el-button
        v-if="meta.admin"
        class="studio-primary"
        @click="testVisible = true"
        >单店试跑</el-button
      >
    </PageHeader>
    <NoticeBar
      tone="info"
      title="数据齐后再发，每周只提醒一次"
      description="每位运营的店铺合并为一张翻页卡片。整店数据未齐先等待；个别 ASIN 缺数单独标明，不影响其他正常分析。"
    />
    <NoticeBar v-if="error" tone="danger" :title="error"
      ><template #actions
        ><el-button
          class="studio-ghost"
          :loading="loading"
          @click="initialized ? loadList() : init()"
          >重试读取</el-button
        ></template
      ></NoticeBar
    >
    <SectionCard title="周度报告" flush>
      <div class="weekly-filters">
        <el-select
          v-model="filters.week_start"
          placeholder="监测周"
          aria-label="筛选监测周"
          @change="search"
        >
          <el-option
            v-for="week in meta.weeks"
            :key="week.week_start"
            :value="week.week_start"
            :label="`${week.week_start} 至 ${week.week_end}`"
          />
        </el-select>
        <el-select
          v-model="filters.shop"
          clearable
          filterable
          placeholder="全部可见店铺"
          aria-label="筛选店铺"
          @change="search"
        >
          <el-option-group
            v-for="[person, shops] in groupedShops"
            :key="person"
            :label="`${person}（${shops.length}）`"
            ><el-option
              v-for="shop in shops"
              :key="shop"
              :value="shop"
              :label="shop"
          /></el-option-group>
        </el-select>
        <el-button
          class="studio-ghost"
          :loading="loading"
          @click="initialized ? loadList() : init()"
          >刷新</el-button
        >
        <span v-if="selectedWeek" class="comparison-period"
          >对比周：{{ selectedWeek.baseline_start }} 至
          {{ selectedWeek.baseline_end }}</span
        >
      </div>
      <div v-loading="loading" class="report-table" :inert="loading">
        <el-table
          ref="table"
          :data="rows"
          :row-key="row => String(row.id)"
          :expand-row-keys="detailId ? [String(detailId)] : []"
          class="studio-table"
          @expand-change="expand"
        >
          <el-table-column type="expand" width="40"
            ><template #default="{ row }"
              ><div
                v-if="row.id === detailId"
                v-loading="detailLoading"
                class="expanded-report"
              >
                <NoticeBar v-if="detailError" tone="danger" :title="detailError"
                  ><template #actions
                    ><el-button class="studio-ghost" @click="loadDetail(row.id)"
                      >重试</el-button
                    ></template
                  ></NoticeBar
                >
                <ReportDetail
                  v-else-if="detail"
                  :report="detail"
                /></div></template
          ></el-table-column>
          <el-table-column prop="shop" label="店铺" min-width="105" />
          <el-table-column prop="person" label="负责运营" min-width="110" />
          <el-table-column label="监测周" min-width="205"
            ><template #default="{ row }"
              >{{ row.week_start }} 至 {{ row.week_end }}</template
            ></el-table-column
          >
          <el-table-column label="状态" min-width="130"
            ><template #default="{ row }"
              ><StatusBadge :tone="tone(row.status)">{{
                statusNames[row.status] || row.status
              }}</StatusBadge></template
            ></el-table-column
          >
          <el-table-column prop="message" label="进度" min-width="260" />
          <el-table-column label="异常条数" width="100" align="right"
            ><template #default="{ row }">{{
              row.alert_count ?? "—"
            }}</template></el-table-column
          >
          <el-table-column label="访客完整 / 核查数" width="160" align="right"
            ><template #default="{ row }"
              >{{ row.comparable_count ?? "—" }} /
              {{ row.checked_count ?? "—" }}</template
            ></el-table-column
          >
          <el-table-column label="更新时间" min-width="180"
            ><template #default="{ row }">{{
              formatTime(row.updated_at)
            }}</template></el-table-column
          >
          <el-table-column label="操作" fixed="right" width="100" align="center"
            ><template #default="{ row }"
              ><el-button
                text
                class="row-action"
                @click="table?.toggleRowExpansion(row, detailId !== row.id)"
                >{{ detailId === row.id ? "收起" : "查看" }}</el-button
              ></template
            ></el-table-column
          >
          <template #empty
            ><EmptyState
              size="compact"
              :title="error ? '报告暂不可读取' : '当前条件下暂无周报'"
              :description="
                error
                  ? '请重试读取，空列表不代表没有异常。'
                  : '周二扫描后会显示记录；也可切换监测周或店铺查看历史。'
              "
          /></template>
        </el-table>
        <div class="weekly-pagination">
          <el-pagination
            v-model:current-page="filters.page"
            :total="total"
            :page-size="20"
            layout="total, prev, pager, next"
            @current-change="loadList()"
          />
        </div>
      </div>
    </SectionCard>
    <SettingsDrawer
      v-if="settingsVisible && meta.admin"
      v-model="settingsVisible"
    />
    <TestRunDrawer
      v-if="testVisible && meta.admin"
      v-model="testVisible"
      :initial-shop="filters.shop"
    />
  </div>
</template>
<style scoped lang="scss">
.weekly-page {
  display: grid;
  gap: 16px;
  min-width: 0;
}
.weekly-filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  padding: 4px 16px 16px;
}
.weekly-filters > .el-select {
  width: 240px;
}
.comparison-period {
  font-size: var(--text-reading);
  color: var(--ink-muted);
  margin-left: auto;
}
.weekly-pagination {
  display: flex;
  justify-content: flex-end;
  padding: 16px;
  overflow-x: auto;
}
.report-table {
  min-width: 0;
}
.row-action {
  color: var(--ink-muted);
}
.row-action:hover {
  color: var(--ink-strong);
  background: var(--surface-sunken);
}
.expanded-report {
  min-height: 100px;
}
:deep(.el-table__empty-text) {
  width: 100%;
  line-height: normal;
}
@media (max-width: 640px) {
  .weekly-filters > .el-select {
    width: 100%;
  }
  .comparison-period {
    width: 100%;
    margin-left: 0;
  }
}
</style>
