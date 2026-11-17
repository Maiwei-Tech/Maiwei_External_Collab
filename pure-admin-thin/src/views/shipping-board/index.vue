<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, watch } from "vue";
import { ElMessage } from "element-plus";
import {
  fetchSummary,
  fetchList,
  fetchScopeOptions,
  fetchStores,
  fetchDetail,
  type ShippingSummary,
  type ShippingRow,
  type ScopeNode,
  type ShippingDetail
} from "@/api/shipping-board";
import PageHeader from "@/components/portal/PageHeader.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";

defineOptions({ name: "ShippingBoard" });

// ---------- 状态 ----------
const summary = ref<ShippingSummary | null>(null);
const rows = ref<ShippingRow[]>([]);
const total = ref(0);
const rowsLoading = ref(false);
const rowsLoaded = ref(false);
const rowsError = ref("");
const summaryError = ref("");
const optionsError = ref("");
const loadedConditions = ref("");
let rowsSequence = 0;
let summarySequence = 0;
let detailSequence = 0;

const statusTab = ref<
  "all" | "overdue" | "pending" | "approved" | "canceled" | "rejected"
>("all");
const overdueDays = ref(3);

// 筛选(二选一)
const filterMode = ref<"none" | "initiator" | "store">("none");
const scopeOptions = ref<ScopeNode[]>([]);
const scopeSelected = ref<string[]>([]); // ['dept-1','user-3'] 等编码,后端拆解
const storeOptions = ref<string[]>([]);
const storeSelected = ref<string>("");

const page = ref(1);
const size = ref(50);

// 详情抽屉
const drawerVisible = ref(false);
const drawerLoading = ref(false);
const detail = ref<ShippingDetail | null>(null);

// ---------- 计算编码:value 形如 "dept-1" / "user-3" 方便区分 ----------
const cascaderTree = computed(() =>
  scopeOptions.value.map(d => ({
    value: `dept-${d.id}`,
    label: d.name,
    children: (d.children || []).map(u => ({
      value: `user-${u.id}`,
      label: u.name
    }))
  }))
);

function splitScopeSelected() {
  const dept_ids: number[] = [];
  const user_ids: number[] = [];
  for (const v of scopeSelected.value) {
    const m = String(v).match(/^(dept|user)-(\d+)$/);
    if (!m) continue;
    if (m[1] === "dept") dept_ids.push(Number(m[2]));
    else user_ids.push(Number(m[2]));
  }
  return { dept_ids, user_ids };
}

// ---------- 加载 ----------
async function loadAll() {
  await Promise.all([loadSummary(), loadRows()]);
}

async function loadSummary() {
  const sequence = ++summarySequence;
  try {
    const res: any = await fetchSummary(overdueDays.value);
    if (sequence !== summarySequence) return;
    summary.value = (res.data ?? res) as ShippingSummary;
    summaryError.value = "";
  } catch (e: any) {
    if (sequence !== summarySequence) return;
    summaryError.value = "汇总读取失败，请重试。";
  }
}

function describeConditions() {
  const statuses = {
    all: "全部状态",
    overdue: "异常",
    pending: "进行中",
    approved: "已完成",
    canceled: "已取消",
    rejected: "已驳回"
  };
  let scope = "全部可见范围";
  if (filterMode.value === "store" && storeSelected.value) {
    scope = `店铺：${storeSelected.value}`;
  } else if (filterMode.value === "initiator" && scopeSelected.value.length) {
    const names = new Map<string, string>();
    for (const department of scopeOptions.value) {
      names.set(`dept-${department.id}`, department.name);
      for (const user of department.children || [])
        names.set(`user-${user.id}`, user.name);
    }
    scope = `发起人范围：${scopeSelected.value.map(key => names.get(key) || key).join("、")}`;
  }
  return `${statuses[statusTab.value]} · ${scope} · 异常阈值 ${overdueDays.value} 天 · 第 ${page.value} 页，每页 ${size.value} 条`;
}

