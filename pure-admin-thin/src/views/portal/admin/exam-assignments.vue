<script setup lang="ts">
import { ref, computed, onMounted, watch } from "vue";
import { useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  assignmentsApi,
  type AssignmentBatchDetail,
  type AssignmentBatchListItem,
  type AssignmentBatchPreview,
  type AssignmentOptions
} from "@/api/exam";
import PageHeader from "@/components/portal/PageHeader.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import { apiErrorInfo } from "./examAdminErrors";
import {
  ASSIGNMENT_STATUS_OPTIONS,
  aggregatePassed,
  assignmentStatusMeta,
  blockedReasonLabel,
  completionRateText,
  passRateText,
  passedCaptionText,
  scoredCountText
} from "./examAssignmentStatus";

defineOptions({ name: "PortalAdminExamAssignments" });

const router = useRouter();

// ============ 批次列表 ============
const batches = ref<AssignmentBatchListItem[]>([]);
const loading = ref(false);
const filterPaperId = ref<number | null>(null);
const filterStatus = ref<string>("");

async function loadBatches() {
  loading.value = true;
  try {
    batches.value = await assignmentsApi.listBatches({
      paper_id: filterPaperId.value ?? undefined,
      status: filterStatus.value || undefined
    });
  } catch (e) {
    ElMessage.error(apiErrorInfo(e, "加载指派批次失败").message);
  } finally {
    loading.value = false;
  }
}

const filterActive = computed(
  () => filterPaperId.value !== null || filterStatus.value !== ""
);
function clearFilters() {
  filterPaperId.value = null;
  filterStatus.value = "";
}
watch([filterPaperId, filterStatus], loadBatches);

// ============ 选项(可指派试卷 / 员工 / 部门)============
const options = ref<AssignmentOptions>({
  papers: [],
  employees: [],
  departments: []
});
async function loadOptions() {
  try {
    options.value = await assignmentsApi.options();
  } catch (e) {
    ElMessage.error(apiErrorInfo(e, "加载指派选项失败").message);
  }
}

// 试卷筛选项 = 可指派试卷 ∪ 现有批次自己的试卷。
// options.papers 只有「启用 + 受众员工/通用」的卷,但批次建好后试卷可能被停用或改成面试卷 ——
// 那些批次仍留在列表里,只用 options.papers 喂下拉的话它们就永远筛不出来了。
// (新建表单仍然只用 options.papers,不能拿停用卷去指派。)
const paperFilterOptions = computed(() => {
  const byId = new Map<number, string>(
    options.value.papers.map(p => [p.id, p.name])
  );
  for (const b of batches.value) {
    if (!byId.has(b.paper_id))
      byId.set(b.paper_id, b.paper_name || `#${b.paper_id}`);
  }
  return [...byId].map(([id, name]) => ({ id, name }));
});

onMounted(() => {
  loadBatches();
  loadOptions();
});

// ============ 顶部指标(设计 §6.7 口径)============
// 应考/已提交/逾期是可加的整数;已通过按 aggregatePassed —— 未设及格线的批次不按 0 计入。
const totals = computed(() => {
  const list = batches.value;
  const sum = (pick: (b: AssignmentBatchListItem) => number) =>
    list.reduce((acc, b) => acc + pick(b), 0);
  const { passed, noPassLineBatches } = aggregatePassed(list);
  return {
    applicable: sum(b => b.metrics.applicable_count),
    submitted: sum(b => b.metrics.submitted_count),
    graded: sum(b => b.metrics.graded_count),
    overdue: sum(b => b.metrics.overdue_count),
    passed,
    noPassLineBatches
  };
});

const submittedCaption = computed(() => {
  const { applicable, submitted } = totals.value;
  if (!applicable) return "暂无应考人数";
  return `完成率 ${Math.round((submitted / applicable) * 100)}%`;
});

// 「已通过」caption —— 口径必须自解释,不能让读者把「—」误读成 0;
// 一个批次都没有时也不能张口就说「批次均未设及格线」(见 passedCaptionText)
const passedCaption = computed(() =>
  passedCaptionText({
    batchCount: batches.value.length,
    passed: totals.value.passed,
    noPassLineBatches: totals.value.noPassLineBatches,
    gradedCount: totals.value.graded
  })
);

// ============ 批次详情抽屉 ============
const detailVisible = ref(false);
const detailLoading = ref(false);
const detail = ref<AssignmentBatchDetail | null>(null);
const currentBatchId = ref<number | null>(null);
// 名单筛选走后端(GET /assignment-batches/{id} 的 status/department_id/keyword 参数)
const rosterStatus = ref<string>("");
const rosterDeptId = ref<number | null>(null);
const rosterKeyword = ref("");

async function loadDetail() {
  if (currentBatchId.value === null) return;
  detailLoading.value = true;
  try {
    detail.value = await assignmentsApi.getBatch(currentBatchId.value, {
      status: rosterStatus.value || undefined,
      department_id: rosterDeptId.value ?? undefined,
      keyword: rosterKeyword.value.trim() || undefined
    });
  } catch (e) {
    ElMessage.error(apiErrorInfo(e, "加载批次详情失败").message);
  } finally {
    detailLoading.value = false;
  }
}

