<script setup lang="ts">
// 「人事管理 → MBTI 测评记录」。端点 /api/mbti-admin/*(require_menu("hr"))。
//
// 视觉走门户共享组件(STYLE.md §5.6:PageHeader + MetricGrid + EmptyState),
// **不复制** disc-records.vue 的 `.page-head` 大标题 —— 那套已按 STYLE.md §2.1 退役,
// 新页面按现行规范写。
//
// ⚠️ 本页数据不得用于招聘 / 晋升 / 绩效判断,页面固定挂着服务端下发的声明。
import { ref, computed, onMounted } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { http } from "@/utils/http";
import PageHeader from "@/components/portal/PageHeader.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import { DIMENSIONS, POLES, typeMeta } from "@/views/mbti/interpretation";
import type { MbtiDim, MbtiLetter } from "@/api/mbti";

defineOptions({ name: "PortalAdminMbtiRecords" });

interface MbtiRecord {
  id: number;
  user_id: number | null;
  source: "employee" | "candidate";
  candidate_name: string;
  candidate_phone: string | null;
  started_at: string;
  submitted_at: string | null;
  duration_seconds: number | null;
  type_code: string | null;
  status: string;
}
interface MbtiDetailItem {
  no: number;
  dim: MbtiDim;
  left: { zh: string; en: string };
  right: { zh: string; en: string };
  value: number | null;
}
interface MbtiRecordDetail extends MbtiRecord {
  ip: string | null;
  user_agent: string | null;
  answered: number;
  total_items: number;
  raw: Record<MbtiDim, number>;
  letters: Record<MbtiDim, MbtiLetter>;
  percentages: Record<MbtiLetter, number>;
  borderline: Record<MbtiDim, boolean>;
  items: MbtiDetailItem[];
  attribution: string;
}

const loading = ref(false);
const list = ref<MbtiRecord[]>([]);
const truncated = ref(false);
const scanLimit = ref(0);
const attribution = ref("");
const loadError = ref("");

const filterSource = ref<"all" | "employee" | "candidate">("all");
const filterStatus = ref<"all" | "in_progress" | "submitted">("all");
const search = ref("");

async function load() {
  loading.value = true;
  loadError.value = "";
  try {
    const params = new URLSearchParams();
    if (filterSource.value !== "all") params.set("source", filterSource.value);
    if (filterStatus.value !== "all") params.set("status", filterStatus.value);
    const qs = params.toString();
    const resp = await http.request<{
      items: MbtiRecord[];
      truncated: boolean;
      limit: number;
      attribution: string;
    }>("get", `/api/mbti-admin/records${qs ? `?${qs}` : ""}`);
    list.value = resp.items;
    truncated.value = resp.truncated;
    scanLimit.value = resp.limit;
    attribution.value = resp.attribution;
  } catch (e: any) {
    loadError.value = e?.response?.data?.detail || e?.message || "加载失败";
  } finally {
    loading.value = false;
  }
}

// 姓名 / 手机 / 类型码在前端实时过滤(服务端已按来源与状态收窄)
const filtered = computed(() => {
  const kw = search.value.trim().toLowerCase();
  if (!kw) return list.value;
  return list.value.filter(
    r =>
      r.candidate_name.toLowerCase().includes(kw) ||
      (r.candidate_phone || "").includes(kw) ||
      (r.type_code || "").toLowerCase().includes(kw)
  );
});

const stats = computed(() => {
  const rows = list.value;
  const submitted = rows.filter(r => r.status === "submitted");
  // 出现次数最多的类型 —— 只在已交卷记录里数
  const counter = new Map<string, number>();
  for (const r of submitted) {
    if (r.type_code)
      counter.set(r.type_code, (counter.get(r.type_code) || 0) + 1);
  }
  let topType = "—";
  let topCount = 0;
  for (const [code, n] of counter) {
    if (n > topCount) {
      topType = code;
      topCount = n;
    }
  }
  return {
    total: rows.length,
    submitted: submitted.length,
    employee: rows.filter(r => r.source === "employee").length,
    topType,
    topCount
  };
});

// ---------- 详情抽屉 ----------
const drawerVisible = ref(false);
const drawerLoading = ref(false);
const detail = ref<MbtiRecordDetail | null>(null);