async function loadRows() {
  const sequence = ++rowsSequence;
  const conditions = describeConditions();
  rowsLoading.value = true;
  try {
    const params: any = {
      status: statusTab.value,
      overdue_days: overdueDays.value,
      page: page.value,
      size: size.value
    };
    if (filterMode.value === "initiator" && scopeSelected.value.length > 0) {
      params.filter_mode = "initiator";
      const { dept_ids, user_ids } = splitScopeSelected();
      if (dept_ids.length) params.initiator_dept_ids = dept_ids.join(",");
      if (user_ids.length) params.initiator_user_ids = user_ids.join(",");
    } else if (filterMode.value === "store" && storeSelected.value) {
      params.filter_mode = "store";
      params.store_code = storeSelected.value;
    }
    const res: any = await fetchList(params);
    if (sequence !== rowsSequence) return;
    const data = res.data ?? res;
    rows.value = data.rows;
    total.value = data.total;
    loadedConditions.value = conditions;
    rowsLoaded.value = true;
    rowsError.value = "";
  } catch (e: any) {
    if (sequence !== rowsSequence) return;
    rowsError.value = "列表读取失败，请重试当前筛选。";
  } finally {
    if (sequence === rowsSequence) rowsLoading.value = false;
  }
}

async function loadInit() {
  try {
    const [scopeRes, storesRes]: any = await Promise.all([
      fetchScopeOptions(),
      fetchStores()
    ]);
    scopeOptions.value = (scopeRes.data ?? scopeRes) as ScopeNode[];
    storeOptions.value = (storesRes.data ?? storesRes) as string[];
    optionsError.value = "";
  } catch (e) {
    optionsError.value = "筛选选项读取失败，部分选项暂不可用。";
  }
}

// ---------- 互斥逻辑 ----------
function setFilterMode(m: "none" | "initiator" | "store") {
  if (m === filterMode.value) return;
  filterMode.value = m;
  if (m !== "initiator") scopeSelected.value = [];
  if (m !== "store") storeSelected.value = "";
}

watch(
  [statusTab, overdueDays, filterMode, scopeSelected, storeSelected, size],
  () => {
    if (page.value !== 1) page.value = 1;
    else loadRows();
  }
);
watch(page, loadRows);
watch(overdueDays, loadSummary);
onUnmounted(() => {
  rowsSequence++;
  summarySequence++;
  detailSequence++;
});

// ---------- 详情 ----------
async function openDetail(row: ShippingRow) {
  if (rowsLoading.value) return;
  const sequence = ++detailSequence;
  drawerVisible.value = true;
  drawerLoading.value = true;
  detail.value = null;
  try {
    const res: any = await fetchDetail(row.serial_number);
    if (sequence !== detailSequence) return;
    detail.value = (res.data ?? res) as ShippingDetail;
  } catch (e) {
    if (sequence === detailSequence) ElMessage.error("详情加载失败");
  } finally {
    if (sequence === detailSequence) drawerLoading.value = false;
  }
}

// ---------- 工具 ----------
function fmtElapsed(min: number | null | undefined): string {
  if (min == null) return "—";
  if (min < 60) return `${min} 分钟`;
  const h = Math.round((min / 60) * 10) / 10;
  if (h < 48) return `${h} 小时`;
  return `${Math.round((min / 60 / 24) * 10) / 10} 天`;
}
function fmtTime(s: string | null | undefined): string {
  if (!s) return "—";
  const d = new Date(s);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}
function statusLabel(s: string): string {
  return (
    (
      {
        PENDING: "进行中",
        APPROVED: "已完成",
        CANCELED: "已取消",
        REJECTED: "已驳回"
      } as any
    )[s] || s
  );
}
function statusTone(
  s: string
): "warning" | "success" | "info" | "danger" | "primary" {
  return (
    (
      {
        PENDING: "warning",
        APPROVED: "success",
        CANCELED: "info",
        REJECTED: "danger"
      } as Record<string, "warning" | "success" | "info" | "danger">
    )[s] || "primary"
  );
}