function openDetail(row: AssignmentBatchListItem) {
  currentBatchId.value = row.id;
  detail.value = null;
  rosterStatus.value = "";
  rosterDeptId.value = null;
  rosterKeyword.value = "";
  detailVisible.value = true;
  loadDetail();
}
watch([rosterStatus, rosterDeptId], () => {
  if (detailVisible.value) loadDetail();
});

async function cancelBatch(row: AssignmentBatchListItem) {
  try {
    await ElMessageBox.confirm(
      `确定取消「${row.paper_name}」这一批指派?取消后该批次不能再新开考,已在进行中的答卷仍可续答。`,
      "取消指派批次",
      {
        type: "warning",
        confirmButtonText: "取消整批",
        cancelButtonText: "返回",
        confirmButtonClass: "el-button--danger"
      }
    );
  } catch {
    return; // 用户放弃
  }
  try {
    await assignmentsApi.cancelBatch(row.id);
    ElMessage.success("已取消该批次");
    await loadBatches();
    if (detailVisible.value && currentBatchId.value === row.id)
      await loadDetail();
  } catch (e) {
    ElMessage.error(apiErrorInfo(e, "取消失败").message);
  }
}

async function cancelOne(assignmentId: number, userName: string) {
  try {
    await ElMessageBox.confirm(
      `确定取消「${userName}」的这条指派?`,
      "取消个人指派",
      {
        type: "warning",
        confirmButtonText: "取消指派",
        cancelButtonText: "返回",
        confirmButtonClass: "el-button--danger"
      }
    );
  } catch {
    return;
  }
  try {
    await assignmentsApi.cancelAssignment(assignmentId);
    ElMessage.success("已取消该员工的指派");
    await Promise.all([loadDetail(), loadBatches()]);
  } catch (e) {
    ElMessage.error(apiErrorInfo(e, "取消失败").message);
  }
}

// ============ 新建指派抽屉 ============
const createVisible = ref(false);
const creating = ref(false);
const createForm = ref<{
  paper_id: number | null;
  user_ids: number[];
  department_ids: number[];
  due_at: string | null;
}>({ paper_id: null, user_ids: [], department_ids: [], due_at: null });
// 后端 create 返回的权威展开结果(applicable_count / overlap_deduped_count)
const createResult = ref<{
  paperName: string;
  applicable: number;
  deduped: number;
} | null>(null);

function openCreate() {
  createForm.value = {
    paper_id: null,
    user_ids: [],
    department_ids: [],
    due_at: null
  };
  createResult.value = null;
  resetPreview();
  createVisible.value = true;
  if (!options.value.papers.length) loadOptions();
}

// ============ 提交前预览(POST /assignment-batches/preview,只读)============
// 展开人数 / 去重数 / 同卷未完成全部由后端算。前端拿不到「部门 → 成员」映射
// (/assignment-options 只有两张平铺的表),所以绝不自行展开或估算这些数字。
const preview = ref<AssignmentBatchPreview | null>(null);
const previewing = ref(false);
const previewError = ref(""); // 真实错误(受众不符 400 / 卷不存在 404);「展开 0 人」不走这里
let previewSeq = 0; // 请求序号:乱序返回时丢弃过期响应
let previewTimer: ReturnType<typeof setTimeout> | undefined;

const hasSelection = computed(
  () =>
    createForm.value.paper_id !== null &&
    (createForm.value.user_ids.length > 0 ||
      createForm.value.department_ids.length > 0)
);

function resetPreview() {
  clearTimeout(previewTimer);
  previewSeq++; // 让在途响应作废
  preview.value = null;
  previewError.value = "";
  previewing.value = false;
}

async function runPreview() {
  if (!hasSelection.value || createForm.value.paper_id === null) {
    resetPreview();
    return;
  }
  const seq = ++previewSeq;
  previewing.value = true;
  try {
    const res = await assignmentsApi.previewBatch({
      paper_id: createForm.value.paper_id,
      user_ids: createForm.value.user_ids,
      department_ids: createForm.value.department_ids,
      due_at: createForm.value.due_at
    });
    if (seq !== previewSeq) return; // 已有更新的请求在跑,丢弃这份
    preview.value = res;
    previewError.value = "";
  } catch (e) {
    if (seq !== previewSeq) return;
    preview.value = null;
    previewError.value = apiErrorInfo(e, "预览失败").message;
  } finally {
    if (seq === previewSeq) previewing.value = false;
  }
}

// 选择一变,旧数字立刻作废(不能让过期人数停在屏幕上冒充当前选择),防抖 300ms 再问后端。
// due_at 不影响展开结果,不进依赖。
watch(
  () => [
    createForm.value.paper_id,
    createForm.value.user_ids,
    createForm.value.department_ids
  ],
  () => {
    clearTimeout(previewTimer);
    previewSeq++;
    preview.value = null;
    previewError.value = "";
    previewing.value = hasSelection.value;
    previewTimer = setTimeout(runPreview, 300);
  },
  { deep: true }
);