async function openDetail(row: MbtiRecord) {
  drawerVisible.value = true;
  drawerLoading.value = true;
  detail.value = null;
  try {
    detail.value = await http.request<MbtiRecordDetail>(
      "get",
      `/api/mbti-admin/records/${row.id}`
    );
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "加载详情失败");
    drawerVisible.value = false;
  } finally {
    drawerLoading.value = false;
  }
}

async function removeRecord(row: MbtiRecord) {
  try {
    await ElMessageBox.confirm(
      `确定删除「${row.candidate_name}」的这条测评记录?作答明细会一并删除,不可恢复。`,
      "删除记录",
      { confirmButtonText: "删除", cancelButtonText: "取消", type: "warning" }
    );
  } catch {
    return;
  }
  try {
    await http.request("delete", `/api/mbti-admin/records/${row.id}`);
    ElMessage.success("已删除");
    if (detail.value?.id === row.id) drawerVisible.value = false;
    await load();
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "删除失败");
  }
}

// ---------- 格式化 ----------
function fmtDateTime(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return "—";
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}
function fmtDuration(seconds: number | null): string {
  if (seconds == null) return "—";
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return m > 0 ? `${m} 分 ${s} 秒` : `${s} 秒`;
}
/** 该题作答倾向哪一边;null = 未作答 */
function itemSideText(it: MbtiDetailItem): string {
  if (it.value == null) return "未作答";
  if (it.value === 3) return "居中";
  return it.value < 3 ? it.left.zh : it.right.zh;
}

onMounted(load);
</script>

