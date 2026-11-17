<script setup lang="ts">
import {
  computed,
  onActivated,
  onBeforeUnmount,
  onDeactivated,
  onMounted,
  reactive,
  ref,
  watch
} from "vue";
import { useRoute } from "vue-router";
import { useUserStoreHook } from "@/store/modules/user";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import {
  getGrowthMeta,
  getGrowthReport,
  getGrowthReports,
  type GrowthMeta,
  type GrowthReport
} from "@/api/listing-growth";
import ReportDetail from "./ReportDetail.vue";
import { formatTime, messageOf, statusNames, tone } from "./format";

defineOptions({ name: "ListingGrowth" });
const route = useRoute();
const user = useUserStoreHook();
const meta = ref<GrowthMeta>({ default_run_date: "", periods: [], shops: [] });
const filters = reactive({ run_date: "", shop: "", page: 1 });
const rows = ref<GrowthReport[]>([]);
const total = ref(0);
const loading = ref(false);
const error = ref("");
const detail = ref<GrowthReport>();
const detailId = ref<number>();
const detailLoading = ref(false);
const detailError = ref("");
const table = ref<{
  toggleRowExpansion: (row: GrowthReport, expanded: boolean) => void;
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
const selectedPeriod = computed(() =>
  meta.value.periods.find(p => p.run_date === filters.run_date)
);
let listSequence = 0,
  detailSequence = 0,
  metaSequence = 0;
let timer: ReturnType<typeof setTimeout>;
let active = true,
  initialized = false;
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
    const data = await getGrowthReport(id);
    if (active && seq === detailSequence) {
      detail.value = data;
      detailError.value = "";
    }
  } catch (e) {
    if (active && seq === detailSequence) {
      detail.value = undefined;
      detailError.value = messageOf(e);
    }
  } finally {
    if (seq === detailSequence) detailLoading.value = false;
  }
}
async function expand(row: GrowthReport, expanded: GrowthReport[]) {
  if (!expanded.some(item => item.id === row.id)) {
    if (detailId.value === row.id) closeDetail();
    return;
  }
  detail.value = undefined;
  detailError.value = "";
  detailId.value = row.id;
  await loadDetail(row.id);
}
async function loadList(silent = false) {
  const seq = ++listSequence;
  if (!silent) loading.value = true;
  try {
    const data = await getGrowthReports({
      run_date: filters.run_date || undefined,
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
function applyQuery() {
  filters.run_date = meta.value.periods.some(
    p => p.run_date === route.query.run_date
  )
    ? String(route.query.run_date)
    : meta.value.default_run_date;
  filters.shop = meta.value.shops.some(s => s.shop === route.query.shop)
    ? String(route.query.shop)
    : "";
}
async function init() {
  const seq = ++metaSequence;
  loading.value = true;
  try {
    const data = await getGrowthMeta();
    if (!active || seq !== metaSequence) return;
    meta.value = data;
    applyQuery();
    initialized = true;
    await loadList();
  } catch (e) {
    if (active && seq === metaSequence) error.value = messageOf(e);
  } finally {
    if (seq === metaSequence) loading.value = false;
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
  if (!loading.value) {
    if (initialized) loadList();
    else init();
  }
  schedule();
});
function pause() {
  active = false;
  ++listSequence;
  ++detailSequence;
  ++metaSequence;
  clearTimeout(timer);
  loading.value = false;
  closeDetail();
}
onDeactivated(pause);
onBeforeUnmount(pause);
watch(
  () => user.username,
  () => {
    const wasActive = active;
    pause();
    initialized = false;
    rows.value = [];
    total.value = 0;
    error.value = "";
    meta.value = { default_run_date: "", periods: [], shops: [] };
    if (wasActive && user.username) {
      active = true;
      init();
      schedule();
    }
  }
);
watch(
  () => [route.query.run_date, route.query.shop],
  () => {
    if (active && initialized) {
      applyQuery();
      search();
    }
  }
);
</script>
<template>
  <div class="growth-page">
    <PageHeader
      title="每周销量增长"
      icon="ri/file-list-3-line"
      subtitle="最近两个完整7天对比 · 每周五17:00由雅典娜推送"
    >
      <el-button
        class="studio-ghost"
        :loading="loading"
        @click="initialized ? loadList() : init()"
        >刷新结果</el-button
      >
    </PageHeader>
    <NoticeBar
      tone="info"
      title="前期至少5件，最近一周达到前期2倍或以上"
      description="店铺来自每日单量表启用清单，销量按本站点 ASIN 汇总。每位运营合并一张翻页卡片；缺排名单独注明，已核实零销量正常计入。"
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
    <SectionCard title="增长结果" flush>
      <div class="growth-filters">
        <el-select
          v-model="filters.run_date"
          placeholder="推送日期"
          aria-label="筛选推送日期"
          @change="search"
        >
          <el-option
            v-for="period in meta.periods"
            :key="period.run_date"
            :value="period.run_date"
            :label="`${period.run_date}（周五）`"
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
        <div v-if="selectedPeriod" class="comparison-period">
          <span
            >前期 {{ selectedPeriod.previous_start }} 至
            {{ selectedPeriod.previous_end }}</span
          ><span
            >最近一周 {{ selectedPeriod.current_start }} 至
            {{ selectedPeriod.current_end }}</span
          >
        </div>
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
                ><ReportDetail
                  v-else-if="detail"
                  :report="detail"
                /></div></template
          ></el-table-column>
          <el-table-column prop="shop" label="店铺" min-width="110" />
          <el-table-column prop="person" label="负责运营" min-width="100" />
          <el-table-column prop="run_date" label="推送日期" min-width="115" />
          <el-table-column label="状态" min-width="130"
            ><template #default="{ row }"
              ><StatusBadge :tone="tone(row.status)">{{
                statusNames[row.status] || row.status
              }}</StatusBadge></template
            ></el-table-column
          >
          <el-table-column label="翻倍 / 核查数" min-width="120" align="right"
            ><template #default="{ row }"
              >{{ row.alert_count ?? "—" }} /
              {{ row.checked_count ?? "—" }}</template
            ></el-table-column
          >
          <el-table-column label="排名齐全 / 未齐" min-width="140" align="right"
            ><template #default="{ row }"
              ><span v-if="row.alert_count != null"
                >{{ row.rank_complete_count }} /
                {{ row.rank_missing_count }}</span
              ><span v-else>—</span></template
            ></el-table-column
          >
          <el-table-column prop="message" label="进度说明" min-width="260" />
          <el-table-column label="更新时间（北京时间）" min-width="190"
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
              :title="error ? '结果暂不可读取' : '当前条件下暂无增长结果'"
              :description="
                error
                  ? '请重试读取，空列表不代表没有增长产品。'
                  : '周五扫描后会显示记录，也可切换推送日期或店铺查看历史。'
              "
          /></template>
        </el-table>
        <div class="growth-pagination">
          <el-pagination
            v-model:current-page="filters.page"
            :total="total"
            :page-size="20"
            layout="total, prev, pager, next"
            @current-change="
              closeDetail();
              loadList();
            "
          />
        </div>
      </div>
    </SectionCard>
  </div>
</template>
<style scoped lang="scss">
.growth-page {
  display: grid;
  gap: 16px;
  min-width: 0;
}
.growth-filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  padding: 4px 16px 16px;
}
.growth-filters > .el-select {
  width: 220px;
}
.comparison-period {
  display: grid;
  gap: 4px;
  font-size: var(--text-reading);
  color: var(--ink-muted);
  margin-left: auto;
}
.growth-pagination {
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
  .growth-filters > .el-select {
    width: 100%;
  }
  .comparison-period {
    width: 100%;
    margin-left: 0;
  }
}
</style>
