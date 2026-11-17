<script setup lang="ts">
import { ref, computed, onMounted, onBeforeUnmount, nextTick } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { http } from "@/utils/http";
import echarts from "@/plugins/echarts";
import type { ECharts } from "echarts/core";
import {
  DISC_TYPES,
  DISC_ORDER,
  typeShortLabel,
  type DiscCode
} from "@/views/disc/interpretation";

defineOptions({ name: "PortalAdminDiscRecords" });

interface DiscRecord {
  id: number;
  candidate_name: string;
  candidate_phone: string;
  started_at: string;
  submitted_at: string | null;
  duration_seconds: number | null;
  score_d: number | null;
  score_i: number | null;
  score_s: number | null;
  score_c: number | null;
  primary_type: DiscCode | null;
  secondary_type: DiscCode | null;
  status: string;
}
interface DiscDetailItem {
  zh: string;
  en: string;
  dim: DiscCode;
  role: "most" | "least" | null;
}
interface DiscGroupDetail {
  no: number;
  answered: boolean;
  items: DiscDetailItem[];
}
interface DiscRecordDetail extends DiscRecord {
  ip: string | null;
  user_agent: string | null;
  answered_groups: number;
  total_groups: number;
  groups: DiscGroupDetail[];
}

const list = ref<DiscRecord[]>([]);
const loading = ref(false);

// ---------- 过滤 ----------
const filterStatus = ref<"all" | "in_progress" | "submitted">("all");
const search = ref("");
const dateRange = ref<[string, string] | null>(null);

// ---------- 抽屉 ----------
const drawerVisible = ref(false);
const drawerLoading = ref(false);
const detail = ref<DiscRecordDetail | null>(null);
const chartEl = ref<HTMLDivElement | null>(null);
let chart: ECharts | null = null;

async function loadList() {
  loading.value = true;
  try {
    const res: any = await http.request<any>("get", "/api/disc-admin/records");
    list.value = (res.data ?? res) as DiscRecord[];
  } catch (e: any) {
    ElMessage.error(e?.message || "加载失败");
  } finally {
    loading.value = false;
  }
}
onMounted(loadList);
onBeforeUnmount(() => {
  chart?.dispose();
  chart = null;
});

function isToday(s: string | null): boolean {
  if (!s) return false;
  const d = new Date(s);
  const n = new Date();
  return (
    d.getFullYear() === n.getFullYear() &&
    d.getMonth() === n.getMonth() &&
    d.getDate() === n.getDate()
  );
}

const stats = computed(() => {
  const total = list.value.length;
  const submitted = list.value.filter(a => a.status === "submitted").length;
  const inProgress = list.value.filter(a => a.status === "in_progress").length;
  const today = list.value.filter(a => isToday(a.started_at)).length;
  return { total, submitted, inProgress, today };
});

const tabCounts = computed(() => ({
  all: list.value.length,
  in_progress: stats.value.inProgress,
  submitted: stats.value.submitted
}));

const visibleList = computed(() => {
  let arr = list.value;
  if (filterStatus.value !== "all") {
    arr = arr.filter(a => a.status === filterStatus.value);
  }
  const kw = search.value.trim().toLowerCase();
  if (kw) {
    arr = arr.filter(
      a =>
        (a.candidate_name || "").toLowerCase().includes(kw) ||
        (a.candidate_phone || "").toLowerCase().includes(kw)
    );
  }
  if (dateRange.value && dateRange.value[0] && dateRange.value[1]) {
    const [from, to] = dateRange.value;
    const fromTs = new Date(from + "T00:00:00").getTime();
    const toTs = new Date(to + "T23:59:59").getTime();
    arr = arr.filter(a => {
      if (!a.started_at) return false;
      const t = new Date(a.started_at).getTime();
      return t >= fromTs && t <= toTs;
    });
  }
  return arr;
});

const filterActive = computed(
  () =>
    filterStatus.value !== "all" ||
    search.value.trim().length > 0 ||
    !!(dateRange.value && dateRange.value[0])
);
function clearAllFilters() {
  filterStatus.value = "all";
  search.value = "";
  dateRange.value = null;
}