// 预览已明确展开 0 人时不放行 —— 后端也会 400,提前挡住少跑一趟
const canSubmitCreate = computed(
  () => hasSelection.value && preview.value?.applicable_count !== 0
);

async function submitCreate() {
  if (!canSubmitCreate.value || createForm.value.paper_id === null) return;
  creating.value = true;
  try {
    const res = await assignmentsApi.createBatch({
      paper_id: createForm.value.paper_id,
      user_ids: createForm.value.user_ids,
      department_ids: createForm.value.department_ids,
      due_at: createForm.value.due_at
    });
    createResult.value = {
      paperName:
        options.value.papers.find(p => p.id === res.paper_id)?.name ?? "",
      applicable: res.applicable_count,
      deduped: res.overlap_deduped_count
    };
    ElMessage.success(`已创建指派,应考 ${res.applicable_count} 人`);
    await loadBatches();
  } catch (e) {
    // 400 = 空指派/受众不符/试卷停用(str detail);409 = 资格冲突(detail.code + detail.message)
    ElMessage.error(apiErrorInfo(e, "创建指派失败").message);
  } finally {
    creating.value = false;
  }
}

// ============ 追溯答卷(设计 §8.2 答卷入口 / §13.2 验收)============
// 批次指标 / 名单里的人 → 答题记录页,带上后端 /attempts 已有的 batch_id / assignment_id 过滤参数。
// 只在确实有答卷时给入口(started_count / attempts_used 为 0 时点过去必然是空列表)。
function openAttempts(query: { batch_id: number } | { assignment_id: number }) {
  router.push({ path: "/portal/admin/exam-attempts", query });
}

// ============ 展示 ============
function fmtDate(s: string | null): string {
  if (!s) return "—";
  return new Date(s).toLocaleString("zh-CN", { hour12: false });
}
function fmtDateShort(s: string | null): string {
  if (!s) return "不限";
  return new Intl.DateTimeFormat("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false
  }).format(new Date(s));
}
function batchStatusLabel(status: string): string {
  return status === "canceled" ? "已取消" : "进行中";
}
</script>