const isAdminOrHead = computed(() => scopeOptions.value.length > 0);

onMounted(async () => {
  await loadInit();
  await loadAll();
});
</script>

<template>
  <div class="shipping-board">
    <!-- 页头 -->
    <PageHeader title="发货看板" subtitle="每条流程进度 · 异常突出">
      <span v-if="summary" class="scope-pill" :class="summary.scope_kind">
        {{ summary.scope_label }}
      </span>
    </PageHeader>

    <NoticeBar
      v-if="summaryError"
      tone="warning"
      :title="summaryError"
      :description="
        summary
          ? `以下汇总为上次已加载结果，异常阈值 ${summary.overdue_days} 天；不随列表的店铺或发起人筛选变化。`
          : '尚未取得汇总数据。'
      "
    >
      <template #actions
        ><el-button class="studio-ghost" @click="loadSummary"
          >重试汇总</el-button
        ></template
      >
    </NoticeBar>
    <!-- KPI -->
    <MetricGrid class="sb-kpi">
      <MetricCard
        :label="`异常 (>${summary?.overdue_days || 3}天未完成)`"
        :value="summary?.overdue_count ?? '—'"
        tone="danger"
      />
      <MetricCard
        label="进行中"
        :value="summary?.pending_count ?? '—'"
        tone="warning"
      />
      <MetricCard
        label="本周完成"
        :value="summary?.done_this_week ?? '—'"
        tone="brand"
      />
      <MetricCard
        label="平均耗时"
        :value="summary?.avg_hours ?? '—'"
        :unit="summary?.avg_hours != null ? 'h' : ''"
      />
    </MetricGrid>

    <!-- 状态 tabs -->
    <div class="tabs">
      <button
        v-for="t in [
          { k: 'all', label: '全部' },
          { k: 'overdue', label: '异常' },
          { k: 'pending', label: '进行中' },
          { k: 'approved', label: '已完成' },
          { k: 'canceled', label: '已取消' },
          { k: 'rejected', label: '已驳回' }
        ]"
        :key="t.k"
        class="tab"
        :class="{ active: statusTab === t.k, danger: t.k === 'overdue' }"
        @click="statusTab = t.k as any"
      >
        {{ t.label }}
      </button>
    </div>

    <!-- 筛选(admin / 部门组长) -->
    <NoticeBar v-if="optionsError" tone="warning" :title="optionsError">
      <template #actions
        ><el-button class="studio-ghost" @click="loadInit"
          >重试选项</el-button
        ></template
      >
    </NoticeBar>
    <div v-if="isAdminOrHead" class="filters">
      <el-radio-group
        :model-value="filterMode"
        @update:model-value="v => setFilterMode(v as any)"
      >
        <el-radio value="none">不筛选</el-radio>
        <el-radio value="initiator">按发起人</el-radio>
        <el-radio value="store">按店铺</el-radio>
      </el-radio-group>

      <el-cascader
        v-if="filterMode === 'initiator'"
        v-model="scopeSelected"
        :options="cascaderTree"
        :props="{ multiple: true, checkStrictly: true, emitPath: false }"
        collapse-tags
        collapse-tags-tooltip
        clearable
        placeholder="选部门(整组)或单个用户"
        style="width: 360px; margin-left: 12px"
      />

      <el-select
        v-if="filterMode === 'store'"
        v-model="storeSelected"
        filterable
        clearable
        placeholder="选店铺"
        style="width: 240px; margin-left: 12px"
      >
        <el-option v-for="s in storeOptions" :key="s" :label="s" :value="s" />
      </el-select>
    </div>

    <!-- 列表 -->
    <NoticeBar
      v-if="rowsLoaded && (rowsError || rowsLoading)"
      :tone="rowsError ? 'warning' : 'info'"
      :title="rowsError || '正在读取，下面是上次已加载结果'"
      :description="`上次成功读取条件：${loadedConditions}`"
    >
      <template v-if="rowsError" #actions
        ><el-button
          class="studio-ghost"
          :loading="rowsLoading"
          @click="loadRows"
          >重试当前筛选</el-button
        ></template
      >
    </NoticeBar>
    <EmptyState
      v-if="!rowsLoaded && rowsError"
      title="未能读取发货列表"
      :description="rowsError"
    >
      <el-button class="studio-primary" :loading="rowsLoading" @click="loadRows"
        >重试当前筛选</el-button
      >
    </EmptyState>
    <div v-loading="rowsLoading" :aria-busy="rowsLoading">
      <div v-if="rowsLoaded" :inert="rowsLoading">
        <el-table
          :data="rows"
          border
          stripe
          :row-class-name="
            ({ row }) => (row.is_overdue ? 'is-overdue-row' : '')
          "
          style="margin-top: 16px; cursor: pointer"
          @row-click="openDetail"
        >
          <el-table-column prop="serial_number" label="编号" width="140" />
          <el-table-column prop="initiator" label="发起人" width="100" />
          <el-table-column prop="department" label="部门" width="120" />
          <el-table-column prop="delivery_store" label="店铺" width="100" />
          <el-table-column prop="delivery_country" label="国家" width="80" />
          <el-table-column prop="transport_mode" label="运输" width="80" />
          <el-table-column label="开始" width="120">
            <template #default="{ row }">{{
              fmtTime(row.start_time)
            }}</template>
          </el-table-column>
          <el-table-column label="状态" width="100">
            <template #default="{ row }">
              <el-tag :type="statusTone(row.status)" size="small">
                {{ statusLabel(row.status) }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="耗时" width="100">
            <template #default="{ row }">
              <span :class="row.is_overdue ? 'overdue-text' : ''">{{
                fmtElapsed(row.elapsed_minutes)
              }}</span>
            </template>
          </el-table-column>
          <el-table-column
            prop="current_node"
            label="当前节点"
            min-width="120"
          />
        </el-table>

        <div class="pager">
          <el-pagination
            v-model:current-page="page"
            v-model:page-size="size"
            :page-sizes="[20, 50, 100, 200]"
            :total="total"
            layout="total, sizes, prev, pager, next, jumper"
          />
        </div>
      </div>
      <p v-else-if="rowsLoading" class="load-status">正在读取发货列表…</p>
    </div>

    <!-- 详情抽屉 -->
    <el-drawer
      v-model="drawerVisible"
      v-loading="drawerLoading"
      title="发货详情"
      size="540px"
    >
      <div v-if="detail" class="detail">
        <div class="detail-row">
          <span>编号</span><b class="mono">{{ detail.serial_number }}</b>
        </div>
        <div class="detail-row">
          <span>状态</span>
          <el-tag :type="statusTone(detail.status)">{{
            statusLabel(detail.status)
          }}</el-tag>
        </div>
        <div class="detail-row">
          <span>审批名</span>{{ detail.approval_name }}
        </div>
        <div class="detail-row">
          <span>发起人</span>{{ detail.initiator }}
          <span class="muted">{{ detail.initiator_department }}</span>
        </div>
        <div class="detail-row"><span>主部门</span>{{ detail.department }}</div>
        <div class="detail-row">
          <span>店铺</span><b class="mono">{{ detail.delivery_store }}</b>
        </div>
        <div class="detail-row">
          <span>国家</span>{{ detail.delivery_country }}
        </div>
        <div class="detail-row">
          <span>计划日期</span>{{ detail.delivery_date || "—" }}
        </div>
        <div class="detail-row">
          <span>运输方式</span>{{ detail.transport_mode }}
        </div>
        <div class="detail-row">
          <span>开始</span>{{ fmtTime(detail.start_time) }}
        </div>
        <div class="detail-row">
          <span>结束</span>{{ fmtTime(detail.end_time) }}
        </div>
        <div class="detail-row">
          <span>当前节点</span>{{ detail.current_node || "—" }}
        </div>
        <div class="detail-row">
          <span>当前处理人</span>{{ detail.current_handler || "—" }}
        </div>
        <div class="detail-row">
          <span>是否计费</span>{{ detail.is_charged }}
        </div>
        <div class="detail-row">
          <span>首程计划</span>{{ detail.first_plan || "—" }}
        </div>

        <div class="detail-block">
          <div class="detail-block-title">详细需求</div>
          <div class="detail-block-body">
            {{ detail.detail_requirement || "—" }}
          </div>
        </div>
        <div v-if="detail.detail_form_url" class="detail-block">
          <a :href="detail.detail_form_url" target="_blank" class="link-btn"
            >查看附件 ↗</a
          >
        </div>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
.shipping-board {
  padding: 32px 48px 64px;
}

.load-status {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.portal-notice {
  margin-block: 12px;
}

.sb-kpi {
  margin-bottom: 24px;
}

.scope-pill {
  font-family: var(--font-sans);
  font-size: 13px;
  padding: 4px 10px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--line-strong);
  color: var(--ink-muted);

  &.all {
    color: var(--brand-600);
    border-color: var(--brand-600);
  }
  &.group {
    color: var(--brand-600);
    border-color: var(--brand-600);
  }
  &.self {
    color: var(--ink-muted);
  }
}

.tabs {
  display: flex;
  gap: 0;
  margin-bottom: 16px;
  border-bottom: 1px solid var(--line);
}
.tab {
  background: transparent;
  border: 0;
  padding: 10px 18px;
  cursor: pointer;
  font-size: 14px;
  font-weight: 500;
  color: var(--ink-muted);
  position: relative;
  &::after {
    content: "";
    position: absolute;
    left: 14px;
    right: 14px;
    bottom: -1px;
    height: 2px;
    background: transparent;
    transition: background 0.15s;
  }
  &.active {
    color: var(--ink-strong);
    &::after {
      background: var(--brand-600);
    }
  }
  &.danger.active {
    color: var(--danger);
  }
  &.danger.active::after {
    background: var(--danger);
  }
  &:hover {
    color: var(--ink-strong);
  }
}

.filters {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 12px 16px;
  background: var(--surface-sunken);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
}

:deep(.is-overdue-row) {
  background: color-mix(in srgb, var(--danger) 5%, transparent) !important;
  td {
    color: var(--danger) !important;
  }
}
.overdue-text {
  color: var(--danger);
  font-weight: 600;
}

.pager {
  margin-top: 16px;
  display: flex;
  justify-content: flex-end;
}

.detail .detail-row {
  display: flex;
  padding: 8px 0;
  border-bottom: 1px solid var(--line);
  font-size: 14px;

  > span:first-child {
    flex-shrink: 0;
    width: 100px;
    color: var(--ink-muted);
  }
  > b {
    color: var(--ink-strong);
  }
}
.detail-block {
  margin-top: 16px;
  padding-top: 12px;
}
.detail-block-title {
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 600;
  color: var(--ink-muted);
  margin-bottom: 6px;
}
.detail-block-body {
  font-size: 14px;
  line-height: 1.7;
  color: var(--ink-body);
}
.link-btn {
  display: inline-block;
  margin-top: 6px;
  padding: 6px 12px;
  border: 1px solid var(--brand-600);
  border-radius: var(--radius-sm);
  font-size: 13px;
  color: var(--brand-600);
  text-decoration: none;
  &:hover {
    background: var(--brand-600);
    color: var(--surface-base);
  }
}
.mono {
  font-family: var(--font-mono);
}
.muted {
  color: var(--ink-muted);
  margin-left: 6px;
  font-size: 13.5px;
}
</style>