// ---------- 详情 ----------
async function openDetail(row: DiscRecord) {
  drawerVisible.value = true;
  drawerLoading.value = true;
  detail.value = null;
  chart?.dispose();
  chart = null;
  try {
    const res: any = await http.request<any>(
      "get",
      `/api/disc-admin/records/${row.id}`
    );
    detail.value = (res.data ?? res) as DiscRecordDetail;
    if (detail.value.status === "submitted") {
      await nextTick();
      initRadar(detail.value);
    }
  } catch (e: any) {
    ElMessage.error(e?.message || "加载详情失败");
    drawerVisible.value = false;
  } finally {
    drawerLoading.value = false;
  }
}

// echarts canvas 不解析 CSS 变量,需取真实色值(同时适配暗黑)
function cssVar(name: string, fallback: string): string {
  const v = getComputedStyle(document.documentElement)
    .getPropertyValue(name)
    .trim();
  return v || fallback;
}

function initRadar(d: DiscRecordDetail) {
  if (!chartEl.value) return;
  chart = echarts.init(chartEl.value);
  const lineColor = cssVar("--line", "#e5e7eb");
  const inkColor = cssVar("--ink-muted", "#71717a");
  chart.setOption({
    radar: {
      shape: "polygon",
      radius: "62%",
      indicator: [
        { name: "D 支配", max: 100 },
        { name: "I 影响", max: 100 },
        { name: "S 稳健", max: 100 },
        { name: "C 谨慎", max: 100 }
      ],
      axisName: { color: inkColor, fontSize: 12 },
      splitLine: { lineStyle: { color: lineColor } },
      splitArea: { areaStyle: { color: ["transparent", "transparent"] } },
      axisLine: { lineStyle: { color: lineColor } }
    },
    series: [
      {
        type: "radar",
        symbolSize: 5,
        data: [
          {
            value: [
              d.score_d ?? 0,
              d.score_i ?? 0,
              d.score_s ?? 0,
              d.score_c ?? 0
            ],
            areaStyle: { color: "rgba(2,78,186,0.14)" },
            lineStyle: { color: "#024eba", width: 2 },
            itemStyle: { color: "#024eba" }
          }
        ],
        animationDuration: 700
      }
    ]
  });
}

function scoreOf(r: DiscRecord, code: DiscCode): number | null {
  return code === "D"
    ? r.score_d
    : code === "I"
      ? r.score_i
      : code === "S"
        ? r.score_s
        : r.score_c;
}

async function removeRecord(row: DiscRecord) {
  try {
    await ElMessageBox.confirm(
      `确定删除「${row.candidate_name}」的 DISC 测评记录？此操作不可恢复`,
      "删除记录",
      {
        type: "warning",
        confirmButtonText: "永久删除",
        cancelButtonText: "取消",
        confirmButtonClass: "el-button--danger"
      }
    );
    await http.request("delete", `/api/disc-admin/records/${row.id}`);
    ElMessage.success("已删除");
    loadList();
  } catch (e: any) {
    if (e === "cancel" || e === "close") return;
    ElMessage.error(e?.message || "删除失败");
  }
}