<template>
  <div v-loading="loading" class="mr-page">
    <PageHeader
      title="MBTI 测评记录"
      subtitle="员工自测与候选人公开链接的全部记录 · 仅供了解与沟通,不作人事判断依据"
    >
      <el-button @click="load">刷新</el-button>
    </PageHeader>

    <MetricGrid class="mr-metrics">
      <MetricCard label="全部记录" :value="stats.total" unit="条" />
      <MetricCard
        label="已交卷"
        :value="stats.submitted"
        unit="条"
        tone="brand"
      />
      <MetricCard label="员工自测" :value="stats.employee" unit="条" />
      <MetricCard
        label="最多的类型"
        :value="stats.topType"
        :caption="stats.topCount ? `${stats.topCount} 人` : '暂无'"
      />
    </MetricGrid>

    <div class="mr-tools">
      <el-radio-group v-model="filterSource" size="default" @change="load">
        <el-radio-button value="all">全部来源</el-radio-button>
        <el-radio-button value="employee">员工</el-radio-button>
        <el-radio-button value="candidate">候选人</el-radio-button>
      </el-radio-group>
      <el-radio-group v-model="filterStatus" size="default" @change="load">
        <el-radio-button value="all">全部状态</el-radio-button>
        <el-radio-button value="submitted">已交卷</el-radio-button>
        <el-radio-button value="in_progress">进行中</el-radio-button>
      </el-radio-group>
      <el-input
        v-model="search"
        class="mr-search"
        placeholder="搜索姓名 · 手机 · 类型码"
        clearable
      />
    </div>

    <div v-if="loadError" class="mr-error">
      <span>{{ loadError }}</span>
      <button type="button" class="mr-retry" @click="load">重试</button>
    </div>

    <div v-else-if="truncated" class="mr-note">
      只返回了最近 {{ scanLimit }} 条,更早的记录没有纳入;请用来源 /
      状态收窄范围。
    </div>

    <EmptyState
      v-if="!loading && !loadError && filtered.length === 0"
      icon="ri/compass-3-line"
      title="还没有测评记录"
      description="员工在「在线考试 → 性格测评」自测,或候选人通过工具页的公开链接作答后,记录会出现在这里"
    />

    <el-table
      v-else-if="!loadError"
      :data="filtered"
      class="mr-table"
      @row-click="openDetail"
    >
      <el-table-column prop="candidate_name" label="姓名" min-width="110" />
      <el-table-column label="来源" width="90">
        <template #default="{ row }">
          <span
            :class="[
              'mr-badge',
              row.source === 'employee' ? 'tone-brand' : 'tone-muted'
            ]"
          >
            {{ row.source === "employee" ? "员工" : "候选人" }}
          </span>
        </template>
      </el-table-column>
      <el-table-column label="类型" width="110">
        <template #default="{ row }">
          <span v-if="row.type_code" class="mr-type mono">{{
            row.type_code
          }}</span>
          <span v-else class="mr-dash">—</span>
        </template>
      </el-table-column>
      <el-table-column label="型号称呼" min-width="120">
        <template #default="{ row }">
          {{ typeMeta(row.type_code)?.nickname || "—" }}
        </template>
      </el-table-column>
      <el-table-column label="手机" min-width="130">
        <template #default="{ row }">
          <span class="mono">{{ row.candidate_phone || "—" }}</span>
        </template>
      </el-table-column>
      <el-table-column label="提交时间" min-width="150">
        <template #default="{ row }">
          <span class="mono">{{ fmtDateTime(row.submitted_at) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="用时" width="110">
        <template #default="{ row }">
          <span class="mono">{{ fmtDuration(row.duration_seconds) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="状态" width="96">
        <template #default="{ row }">
          <span
            :class="[
              'mr-badge',
              row.status === 'submitted' ? 'tone-success' : 'tone-warning'
            ]"
          >
            {{ row.status === "submitted" ? "已交卷" : "进行中" }}
          </span>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="90" align="right">
        <template #default="{ row }">
          <el-button link type="danger" @click.stop="removeRecord(row)">
            删除
          </el-button>
        </template>
      </el-table-column>
    </el-table>

    <p v-if="attribution" class="mr-attribution">{{ attribution }}</p>

    <!-- ---------- 详情抽屉 ---------- -->
    <el-drawer v-model="drawerVisible" size="580px" title="测评详情">
      <div v-loading="drawerLoading" class="mr-drawer">
        <template v-if="detail">
          <div class="dt-head">
            <div class="dt-type mono">{{ detail.type_code || "—" }}</div>
            <div class="dt-head-text">
              <div class="dt-name">
                {{ detail.candidate_name }}
                <span class="mr-badge tone-muted">
                  {{ detail.source === "employee" ? "员工" : "候选人" }}
                </span>
              </div>
              <div class="dt-nick">
                {{ typeMeta(detail.type_code)?.nickname || "未交卷" }}
              </div>
              <div class="dt-sub mono">
                {{ fmtDateTime(detail.submitted_at) }} ·
                {{ fmtDuration(detail.duration_seconds) }} ·
                {{ detail.answered }}/{{ detail.total_items }} 题
              </div>
            </div>
          </div>

          <div class="dt-axes">
            <div v-for="d in DIMENSIONS" :key="d.dim" class="dt-axis">
              <div class="ax-label">
                <span class="mono">{{ d.low }}</span>
                <span class="ax-title">{{ d.title }}</span>
                <span class="mono">{{ d.high }}</span>
              </div>
              <div class="ax-track">
                <i class="ax-mid" aria-hidden="true" />
                <i
                  class="ax-pin"
                  :style="{ left: detail.percentages[d.high] + '%' }"
                />
              </div>
              <div class="ax-foot mono">
                {{ POLES[d.low].name }} {{ detail.percentages[d.low] }}% ·
                {{ POLES[d.high].name }} {{ detail.percentages[d.high] }}% ·
                原始分 {{ detail.raw[d.dim] }}
                <span v-if="detail.borderline[d.dim]" class="ax-warn"
                  >接近临界</span
                >
              </div>
            </div>
          </div>

          <div class="dt-items-head">逐题作答</div>
          <div class="dt-items">
            <div
              v-for="it in detail.items"
              :key="it.no"
              class="dt-item"
              :class="{ unanswered: it.value == null }"
            >
              <span class="it-no mono">{{ it.no }}</span>
              <span class="it-dim mono">{{ it.dim }}</span>
              <span class="it-text">{{ it.left.zh }} ←→ {{ it.right.zh }}</span>
              <span class="it-pick">{{ itemSideText(it) }}</span>
              <span class="it-val mono">{{ it.value ?? "—" }}</span>
            </div>
          </div>

          <p class="mr-attribution">{{ detail.attribution }}</p>
        </template>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
.mr-page {
  padding: 0 48px 64px;
  min-height: 100%;
}
.mono {
  font-family: var(--font-mono);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}
.mr-metrics {
  margin-bottom: 16px;
}
.mr-tools {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}
.mr-search {
  width: 260px;
}
.mr-table {
  width: 100%;
  font-size: 13.5px;
  :deep(.el-table__row) {
    cursor: pointer;
  }
}
.mr-type {
  font-size: 14.5px;
  font-weight: 600;
  letter-spacing: 0.05em;
  color: var(--brand-600);
}
.mr-dash {
  color: var(--ink-faint);
}
.mr-badge {
  display: inline-block;
  padding: 2px 9px;
  border-radius: calc(var(--radius-lg) + 2px);
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
}
.tone-muted {
  color: var(--ink-muted);
  background: var(--surface-sunken);
}
.tone-brand {
  color: var(--brand-600);
  background: color-mix(in srgb, var(--brand-600) 10%, transparent);
}
.tone-success {
  color: var(--success);
  background: color-mix(in srgb, var(--success) 12%, transparent);
}
.tone-warning {
  color: var(--warning);
  background: color-mix(in srgb, var(--warning) 14%, transparent);
}
.mr-note,
.mr-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 14px;
  margin-bottom: 14px;
  border-radius: 0 10px 10px 0;
  font-size: 13.5px;
  color: var(--ink-body);
}
.mr-note {
  background: color-mix(in srgb, var(--warning) 8%, transparent);
  border-left: 3px solid var(--warning);
}
.mr-error {
  background: color-mix(in srgb, var(--danger) 8%, transparent);
  border-left: 3px solid var(--danger);
}
.mr-retry {
  flex: none;
  padding: 4px 12px;
  border: 1px solid color-mix(in srgb, var(--danger) 40%, transparent);
  border-radius: 8px;
  background: transparent;
  font-size: 13.5px;
  color: var(--danger);
  cursor: pointer;
}
.mr-attribution {
  margin: 16px 0 0;
  font-size: 13.5px;
  line-height: 1.8;
  color: var(--ink-faint);
}

/* ---------- 抽屉 ---------- */
.mr-drawer {
  min-height: 200px;
  padding-bottom: 24px;
}
.dt-head {
  display: flex;
  align-items: center;
  gap: 18px;
  padding-bottom: 18px;
  border-bottom: 1px solid var(--line);
}
.dt-type {
  font-size: 36px;
  font-weight: 700;
  letter-spacing: 0.05em;
  color: var(--brand-600);
  line-height: 1;
}
.dt-head-text {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}
.dt-name {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 15px;
  font-weight: 600;
  color: var(--ink-strong);
}
.dt-nick {
  font-size: 13.5px;
  color: var(--ink-muted);
}
.dt-sub {
  font-size: 13px;
  color: var(--ink-faint);
}
.dt-axes {
  padding: 18px 0;
  border-bottom: 1px solid var(--line);
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.ax-label {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  font-size: 14px;
  font-weight: 600;
  color: var(--brand-600);
}
.ax-title {
  flex: 1;
  text-align: center;
  font-weight: 400;
  color: var(--ink-muted);
  font-size: 13.5px;
}
.ax-track {
  position: relative;
  height: 8px;
  margin-top: 6px;
  border-radius: 4px;
  background: var(--surface-sunken);
}
.ax-mid {
  position: absolute;
  left: 50%;
  top: -3px;
  bottom: -3px;
  width: 1px;
  background: var(--line-strong);
}
.ax-pin {
  position: absolute;
  top: 50%;
  width: 14px;
  height: 14px;
  margin-left: -7px;
  transform: translateY(-50%);
  border-radius: 50%;
  background: var(--surface-panel);
  border: 3px solid var(--brand-600);
}
.ax-foot {
  margin-top: 6px;
  font-size: 13px;
  color: var(--ink-muted);
}
.ax-warn {
  margin-left: 8px;
  color: var(--warning);
}
.dt-items-head {
  margin: 18px 0 10px;
  font-size: 14px;
  font-weight: 600;
  color: var(--ink-strong);
}
.dt-items {
  border: 1px solid var(--line);
  border-radius: 12px;
  overflow: hidden;
}
.dt-item {
  display: grid;
  grid-template-columns: 28px 34px 1fr auto 24px;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  border-bottom: 1px solid var(--line);
  font-size: 13.5px;
  color: var(--ink-body);
  &:last-child {
    border-bottom: 0;
  }
  &.unanswered {
    color: var(--ink-faint);
  }
}
.it-no,
.it-dim {
  font-size: 12px;
  color: var(--ink-faint);
}
.it-text {
  min-width: 0;
  overflow-wrap: anywhere;
}
.it-pick {
  font-weight: 600;
  color: var(--ink-strong);
  white-space: nowrap;
}
.it-val {
  text-align: right;
  color: var(--brand-600);
  font-weight: 600;
}

@media (max-width: 760px) {
  .mr-page {
    padding: 0 16px 48px;
  }
  .mr-search {
    width: 100%;
  }
  :deep(.el-button) {
    min-height: 44px;
  }
}
</style>