<template>
  <div v-loading="loading" class="xa-page">
    <PageHeader
      title="考试指派"
      subtitle="按员工 / 部门把员工卷指派下去,并追踪完成率"
    >
      <el-button @click="loadBatches">刷新</el-button>
      <el-button type="primary" @click="openCreate">新建指派</el-button>
    </PageHeader>

    <!-- ============== 指标(设计 §6.7 口径) ============== -->
    <MetricGrid class="xa-metrics">
      <MetricCard
        label="应考"
        :value="totals.applicable"
        unit="人"
        :caption="`共 ${batches.length} 个批次`"
      />
      <MetricCard
        label="已提交"
        :value="totals.submitted"
        unit="人"
        :caption="submittedCaption"
      />
      <!-- 未设及格线时是「—」+ 说明,绝不显示 0 / 0% -->
      <MetricCard
        label="已通过"
        :value="totals.passed === null ? '—' : totals.passed"
        :unit="totals.passed === null ? undefined : '人'"
        :caption="passedCaption"
        :tone="totals.passed === null ? 'default' : 'success'"
      />
      <MetricCard
        label="逾期未提交"
        :value="totals.overdue"
        unit="人"
        :caption="totals.overdue > 0 ? '已过截止日' : '无逾期'"
        :tone="totals.overdue > 0 ? 'danger' : 'default'"
      />
    </MetricGrid>

    <!-- ============== 工具栏 ============== -->
    <div class="xa-tools">
      <el-select
        v-model="filterPaperId"
        placeholder="全部试卷"
        class="xa-select"
        clearable
      >
        <el-option
          v-for="p in paperFilterOptions"
          :key="p.id"
          :label="p.name"
          :value="p.id"
        />
      </el-select>
      <el-select
        v-model="filterStatus"
        placeholder="全部状态"
        class="xa-select"
      >
        <el-option label="全部状态" value="" />
        <el-option label="进行中" value="active" />
        <el-option label="已取消" value="canceled" />
      </el-select>
      <el-button v-if="filterActive" link type="primary" @click="clearFilters">
        清除筛选
      </el-button>
    </div>

    <!-- ============== 批次表格 ============== -->
    <EmptyState
      v-if="!batches.length && !loading"
      icon="ph/tray"
      title="还没有指派批次"
      :description="
        filterActive
          ? '当前筛选下没有批次,试着清除筛选条件'
          : '点击「新建指派」把员工卷指派给员工或部门'
      "
    >
      <el-button v-if="filterActive" @click="clearFilters">清除筛选</el-button>
      <el-button v-else type="primary" @click="openCreate">新建指派</el-button>
    </EmptyState>

    <section v-else class="xa-list">
      <el-table :data="batches" class="xa-table">
        <el-table-column label="试卷" min-width="180">
          <template #default="{ row }">
            <span class="cell-name">{{ row.paper_name || "—" }}</span>
          </template>
        </el-table-column>
        <!-- 目标摘要:建批次时冻结的选择(员工 / 部门),不是展开后的名单 -->
        <el-table-column label="目标摘要" min-width="170">
          <template #default="{ row }">
            <span :class="row.target_summary ? 'cell-target' : 'cell-empty'">
              {{ row.target_summary || "—" }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="截止" width="130">
          <template #default="{ row }">
            <span class="cell-time mono">{{ fmtDateShort(row.due_at) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <span
              class="pill"
              :class="row.status === 'canceled' ? 'tone-default' : 'tone-brand'"
            >
              {{ batchStatusLabel(row.status) }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="应考" width="80" align="right">
          <template #default="{ row }">
            <span class="cell-num mono">{{
              row.metrics.applicable_count
            }}</span>
          </template>
        </el-table-column>
        <el-table-column label="已提交" width="90" align="right">
          <template #default="{ row }">
            <span class="cell-num mono">{{ row.metrics.submitted_count }}</span>
          </template>
        </el-table-column>
        <el-table-column label="已判分" width="90" align="right">
          <template #default="{ row }">
            <span class="cell-num mono">{{ row.metrics.graded_count }}</span>
          </template>
        </el-table-column>
        <!-- 通过 / 未通过:未设及格线时是「—」,不是 0(与通过率同一套 null 纪律) -->
        <el-table-column label="通过" width="80" align="right">
          <template #default="{ row }">
            <span
              :class="
                row.metrics.passed_count === null
                  ? 'cell-empty mono'
                  : 'cell-num mono'
              "
            >
              {{ scoredCountText(row.metrics.passed_count) }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="未通过" width="90" align="right">
          <template #default="{ row }">
            <span
              :class="
                row.metrics.failed_count === null
                  ? 'cell-empty mono'
                  : 'cell-num mono'
              "
            >
              {{ scoredCountText(row.metrics.failed_count) }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="完成率" width="90" align="right">
          <template #default="{ row }">
            <span class="cell-num mono">{{
              completionRateText(row.metrics)
            }}</span>
          </template>
        </el-table-column>
        <!-- 通过率:未设及格线 / 暂无判分 是中文说明,用 sans 不用 mono -->
        <el-table-column label="通过率" width="110" align="right">
          <template #default="{ row }">
            <span
              :class="
                row.metrics.pass_rate === null ? 'cell-note' : 'cell-num mono'
              "
            >
              {{ passRateText(row.metrics) }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="逾期" width="80" align="right">
          <template #default="{ row }">
            <span
              :class="
                row.metrics.overdue_count > 0
                  ? 'cell-num mono danger'
                  : 'cell-empty mono'
              "
            >
              {{ row.metrics.overdue_count || "—" }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="创建时间" width="150">
          <template #default="{ row }">
            <span class="cell-time mono">{{
              fmtDateShort(row.created_at)
            }}</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="190" fixed="right">
          <template #default="{ row }">
            <button class="rowbtn" type="button" @click="openDetail(row)">
              详情
            </button>
            <!-- 一份答卷都没有的批次不给入口 —— 点过去只会是空列表 -->
            <button
              v-if="row.metrics.started_count > 0"
              class="rowbtn"
              type="button"
              @click="openAttempts({ batch_id: row.id })"
            >
              答卷
            </button>
            <button
              v-if="row.status !== 'canceled'"
              class="rowbtn rowbtn-danger"
              type="button"
              @click="cancelBatch(row)"
            >
              取消批次
            </button>
          </template>
        </el-table-column>
      </el-table>
    </section>

    <!-- ============== 批次详情抽屉 ============== -->
    <el-drawer
      v-model="detailVisible"
      :title="detail ? `${detail.paper_name} · 指派详情` : '指派详情'"
      direction="rtl"
      size="760px"
    >
      <div v-loading="detailLoading" class="dr-body">
        <template v-if="detail">
          <section class="d-summary">
            <div class="ds-row">
              <span class="ds-label">试卷</span>
              <span>{{ detail.paper_name || "—" }}</span>
            </div>
            <div class="ds-row">
              <span class="ds-label">截止时间</span>
              <span class="mono">{{ fmtDate(detail.due_at) }}</span>
            </div>
            <div class="ds-row">
              <span class="ds-label">创建时间</span>
              <span class="mono">{{ fmtDate(detail.created_at) }}</span>
            </div>
            <div class="ds-row">
              <span class="ds-label">批次状态</span>
              <span
                class="pill"
                :class="
                  detail.status === 'canceled' ? 'tone-default' : 'tone-brand'
                "
              >
                {{ batchStatusLabel(detail.status) }}
              </span>
            </div>
          </section>

          <section class="d-metrics">
            <div class="dm-cell">
              <span class="dm-label">应考</span>
              <b class="dm-num mono">{{ detail.metrics.applicable_count }}</b>
            </div>
            <div class="dm-cell">
              <span class="dm-label">已开始</span>
              <b class="dm-num mono">{{ detail.metrics.started_count }}</b>
            </div>
            <div class="dm-cell">
              <span class="dm-label">已提交</span>
              <b class="dm-num mono">{{ detail.metrics.submitted_count }}</b>
            </div>
            <div class="dm-cell">
              <span class="dm-label">已判分</span>
              <b class="dm-num mono">{{ detail.metrics.graded_count }}</b>
            </div>
            <div class="dm-cell">
              <span class="dm-label">未参加</span>
              <b class="dm-num mono">{{ detail.metrics.not_started_count }}</b>
            </div>
            <div class="dm-cell">
              <span class="dm-label">逾期未提交</span>
              <b
                class="dm-num mono"
                :class="{ danger: detail.metrics.overdue_count > 0 }"
              >
                {{ detail.metrics.overdue_count }}
              </b>
            </div>
            <div class="dm-cell">
              <span class="dm-label">完成率</span>
              <b class="dm-num mono">{{
                completionRateText(detail.metrics)
              }}</b>
            </div>
            <div class="dm-cell">
              <span class="dm-label">通过率</span>
              <!-- 未设及格线 → 中文说明,不是 0% -->
              <b
                :class="
                  detail.metrics.pass_rate === null ? 'dm-note' : 'dm-num mono'
                "
              >
                {{ passRateText(detail.metrics) }}
              </b>
            </div>
          </section>

          <!-- 名单筛选(走后端参数) -->
          <div class="d-filters">
            <el-select
              v-model="rosterStatus"
              class="df-select"
              placeholder="全部状态"
            >
              <el-option
                v-for="opt in ASSIGNMENT_STATUS_OPTIONS"
                :key="opt.value"
                :label="opt.label"
                :value="opt.value"
              />
            </el-select>
            <el-select
              v-model="rosterDeptId"
              class="df-select"
              placeholder="全部部门"
              clearable
              filterable
            >
              <el-option
                v-for="d in options.departments"
                :key="d.id"
                :label="d.name"
                :value="d.id"
              />
            </el-select>
            <el-input
              v-model="rosterKeyword"
              class="df-input"
              placeholder="按姓名搜索"
              clearable
              @keyup.enter="loadDetail"
              @clear="loadDetail"
            />
            <el-button @click="loadDetail">查询</el-button>
          </div>

          <!-- 名单:每人派生状态(设计 §6.6 九态) -->
          <section class="d-roster">
            <div v-if="!detail.roster.length" class="d-roster-empty">
              没有符合筛选条件的员工
            </div>
            <!--
              取消口径统一走后端派生态 item.status(= 整批取消 或 个人取消),
              不看 item.canceled(只是个人 canceled_at)—— 否则整批取消后这一行会自相矛盾:
              pill 写着「已取消」,却既不置灰又还挂着一个能点的「取消指派」。
              item.canceled 只用来区分**文案**(个人取消 / 随批次取消)。
            -->
            <article
              v-for="item in detail.roster"
              :key="item.assignment_id"
              class="dr-item"
              :class="{ canceled: item.status === 'canceled' }"
            >
              <div class="dri-main">
                <span class="dri-name">{{
                  item.user_name || `#${item.user_id}`
                }}</span>
                <span
                  class="pill"
                  :class="`tone-${assignmentStatusMeta(item.status).tone}`"
                >
                  {{ assignmentStatusMeta(item.status).label }}
                </span>
              </div>
              <div class="dri-meta">
                <span>
                  已考
                  <b class="mono">{{ item.attempts_used }}</b>
                  次<template v-if="item.attempts_remaining !== null">
                    · 剩
                    <b class="mono">{{ item.attempts_remaining }}</b>
                    次</template
                  ><template v-else> · 不限次数</template>
                </span>
                <span v-if="item.effective_score !== null">
                  有效成绩 <b class="mono">{{ item.effective_score }}</b>
                </span>
                <span v-if="item.next_attempt_at">
                  可重考于
                  <b class="mono">{{ fmtDate(item.next_attempt_at) }}</b>
                </span>
              </div>
              <div v-if="item.blocked_reason" class="dri-blocked">
                {{ blockedReasonLabel(item.blocked_reason) }}
              </div>
              <div class="dri-actions">
                <button
                  v-if="item.attempts_used > 0"
                  class="rowbtn"
                  type="button"
                  @click="openAttempts({ assignment_id: item.assignment_id })"
                >
                  答卷
                </button>
                <button
                  v-if="item.status !== 'canceled'"
                  class="rowbtn rowbtn-danger"
                  type="button"
                  @click="cancelOne(item.assignment_id, item.user_name)"
                >
                  取消指派
                </button>
                <span v-else class="dri-canceled-flag">
                  {{ item.canceled ? "已取消" : "随批次取消" }}
                </span>
              </div>
            </article>
          </section>
        </template>
      </div>
    </el-drawer>

    <!-- ============== 新建指派抽屉 ============== -->
    <el-drawer
      v-model="createVisible"
      title="新建指派"
      direction="rtl"
      size="560px"
    >
      <div class="dr-body">
        <!-- 创建成功后:展示后端权威展开结果 -->
        <section v-if="createResult" class="c-result">
          <div class="cr-title">已创建指派批次</div>
          <div class="cr-row">
            <span class="cr-label">试卷</span>
            <span>{{ createResult.paperName }}</span>
          </div>
          <div class="cr-row">
            <span class="cr-label">展开人数</span>
            <span
              ><b class="mono">{{ createResult.applicable }}</b> 人应考</span
            >
          </div>
          <div class="cr-row">
            <span class="cr-label">去重人数</span>
            <span>
              <b class="mono">{{ createResult.deduped }}</b> 人
              <span class="cr-hint">(显式员工与部门展开重叠,已自动去重)</span>
            </span>
          </div>
          <div class="cr-actions">
            <el-button type="primary" @click="createVisible = false"
              >完成</el-button
            >
            <el-button @click="openCreate">继续新建</el-button>
          </div>
        </section>

        <template v-else>
          <div class="c-field">
            <label class="c-label">试卷<span class="c-req">*</span></label>
            <el-select
              v-model="createForm.paper_id"
              class="c-control"
              placeholder="选择员工卷"
              filterable
            >
              <el-option
                v-for="p in options.papers"
                :key="p.id"
                :label="p.name"
                :value="p.id"
              />
            </el-select>
            <p class="c-hint">只列出启用且受众为「员工 / 通用」的试卷</p>
          </div>

          <div class="c-field">
            <label class="c-label">指定员工</label>
            <el-select
              v-model="createForm.user_ids"
              class="c-control"
              placeholder="按姓名搜索并选择"
              multiple
              filterable
              collapse-tags
              collapse-tags-tooltip
            >
              <el-option
                v-for="u in options.employees"
                :key="u.id"
                :label="`${u.full_name}(${u.username})`"
                :value="u.id"
              />
            </el-select>
          </div>

          <div class="c-field">
            <label class="c-label">指定部门</label>
            <el-select
              v-model="createForm.department_ids"
              class="c-control"
              placeholder="选择部门(含所有子部门成员)"
              multiple
              filterable
              collapse-tags
              collapse-tags-tooltip
            >
              <el-option
                v-for="d in options.departments"
                :key="d.id"
                :label="d.name"
                :value="d.id"
              />
            </el-select>
            <p class="c-hint">部门成员由后端展开,含递归子部门</p>
          </div>

          <div class="c-field">
            <label class="c-label">截止时间</label>
            <el-date-picker
              v-model="createForm.due_at"
              class="c-control"
              type="datetime"
              placeholder="不限截止时间"
              value-format="YYYY-MM-DDTHH:mm:ss"
            />
            <p class="c-hint">
              留空则只受试卷时长限制;设置后有效答题时间取「试卷时长」与「截止时间」中较早者
            </p>
          </div>

          <!-- 提交前预览:数字全部来自后端只读预演,与提交后 create 返回的同口径 -->
          <section class="c-preview">
            <div class="cp-head">
              <span class="cp-title">提交前预览</span>
              <span v-if="previewing" class="cp-flag">展开中…</span>
            </div>

            <template v-if="preview">
              <div class="cp-row">
                <span class="cp-label">展开应考</span>
                <span>
                  <b class="cp-num mono">{{ preview.applicable_count }}</b> 人
                  <span v-if="preview.applicable_count === 0" class="cp-zero">
                    所选范围内没有启用的员工,无法创建
                  </span>
                </span>
              </div>
              <div class="cp-row">
                <span class="cp-label">重叠去重</span>
                <span>
                  <b class="mono">{{ preview.overlap_deduped_count }}</b> 人
                  <span class="c-hint"
                    >(显式员工与部门展开重叠,已自动去重)</span
                  >
                </span>
              </div>
            </template>
            <p v-else-if="previewError" class="cp-error">
              {{ previewError }}
            </p>
            <p v-else-if="!hasSelection" class="c-hint">
              选择试卷和员工 / 部门后,这里显示后端展开的应考人数与去重人数
            </p>
          </section>

          <!-- 同卷未完成:每人的状态就是批次名单里那套派生态,不在前端另算 -->
          <div
            v-if="preview && preview.unfinished_same_paper_count > 0"
            class="c-warn"
          >
            <p class="cw-lead">
              其中
              <b class="mono">{{ preview.unfinished_same_paper_count }}</b>
              人在这套卷上还有未完成的指派,再指派一批会让他们同时持有两份。
            </p>
            <ul class="cw-list">
              <li
                v-for="u in preview.unfinished_same_paper"
                :key="u.assignment_id"
              >
                <span class="cw-name">{{
                  u.user_name || `#${u.user_id}`
                }}</span>
                <span
                  class="pill"
                  :class="`tone-${assignmentStatusMeta(u.status).tone}`"
                >
                  {{ assignmentStatusMeta(u.status).label }}
                </span>
                <span class="cw-due">截止 {{ fmtDateShort(u.due_at) }}</span>
              </li>
            </ul>
            <p
              v-if="
                preview.unfinished_same_paper_count >
                preview.unfinished_same_paper.length
              "
              class="cw-more"
            >
              只列出前 {{ preview.unfinished_same_paper.length }} 人
            </p>
          </div>
        </template>
      </div>

      <template v-if="!createResult" #footer>
        <div class="dr-footer">
          <el-button @click="createVisible = false">取消</el-button>
          <el-button
            type="primary"
            :disabled="!canSubmitCreate"
            :loading="creating"
            @click="submitCreate"
          >
            创建指派
          </el-button>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
@media (width <= 640px) {
  .d-metrics {
    grid-template-columns: repeat(2, 1fr);
  }
}

@media (width <= 768px) {
  .xa-page {
    padding: 0 16px 48px;
  }
}

.xa-page {
  min-height: 100%;
  padding: 0 48px 64px;

  .mono {
    font-family: var(--font-mono);
    font-feature-settings:
      "tnum" 1,
      "lnum" 1;
  }
}

.xa-metrics {
  margin-bottom: 16px;
}

/* ============================================================ 工具栏 */
.xa-tools {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  margin-bottom: 16px;

  :deep(.el-select__wrapper),
  :deep(.el-input__wrapper) {
    background: var(--surface-base);
    border: 1px solid var(--line);
    border-radius: 8px;
    box-shadow: none !important;

    &.is-focused {
      border-color: var(--brand-600) !important;
    }
  }
}

.xa-select {
  width: 180px;
}

/* ============================================================ 表格 */
.xa-list {
  overflow: hidden;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 12px;
}

.xa-table {
  background: transparent;

  &:deep(.el-table__inner-wrapper::before) {
    display: none;
  }

  &:deep(th.el-table__cell) {
    font-family: var(--font-sans);
    font-size: 13px;
    font-weight: 600;
    color: var(--ink-muted);
    background: var(--surface-base);
    border-bottom: 1px solid var(--line);
  }

  &:deep(td.el-table__cell) {
    padding: 12px;
    font-size: 13.5px;
    border-bottom: 1px solid var(--line);
  }

  &:deep(.el-table tr:hover > td.el-table__cell) {
    background: var(--surface-sunken);
  }
}

.cell-name {
  font-size: 14px;
  font-weight: 500;
  color: var(--ink-strong);
}

.cell-num {
  font-size: 13.5px;
  color: var(--ink-strong);

  &.danger {
    font-weight: 600;
    color: var(--danger);
  }
}

.cell-time {
  font-size: 13.5px;
  color: var(--ink-muted);
}

/* 目标摘要(员工 / 部门名)—— 中文,sans */
.cell-target {
  font-size: 13.5px;
  color: var(--ink-body);
}

/* 中文口径说明(未设及格线 / 暂无判分)—— sans,不塞进 mono */
.cell-note {
  font-family: var(--font-sans);
  font-size: 13.5px;
  color: var(--ink-faint);
}

.cell-empty {
  font-size: 13.5px;
  color: var(--ink-300);
}

/* 状态 pill */
.pill {
  display: inline-flex;
  align-items: center;
  padding: 2px 10px;
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 500;
  border: 1px solid transparent;
  border-radius: 8px;

  &.tone-default {
    color: var(--ink-muted);
    background: var(--surface-sunken);
    border-color: var(--line);
  }

  &.tone-brand {
    color: var(--brand-600);
    background: color-mix(in srgb, var(--brand-600) 8%, transparent);
    border-color: color-mix(in srgb, var(--brand-600) 24%, transparent);
  }

  &.tone-success {
    color: var(--success);
    background: color-mix(in srgb, var(--success) 12%, transparent);
    border-color: color-mix(in srgb, var(--success) 28%, transparent);
  }

  &.tone-warning {
    color: var(--warning);
    background: color-mix(in srgb, var(--warning) 12%, transparent);
    border-color: color-mix(in srgb, var(--warning) 28%, transparent);
  }

  &.tone-danger {
    color: var(--danger);
    background: color-mix(in srgb, var(--danger) 12%, transparent);
    border-color: color-mix(in srgb, var(--danger) 28%, transparent);
  }
}

/* 行内操作 —— 用户要读要点的控件,不是装饰徽章,字号走 13.5px 下限 */
.rowbtn {
  padding: 3px 6px;
  font-family: var(--font-sans);
  font-size: 13.5px;
  color: var(--brand-600);
  cursor: pointer;
  background: transparent;
  border: 0;
  transition: color 0.15s ease-out;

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
  }
}

/* ============================================================ Drawer 通用 */
.dr-body {
  display: flex;
  flex-direction: column;
  gap: 18px;
  padding: 0 24px;
}

.dr-footer {
  display: flex;
  gap: 8px;
  justify-content: flex-end;
}

/* 摘要面板 */
.d-summary {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 14px 18px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 16px;
}

.ds-row {
  display: grid;
  grid-template-columns: 84px 1fr;
  gap: 12px;
  align-items: center;
  font-size: 13.5px;
  color: var(--ink-body);
}

.ds-label {
  font-family: var(--font-sans);
  font-size: 13px;
  color: var(--ink-muted);
}

/* 批次指标格 */
.d-metrics {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 10px;
  padding: 14px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 16px;
}

.dm-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.dm-label {
  font-size: 13px;
  color: var(--ink-muted);
}

.dm-num {
  font-size: 18px;
  font-weight: 600;
  color: var(--ink-strong);

  &.danger {
    color: var(--danger);
  }
}

.dm-note {
  font-family: var(--font-sans);
  font-size: 13.5px;
  color: var(--ink-faint);
}

/* 名单筛选 */
.d-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;

  :deep(.el-select__wrapper),
  :deep(.el-input__wrapper) {
    background: var(--surface-base);
    border: 1px solid var(--line);
    border-radius: 8px;
    box-shadow: none !important;
  }
}

.df-select {
  width: 150px;
}

.df-input {
  width: 170px;
}

/* 名单 */
.d-roster {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.d-roster-empty {
  padding: 32px;
  font-size: 13.5px;
  color: var(--ink-faint);
  text-align: center;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 12px;
}

.dr-item {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 12px 14px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 12px;

  &.canceled {
    opacity: 0.62;
  }
}

.dri-main {
  display: flex;
  gap: 10px;
  align-items: center;
}

.dri-name {
  font-size: 14px;
  font-weight: 500;
  color: var(--ink-strong);
}

.dri-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  font-size: 13.5px;
  color: var(--ink-muted);
}

.dri-blocked {
  font-size: 13.5px;
  color: var(--warning);
}

.dri-actions {
  display: flex;
  gap: 4px;
  align-items: center;
  justify-content: flex-end;
}

.dri-canceled-flag {
  font-size: 13px;
  color: var(--ink-faint);
}

/* ============================================================ 新建表单 */
.c-field {
  display: flex;
  flex-direction: column;
  gap: 6px;

  :deep(.el-select__wrapper),
  :deep(.el-input__wrapper) {
    background: var(--surface-base);
    border: 1px solid var(--line);
    border-radius: 8px;
    box-shadow: none !important;

    &.is-focused {
      border-color: var(--brand-600) !important;
    }
  }
}

.c-label {
  font-family: var(--font-sans);
  font-size: 13.5px;
  font-weight: 500;
  color: var(--ink-strong);
}

.c-req {
  margin-left: 2px;
  color: var(--danger);
}

.c-control {
  width: 100%;
}

.c-hint {
  margin: 0;
  font-size: 13px;
  line-height: 1.5;
  color: var(--ink-faint);
}

.c-warn {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 12px;
  font-size: 13.5px;
  line-height: 1.6;
  color: var(--warning);
  background: color-mix(in srgb, var(--warning) 8%, transparent);
  border: 1px solid color-mix(in srgb, var(--warning) 28%, transparent);
  border-radius: 12px;
}

.cw-lead {
  margin: 0;
}

.cw-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 0;
  margin: 0;
  list-style: none;

  li {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
  }
}

.cw-name {
  font-size: 13.5px;
  font-weight: 500;
  color: var(--ink-strong);
}

.cw-due {
  font-family: var(--font-mono);
  font-size: 13px;
  color: var(--ink-muted);
}

.cw-more {
  margin: 0;
  font-size: 13px;
  color: var(--ink-muted);
}

/* 提交前预览面板 —— 数字是后端权威口径,不是前端估算 */
.c-preview {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 14px;
  background: var(--surface-sunken);
  border-radius: 12px;
}

.cp-head {
  display: flex;
  gap: 8px;
  align-items: baseline;
}

.cp-title {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--ink-strong);
}

.cp-flag {
  font-size: 13px;
  color: var(--ink-faint);
}

.cp-row {
  display: grid;
  grid-template-columns: 72px 1fr;
  gap: 12px;
  align-items: baseline;
  font-size: 13.5px;
  color: var(--ink-body);
}

.cp-label {
  font-size: 13px;
  color: var(--ink-muted);
}

.cp-num {
  font-size: 16px;
  font-weight: 600;
  color: var(--ink-strong);
}

/* 展开 0 人是合法结果(不是报错),但要说清为什么不能提交 */
.cp-zero {
  font-size: 13px;
  color: var(--warning);
}

.cp-error {
  margin: 0;
  font-size: 13.5px;
  color: var(--danger);
}

/* 创建结果 */
.c-result {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 16px 18px;
  background: var(--surface-panel);
  border: 1px solid color-mix(in srgb, var(--success) 32%, transparent);
  border-radius: 16px;
}

.cr-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--success);
}

.cr-row {
  display: grid;
  grid-template-columns: 84px 1fr;
  gap: 12px;
  align-items: baseline;
  font-size: 13.5px;
  color: var(--ink-body);
}

.cr-label {
  font-size: 13px;
  color: var(--ink-muted);
}

.cr-hint {
  font-size: 13px;
  color: var(--ink-faint);
}

.cr-actions {
  display: flex;
  gap: 8px;
  margin-top: 4px;
}

/* ============================================================
 * 考试指派(管理端)
 *   - 页头/指标/空态走 portal 共享组件(STYLE.md §5.6)
 *   - 圆角按 Apple HIG:卡片 12 / 面板 16 / 控件 8(用户铁律,覆盖 §1.5 的 2/4/8 token)
 *   - 正文 ≥13.5px;mono 只用于数字,中文说明一律 sans(§3.2)
 * ============================================================ */
</style>