// ---------- 展示 ----------
function statusType(s: string): "success" | "info" {
  return s === "submitted" ? "success" : "info";
}
function statusLabel(s: string): string {
  return s === "submitted" ? "已完成" : "进行中";
}
function fmtDuration(sec: number | null): string {
  if (sec == null) return "—";
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${m}m ${s}s`;
}
function fmtDate(s: string | null | undefined): string {
  if (!s) return "—";
  return new Date(s).toLocaleString("zh-CN", { hour12: false });
}
function fmtDateShort(s: string | null | undefined): string {
  if (!s) return "—";
  return new Intl.DateTimeFormat("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false
  }).format(new Date(s));
}
</script>

<template>
  <div v-loading="loading" class="dr-page">
    <div class="page-head">
      <h2>DISC 测评记录</h2>
    </div>

    <!-- 紧凑统计条 -->
    <div class="dr-hero">
      <div class="eh-block">
        <div class="eh-eyebrow">总测评</div>
        <div class="eh-num mono">{{ stats.total }}</div>
        <div class="eh-unit">条记录</div>
      </div>
      <div class="eh-block">
        <div class="eh-eyebrow">已完成</div>
        <div class="eh-num mono">{{ stats.submitted }}</div>
        <div class="eh-unit">已出画像</div>
      </div>
      <div class="eh-block eh-block-muted">
        <div class="eh-eyebrow">进行中</div>
        <div class="eh-num mono">{{ stats.inProgress }}</div>
        <div class="eh-unit">未交卷</div>
      </div>
      <div class="eh-block">
        <div class="eh-eyebrow">今日</div>
        <div class="eh-num mono">{{ stats.today }}</div>
        <div class="eh-unit">今日新增</div>
      </div>
    </div>

    <!-- 工具行 -->
    <div class="quick-tools">
      <div class="qt-search">
        <span class="qt-icon mono">⌕</span>
        <input
          v-model="search"
          type="text"
          class="qt-input"
          placeholder="搜索姓名 · 手机 · 实时过滤"
        />
        <button
          v-if="search"
          class="qt-clear mono"
          type="button"
          @click="search = ''"
        >
          ×
        </button>
      </div>
      <el-date-picker
        v-model="dateRange"
        type="daterange"
        unlink-panels
        value-format="YYYY-MM-DD"
        format="MM-DD"
        range-separator="→"
        start-placeholder="开始日期"
        end-placeholder="结束日期"
        :clearable="true"
        size="default"
        class="qt-daterange"
      />
      <el-button
        v-if="filterActive"
        link
        type="primary"
        @click="clearAllFilters"
      >
        清除全部筛选
      </el-button>
      <span class="qt-spacer" />
      <el-button @click="loadList">
        <span class="mono qt-refresh">↻</span>
        刷新
      </el-button>
    </div>

    <!-- Tabs -->
    <div class="dr-tabs">
      <div class="tabs">
        <button
          v-for="t in [
            { k: 'all', label: '全部' },
            { k: 'in_progress', label: '进行中' },
            { k: 'submitted', label: '已完成' }
          ]"
          :key="t.k"
          class="tab"
          :class="{ active: filterStatus === t.k }"
          type="button"
          @click="filterStatus = t.k as any"
        >
          <span class="tab-label">{{ t.label }}</span>
          <span class="tab-count num">
            {{
              String(tabCounts[t.k as keyof typeof tabCounts] || 0).padStart(
                2,
                "0"
              )
            }}
          </span>
        </button>
      </div>
    </div>

    <!-- 列表 -->
    <section class="dr-list">
      <div v-if="!visibleList.length" class="q-empty">
        <div class="qe-mark mono">∅</div>
        <div class="qe-title">没有符合筛选的测评记录</div>
        <div class="qe-sub">
          {{
            filterActive ? "试着清除部分筛选条件" : "还没有任何 DISC 测评记录"
          }}
        </div>
        <button
          v-if="filterActive"
          class="qe-btn"
          type="button"
          @click="clearAllFilters"
        >
          清除全部筛选
        </button>
      </div>

      <el-table
        v-else
        :data="visibleList"
        class="dr-table"
        style="cursor: pointer"
        @row-click="openDetail"
      >
        <el-table-column prop="candidate_name" label="姓名" min-width="120">
          <template #default="{ row }">
            <span class="cell-name">{{ row.candidate_name }}</span>
          </template>
        </el-table-column>

        <el-table-column prop="candidate_phone" label="手机" width="130">
          <template #default="{ row }">
            <span class="cell-mono mono">{{ row.candidate_phone }}</span>
          </template>
        </el-table-column>

        <el-table-column label="开始" width="120">
          <template #default="{ row }">
            <span class="cell-time mono">{{
              fmtDateShort(row.started_at)
            }}</span>
          </template>
        </el-table-column>

        <el-table-column label="主导风格" min-width="160">
          <template #default="{ row }">
            <span v-if="row.primary_type" class="type-pill">
              <span
                class="tp-dot"
                :style="{ background: DISC_TYPES[row.primary_type].color }"
              />
              {{ typeShortLabel(row.primary_type) }}
              <span v-if="row.secondary_type" class="tp-sec mono">
                ＋{{ DISC_TYPES[row.secondary_type].short }}
              </span>
            </span>
            <span v-else class="cell-empty mono">—</span>
          </template>
        </el-table-column>

        <el-table-column label="画像 D/I/S/C" width="170">
          <template #default="{ row }">
            <span v-if="row.status === 'submitted'" class="mini-scores mono">
              <span
                v-for="code in DISC_ORDER"
                :key="code"
                class="ms-cell"
                :class="{ top: code === row.primary_type }"
                :style="{ color: DISC_TYPES[code].color }"
                >{{ code }}{{ scoreOf(row, code) }}</span
              >
            </span>
            <span v-else class="cell-empty mono">—</span>
          </template>
        </el-table-column>

        <el-table-column label="用时" width="90">
          <template #default="{ row }">
            <span class="cell-mono mono">{{
              fmtDuration(row.duration_seconds)
            }}</span>
          </template>
        </el-table-column>

        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <span
              class="status-pill"
              :class="`status-${statusType(row.status)}`"
            >
              {{ statusLabel(row.status) }}
            </span>
          </template>
        </el-table-column>

        <el-table-column label="操作" width="110" fixed="right">
          <template #default="{ row }">
            <button class="rowbtn" type="button" @click.stop="openDetail(row)">
              查看
            </button>
            <button
              class="rowbtn rowbtn-danger"
              type="button"
              @click.stop="removeRecord(row)"
            >
              删除
            </button>
          </template>
        </el-table-column>
      </el-table>
    </section>

    <!-- 抽屉 -->
    <el-drawer
      v-model="drawerVisible"
      :title="`${detail?.candidate_name || ''} · DISC 画像`"
      direction="rtl"
      size="720px"
    >
      <div v-if="detail" v-loading="drawerLoading" class="dd-body">
        <!-- 基本信息 -->
        <section class="d-summary">
          <div class="ds-row">
            <span class="ds-label mono">CANDIDATE</span>
            <span>
              {{ detail.candidate_name }}
              <span class="mono ds-phone">{{ detail.candidate_phone }}</span>
            </span>
          </div>
          <div class="ds-row">
            <span class="ds-label mono">TIME</span>
            <span class="mono ds-time">
              {{ fmtDate(detail.started_at) }} →
              {{ fmtDate(detail.submitted_at) }}
              <span class="ds-x">·</span>
              {{ fmtDuration(detail.duration_seconds) }}
            </span>
          </div>
          <div class="ds-row">
            <span class="ds-label mono">PROGRESS</span>
            <span class="mono ds-time">
              已答 {{ detail.answered_groups }} / {{ detail.total_groups }} 组
              <span class="ds-x">·</span> IP {{ detail.ip || "—" }}
            </span>
          </div>
          <div v-if="detail.primary_type" class="ds-row ds-type-row">
            <span class="ds-label mono">TYPE</span>
            <span class="ds-type">
              <span
                class="tp-badge"
                :style="{ background: DISC_TYPES[detail.primary_type].color }"
                >{{ DISC_TYPES[detail.primary_type].animalCn }}</span
              >
              <strong>{{ DISC_TYPES[detail.primary_type].name }}</strong>
              <span v-if="detail.secondary_type" class="mono ds-sec"
                >＋ {{ DISC_TYPES[detail.secondary_type].short }}</span
              >
            </span>
          </div>
        </section>

        <!-- 画像:雷达 + 四维条 -->
        <section v-if="detail.status === 'submitted'" class="d-profile">
          <div ref="chartEl" class="d-radar" />
          <div class="d-bars">
            <div v-for="code in DISC_ORDER" :key="code" class="db-row">
              <span class="db-lab">
                <span
                  class="db-dot"
                  :style="{ background: DISC_TYPES[code].color }"
                />
                {{ typeShortLabel(code) }}
              </span>
              <span class="db-track">
                <i
                  class="db-fill"
                  :style="{
                    width: (scoreOf(detail, code) ?? 0) + '%',
                    background: DISC_TYPES[code].color
                  }"
                />
              </span>
              <span class="db-val mono">{{ scoreOf(detail, code) }}</span>
            </div>
          </div>
        </section>
        <section v-else class="d-inprogress mono">
          该候选人尚未交卷，暂无画像。
        </section>

        <!-- 逐组 Most / Least 选择 -->
        <section class="d-groups">
          <div class="dg-eyebrow">逐组作答（最像 / 最不像）</div>
          <article
            v-for="g in detail.groups"
            :key="g.no"
            class="dg-item"
            :class="{ skipped: !g.answered }"
          >
            <div class="dg-no mono">{{ String(g.no).padStart(2, "0") }}</div>
            <div class="dg-items">
              <div
                v-for="(it, i) in g.items"
                :key="i"
                class="dgi"
                :class="it.role || ''"
              >
                <span
                  class="dgi-dim mono"
                  :style="{ color: DISC_TYPES[it.dim].color }"
                  >{{ it.dim }}</span
                >
                <span class="dgi-word">{{ it.zh }}</span>
                <span v-if="it.role" class="dgi-tag" :class="it.role">
                  {{ it.role === "most" ? "最像" : "最不像" }}
                </span>
              </div>
            </div>
          </article>
        </section>
      </div>

      <template #footer>
        <div class="dd-footer">
          <el-button @click="drawerVisible = false">关闭</el-button>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
/* 紧凑统计条 + 工具行 + 扁平 tabs + 单白卡表格,克制配色 */
.dr-page {
  padding: 0 48px 64px;
  min-height: 100%;
  .mono {
    font-family: var(--font-mono);
    font-feature-settings:
      "tnum" 1,
      "lnum" 1;
  }
}

/* Hero */
.dr-hero {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 0;
  margin-bottom: 14px;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  background: var(--surface-panel);
  overflow: hidden;
}
.eh-block {
  padding: 14px 20px;
  border-right: 1px solid var(--line);
  display: flex;
  flex-direction: column;
  gap: 4px;
  &:last-child {
    border-right: 0;
  }
  .eh-eyebrow {
    font-family: var(--font-sans);
    font-size: 12.5px;
    color: var(--ink-muted);
    font-weight: 600;
  }
  .eh-num {
    font-size: 24px;
    font-weight: 600;
    letter-spacing: -0.02em;
    line-height: 1;
    color: var(--ink-strong);
    margin: 2px 0;
  }
  .eh-unit {
    font-size: 13px;
    color: var(--ink-muted);
  }
  &.eh-block-muted .eh-num {
    color: var(--ink-muted);
  }
}
@media (max-width: 900px) {
  .dr-hero {
    grid-template-columns: repeat(2, 1fr);
  }
  .eh-block:nth-child(2n) {
    border-right: 0;
  }
  .eh-block:nth-child(-n + 2) {
    border-bottom: 1px solid var(--line);
  }
}

/* 工具行 */
.quick-tools {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 18px;
  padding: 14px 16px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  flex-wrap: wrap;
  :deep(.el-input__wrapper) {
    box-shadow: none !important;
    border: 1px solid var(--line);
    border-radius: var(--radius-sm);
    background: var(--surface-base);
    &.is-focus {
      border-color: var(--brand-600) !important;
    }
  }
}
.qt-search {
  flex: 1;
  min-width: 240px;
  display: flex;
  align-items: center;
  gap: 8px;
  height: 36px;
  padding: 0 12px;
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  transition: border-color 0.15s ease-out;
  &:focus-within {
    border-color: var(--brand-600);
  }
}
.qt-icon {
  color: var(--ink-faint);
  font-size: 14px;
}
.qt-input {
  flex: 1;
  border: 0;
  outline: none;
  background: transparent;
  font-family: var(--font-sans);
  font-size: 14px;
  color: var(--ink-strong);
  &::placeholder {
    color: var(--ink-faint);
  }
}
.qt-clear {
  width: 18px;
  height: 18px;
  border: 0;
  background: var(--surface-sunken);
  color: var(--ink-muted);
  border-radius: 999px;
  cursor: pointer;
  font-size: 13px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  &:hover {
    background: var(--ink-300);
    color: var(--surface-panel);
  }
}
.qt-daterange {
  width: 280px !important;
}
.qt-daterange :deep(.el-input__wrapper) {
  background: var(--surface-base) !important;
}
.qt-spacer {
  flex: 1;
  min-width: 8px;
}
.qt-refresh {
  font-size: 13px;
  margin-right: 4px;
}

/* Tabs */
.dr-tabs {
  display: flex;
  align-items: flex-end;
  gap: 12px;
  border-bottom: 1px solid var(--line);
  flex-wrap: wrap;
}
.tabs {
  display: flex;
  flex: 1;
  min-width: 0;
}
.tab {
  background: transparent;
  border: 0;
  padding: 10px 16px;
  cursor: pointer;
  display: flex;
  align-items: center;
  gap: 8px;
  font-family: var(--font-sans);
  font-size: 14px;
  font-weight: 500;
  color: var(--ink-muted);
  position: relative;
  transition: color 0.15s ease-out;
  &::after {
    content: "";
    position: absolute;
    left: 12px;
    right: 12px;
    bottom: -1px;
    height: 2px;
    background: transparent;
    transition: background 0.15s ease-out;
  }
  &.active {
    color: var(--ink-strong);
    &::after {
      background: var(--brand-600);
    }
  }
  &:hover {
    color: var(--ink-strong);
  }
  .tab-count {
    font-size: 10px;
    color: var(--ink-faint);
    letter-spacing: 0.08em;
    padding: 2px 6px;
    border: 1px solid var(--line);
    border-radius: var(--radius-sm);
  }
  &.active .tab-count {
    color: var(--brand-600);
    border-color: var(--brand-600);
  }
}

/* 列表 */
.dr-list {
  margin-top: 0;
}
.q-empty {
  text-align: center;
  padding: 80px 24px 64px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-top: 0;
  border-radius: 0 0 var(--radius-md) var(--radius-md);
}
.qe-mark {
  font-size: 56px;
  color: var(--ink-300);
  line-height: 1;
  margin-bottom: 14px;
}
.qe-title {
  font-size: 18px;
  font-weight: 500;
  color: var(--ink-strong);
  margin-bottom: 8px;
}
.qe-sub {
  font-family: var(--font-sans);
  font-size: 13px;
  color: var(--ink-muted);
}
.qe-btn {
  margin-top: 16px;
  padding: 7px 16px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  font-size: 13px;
  color: var(--ink-body);
  cursor: pointer;
  &:hover {
    border-color: var(--brand-600);
    color: var(--brand-600);
  }
}
.dr-table {
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-top: 0;
  border-radius: 0 0 var(--radius-md) var(--radius-md);
  overflow: hidden;
  &:deep(.el-table__inner-wrapper::before) {
    display: none;
  }
  &:deep(.el-table th.el-table__cell) {
    background: var(--surface-base);
    font-family: var(--font-sans);
    font-size: 13px;
    font-weight: 600;
    color: var(--ink-muted);
    border-bottom: 1px solid var(--line);
  }
  &:deep(.el-table td.el-table__cell) {
    font-size: 13.5px;
    border-bottom: 1px solid var(--line);
    padding: 12px 12px;
  }
  &:deep(.el-table tr:hover > td.el-table__cell) {
    background: var(--surface-sunken);
  }
}
.cell-name {
  font-weight: 500;
  color: var(--ink-strong);
  font-size: 14px;
}
.cell-mono {
  font-size: 13.5px;
  color: var(--ink-strong);
}
.cell-time {
  font-size: 13px;
  color: var(--ink-muted);
}
.cell-empty {
  color: var(--ink-300);
  font-size: 12px;
}

/* 主导风格 pill */
.type-pill {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 13px;
  color: var(--ink-strong);
  font-weight: 500;
}
.tp-dot {
  width: 9px;
  height: 9px;
  border-radius: 50%;
}
.tp-sec {
  font-size: 11px;
  color: var(--ink-muted);
}

/* mini D/I/S/C */
.mini-scores {
  display: inline-flex;
  gap: 7px;
  font-size: 12px;
}
.ms-cell {
  opacity: 0.78;
  &.top {
    font-weight: 700;
    opacity: 1;
  }
}

/* 状态 pill */
.status-pill {
  display: inline-flex;
  align-items: center;
  padding: 2px 9px;
  border-radius: var(--radius-sm);
  font-size: 11.5px;
  font-weight: 500;
  border: 1px solid transparent;
  &.status-success {
    background: color-mix(in srgb, var(--success) 12%, transparent);
    color: var(--success);
    border-color: color-mix(in srgb, var(--success) 28%, transparent);
  }
  &.status-info {
    background: color-mix(in srgb, var(--brand-600) 8%, transparent);
    color: var(--brand-600);
    border-color: color-mix(in srgb, var(--brand-600) 24%, transparent);
  }
}
.rowbtn {
  background: transparent;
  border: 0;
  font-family: var(--font-sans);
  font-size: 13px;
  cursor: pointer;
  padding: 3px 6px;
  color: var(--brand-600);
  &:hover {
    color: var(--brand-700);
    text-decoration: underline;
    text-underline-offset: 2px;
  }
}
.rowbtn-danger {
  color: var(--danger);
  &:hover {
    color: var(--danger);
    text-decoration: underline;
    text-underline-offset: 2px;
  }
}

/* Drawer */
.dd-body {
  padding: 0 24px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}
.d-summary {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 14px 18px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}
.ds-row {
  display: grid;
  grid-template-columns: 90px 1fr;
  gap: 12px;
  align-items: baseline;
  font-size: 13px;
  color: var(--ink-body);
  &.ds-type-row {
    padding-top: 6px;
    border-top: 1px dashed var(--line);
    margin-top: 4px;
  }
}
.ds-label {
  font-size: 10px;
  letter-spacing: 0.16em;
  color: var(--ink-faint);
  font-weight: 600;
  text-transform: uppercase;
}
.ds-phone {
  margin-left: 6px;
  color: var(--ink-muted);
}
.ds-time {
  font-size: 12.5px;
  color: var(--ink-muted);
}
.ds-x {
  color: var(--ink-300);
  margin: 0 4px;
}
.ds-type {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}
.tp-badge {
  font-family: var(--font-mono);
  font-size: 11px;
  color: var(--ink-0);
  padding: 2px 8px;
  border-radius: 999px;
  font-weight: 600;
}
.ds-sec {
  color: var(--ink-muted);
  font-size: 12px;
}

/* 画像 */
.d-profile {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
  align-items: center;
}
.d-radar {
  width: 100%;
  height: 220px;
}
.d-bars {
  display: flex;
  flex-direction: column;
  gap: 9px;
}
.db-row {
  display: grid;
  grid-template-columns: 96px 1fr 30px;
  align-items: center;
  gap: 8px;
}
.db-lab {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  color: var(--ink-body);
}
.db-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
}
.db-track {
  height: 16px;
  background: var(--surface-sunken);
  border-radius: 5px;
  overflow: hidden;
}
.db-fill {
  display: block;
  height: 100%;
  border-radius: 5px;
  transition: width 0.6s ease;
}
.db-val {
  font-size: 13px;
  font-weight: 600;
  text-align: right;
  color: var(--ink-strong);
}
.d-inprogress {
  padding: 16px;
  background: var(--surface-sunken);
  border-radius: var(--radius-md);
  font-size: 13px;
  color: var(--ink-muted);
  text-align: center;
}

/* 逐组 */
.d-groups {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.dg-eyebrow {
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 600;
  color: var(--ink-strong);
  padding-bottom: 6px;
  border-bottom: 1px solid var(--line);
  margin-bottom: 4px;
}
.dg-item {
  display: grid;
  grid-template-columns: 28px 1fr;
  gap: 10px;
  padding: 10px 12px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  &.skipped {
    opacity: 0.5;
  }
}
.dg-no {
  font-size: 11px;
  font-weight: 600;
  color: var(--ink-strong);
  padding-top: 2px;
}
.dg-items {
  display: flex;
  flex-direction: column;
  gap: 5px;
}
.dgi {
  display: grid;
  grid-template-columns: 16px 1fr auto;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  &.least {
    opacity: 0.62;
  }
}
.dgi-dim {
  font-weight: 700;
  font-size: 11px;
}
.dgi-word {
  color: var(--ink-body);
}
.dgi-tag {
  font-size: 10.5px;
  font-weight: 700;
  letter-spacing: 0.06em;
  padding: 2px 9px;
  border-radius: 999px;
  white-space: nowrap;
  &.most {
    color: #024eba;
    background: rgb(2 78 186 / 0.1);
  }
  &.least {
    color: var(--ink-muted);
    background: var(--surface-sunken);
  }
}
.dd-footer {
  display: flex;
  justify-content: flex-end;
  padding: 0 24px 4px;
}

@media (max-width: 720px) {
  .dr-page {
    padding: 0 16px 48px;
  }
  .page-head {
    margin-left: -16px;
    margin-right: -16px;
  }
  .dr-hero {
    grid-template-columns: repeat(2, 1fr);
  }
  .eh-block .eh-num {
    font-size: 30px;
  }
  .d-profile {
    grid-template-columns: 1fr;
  }
  .dd-body {
    padding: 0 16px;
  }
  .dgi {
    grid-template-columns: 16px 1fr auto;
  }
}
</style>
