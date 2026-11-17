<script setup lang="ts">
// 员工端「在线考试」主页 —— 我的待考 / 我的记录 /(组长·管理员)我的团队 三页签(设计 §8.1)。
import { ref, computed, onMounted, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import {
  examMyApi,
  TERMINAL_ASSIGNMENT_STATUSES,
  UNGRADED_LATEST_ATTEMPT_STATUSES,
  type MyAssignment,
  type MyAttemptSummary,
  type AssignmentStatus
} from "@/api/exam-my";
import {
  examTeamApi,
  type TeamScope,
  type TeamAssignmentRow,
  type TeamAttemptRef,
  type TeamClaimedAttemptRow
} from "@/api/exam-team";
import { assignmentStatusMeta } from "@/views/portal/admin/examAssignmentStatus";
import PageHeader from "@/components/portal/PageHeader.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import MbtiPanel from "./components/MbtiPanel.vue";

defineOptions({ name: "OnlineExam" });

const route = useRoute();
const router = useRouter();

const loading = ref(false);
// mbti = 性格测评(与考试无关的自我认知测评,寄生本页;数据自成一套,见 MbtiPanel)
const activeTab = ref<"pending" | "history" | "team" | "mbti">("pending");
const allAssignments = ref<MyAssignment[]>([]);
const allAttempts = ref<MyAttemptSummary[]>([]);
// 「查看判分/复盘」需要该指派最新一次 attempt id,按需懒加载,避免列表接口膨胀
const rowActionLoading = ref<number | null>(null);

async function loadAll() {
  loading.value = true;
  try {
    const [assignments, attempts] = await Promise.all([
      examMyApi.listAssignments("all"),
      examMyApi.listAttempts()
    ]);
    allAssignments.value = assignments;
    allAttempts.value = attempts;
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "加载失败");
  } finally {
    loading.value = false;
  }
}
onMounted(loadAll);

// ================= 我的团队(组长 / 管理员,只读) =================
// 范围由服务端现算(/api/exam/team/scope),前端不传也拿不到任何 user_id / 部门参数。
// scope 单独 try/catch:团队端点挂了也不能影响上面两个 owner-scoped 页签。
const TEAM_PAGE_SIZE = 50; // = 后端 DEFAULT_PAGE_SIZE;两个分组各自翻页,不再一次拿满后截断
const teamScope = ref<TeamScope | null>(null);
const teamAssignLoading = ref(false);
const teamClaimedLoading = ref(false);
const teamLoading = computed(
  () => teamAssignLoading.value || teamClaimedLoading.value
);
// 两个分组各自独立成功/失败:一边成功**不能**让另一边替它断言「没有数据」。
// loaded 只在真的拿到响应后置 true;失败留 error(可重试),空态不许出现。
const teamAssignLoaded = ref(false);
const teamAssignError = ref("");
const teamClaimedLoaded = ref(false);
const teamClaimedError = ref("");
const teamLoaded = computed(
  () => teamAssignLoaded.value && teamClaimedLoaded.value
);
const teamAssignments = ref<TeamAssignmentRow[]>([]);
const teamAssignmentsTotal = ref(0);
// = 当前列表里这批数据**实际所属**的页码;分页器高亮直接绑它,两者永远同源
const teamAssignPage = ref(1);
// 后端带 status 过滤时扫描量撞上限会置 truncated —— 本页不传 status,但仍如实转述
const teamTruncated = ref(false);
const teamScanLimit = ref(0);
const teamClaimed = ref<TeamClaimedAttemptRow[]>([]);
const teamClaimedTotal = ref(0);
const teamClaimedPage = ref(1);

const teamVisible = computed(
  () => !!teamScope.value && teamScope.value.scope_kind !== "none"
);
const teamTabLabel = computed(() =>
  teamScope.value?.scope_kind === "all" ? "全公司" : "我的团队"
);

async function loadTeamScope() {
  try {
    teamScope.value = await examTeamApi.scope();
  } catch {
    teamScope.value = null; // 取不到范围就当没有团队,不渲染页签,也不打扰用户
  }
}
onMounted(async () => {
  await loadTeamScope();
  // 从组员复盘页返回时带 ?tab=team,只在确实有可见团队时才回到该页签
  if (route.query.tab === "team" && teamVisible.value) activeTab.value = "team";
});

// 懒加载:只有真的点开团队页签才发请求,普通员工永远不会触发。
//
// 翻页时**不丢请求**:老写法 `if (loading) return` 会把快速双击的第二次静默扔掉,
// 而分页器高亮已经跳过去了 —— 页码和数据当场对不上。改成序号令牌:后发的请求作数,
// 先发的响应回来晚了直接丢弃(不写状态),分页器绑的 teamAssignPage 始终等于
// 「屏幕上这批数据所属的页」;请求失败则回退到上一次真正加载成功的页码,
// 高亮跟着 prop 一起退回去,不会停在一个没加载出来的页上。
let teamAssignSeq = 0;
async function loadTeamAssignments(page = teamAssignPage.value) {
  const seq = ++teamAssignSeq;
  const prevPage = teamAssignPage.value;
  teamAssignPage.value = page;
  teamAssignLoading.value = true;
  try {
    const resp = await examTeamApi.listAssignments({
      page,
      page_size: TEAM_PAGE_SIZE
    });
    if (seq !== teamAssignSeq) return; // 已被更晚的一次点击取代,这份响应作废
    teamAssignments.value = resp.items;
    teamAssignmentsTotal.value = resp.total;
    teamAssignPage.value = resp.page;
    teamTruncated.value = resp.truncated;
    teamScanLimit.value = resp.scan_limit;
    teamAssignError.value = "";
    teamAssignLoaded.value = true;
  } catch (e: any) {
    if (seq !== teamAssignSeq) return;
    teamAssignPage.value = prevPage;
    teamAssignError.value =
      e?.response?.data?.detail || e?.message || "加载团队成绩失败";
    ElMessage.error(teamAssignError.value);
  } finally {
    if (seq === teamAssignSeq) teamAssignLoading.value = false;
  }
}

let teamClaimedSeq = 0;
async function loadTeamClaimed(page = teamClaimedPage.value) {
  const seq = ++teamClaimedSeq;
  const prevPage = teamClaimedPage.value;
  teamClaimedPage.value = page;
  teamClaimedLoading.value = true;
  try {
    const resp = await examTeamApi.listClaimedAttempts({
      page,
      page_size: TEAM_PAGE_SIZE
    });
    if (seq !== teamClaimedSeq) return;
    teamClaimed.value = resp.items;
    teamClaimedTotal.value = resp.total;
    teamClaimedPage.value = resp.page;
    teamClaimedError.value = "";
    teamClaimedLoaded.value = true;
  } catch (e: any) {
    if (seq !== teamClaimedSeq) return;
    teamClaimedPage.value = prevPage;
    teamClaimedError.value =
      e?.response?.data?.detail || e?.message || "加载历史答卷失败";
    ElMessage.error(teamClaimedError.value);
  } finally {
    if (seq === teamClaimedSeq) teamClaimedLoading.value = false;
  }
}

/** 只补加载还没成功的那一半;失败的那半留着 error,下次进页签会再试。 */
async function loadTeam() {
  const jobs: Promise<void>[] = [];
  if (!teamAssignLoaded.value) jobs.push(loadTeamAssignments(1));
  if (!teamClaimedLoaded.value) jobs.push(loadTeamClaimed(1));
  await Promise.all(jobs);
}
watch(activeTab, tab => {
  if (tab === "team" && !teamLoaded.value) loadTeam();
});

/**
 * 按人分组 —— **只对当前这一页**分组。「N 场」因此只能说「本页 N 场」:
 * 跨页的总场次前端根本没有,印一个从截断窗口里数出来的数字等于对真人撒谎。
 */
const teamGroups = computed(() => {
  const map = new Map<
    number,
    { userId: number; name: string; rows: TeamAssignmentRow[] }
  >();
  for (const row of teamAssignments.value) {
    if (!map.has(row.user_id)) {
      map.set(row.user_id, {
        userId: row.user_id,
        name: row.user_name || `用户 ${row.user_id}`,
        rows: []
      });
    }
    map.get(row.user_id)!.rows.push(row);
  }
  return [...map.values()].sort((a, b) =>
    a.name.localeCompare(b.name, "zh-CN")
  );
});

/** 状态徽章复用后台那张表(assignmentStatusMeta),不再抄第三份中文映射。 */
function teamStatusClass(row: TeamAssignmentRow): string {
  const tone = assignmentStatusMeta(row.status).tone;
  return `tone-${tone === "default" ? "muted" : tone}`;
}
function teamStatusLabel(row: TeamAssignmentRow): string {
  return assignmentStatusMeta(row.status).label;
}

/** 最新一次答卷还没判出分(考试中 / 判分中):此刻没有「本次成绩」这回事。 */
function teamLatestUngraded(row: TeamAssignmentRow): boolean {
  return UNGRADED_LATEST_ATTEMPT_STATUSES.has(row.status);
}

/**
 * 有效成绩:服务端 effective_score 逐字展示。null 分两种情况,都不是 0 分,
 * 也都不是「未通过」。
 *
 * ⚠️ 最新一次还没判完时(考试中 / 判分中,见 UNGRADED_LATEST_ATTEMPT_STATUSES),
 * effective_score / passed 仍是**上一次**答卷的值。此处只复述状态本身,
 * 上一次的分数由 teamPrevScoreText 另起一行**明确标注是上一次的**,
 * 绝不当成本次结论。
 */
function teamScoreText(row: TeamAssignmentRow): string {
  if (teamLatestUngraded(row)) return assignmentStatusMeta(row.status).label;
  if (row.effective_score == null) return "—";
  return `${row.effective_score} 分`;
}

/** 最新一次没判完时,把上一次的有效成绩显式标注出来(不标注就是拿旧分冒充新结论)。 */
function teamPrevScoreText(row: TeamAssignmentRow): string {
  if (!teamLatestUngraded(row) || row.effective_score == null) return "";
  return `此前有效成绩 ${row.effective_score} 分`;
}

/**
 * 通过与否**只**来自服务端 passed,前端不拿分数和及格线比大小。
 * passed === null 有两种含义,靠 pass_score 区分(与 examAssignmentStatus.passRateText 同一套纪律):
 * 没设及格线 → 「未设及格线」;设了但还没判完 → 「暂无判分」。两者都不得渲染成「未通过」。
 *
 * 返回 null = **不下任何结论**:最新一次还没判完时(考试中 / 判分中)passed 属于
 * 上一次答卷,画成通过/未通过就是用旧事实回答新问题 —— 组员正在重考,页面却挂着
 * 一枚红色「未通过」。此时状态徽章已经把事实写清楚了,不需要再补一个结论徽章。
 */
function teamVerdict(
  row: TeamAssignmentRow
): { text: string; tone: string } | null {
  if (teamLatestUngraded(row)) return null;
  if (row.passed === true) return { text: "通过", tone: "success" };
  if (row.passed === false) return { text: "未通过", tone: "danger" };
  if (row.pass_score == null) return { text: "未设及格线", tone: "muted" };
  return { text: "暂无判分", tone: "muted" };
}

function teamScoreRuleText(row: TeamAssignmentRow): string {
  const label = SCORE_RULE_LABEL[row.score_rule || "highest"];
  return label ? `口径:${label}` : "";
}

/**
 * 下钻入口:每次答卷一枚 chip,自带它**自己**的场次与分数,计分的那份打「计分」标记
 * (由服务端 effective_attempt_id 指定,highest 规则下未必是最新那次)。
 * 逐份列出而不是「点一行开一份」,是为了让点进去看到的分数永远和 chip 上写的一致。
 * 进行中的答卷复盘端点必 400 —— chip 置灰不可点。
 */
function teamAttemptChipText(a: TeamAttemptRef): string {
  if (!a.reviewable) return "进行中";
  if (a.score_total == null) return "判分中";
  return `${a.score_total} 分`;
}

function openTeamReview(attemptId: number) {
  router.push(`/online-exam/review/${attemptId}?team=1`);
}

const assignmentById = computed(() => {
  const map = new Map<number, MyAssignment>();
  for (const a of allAssignments.value) map.set(a.assignment_id, a);
  return map;
});

// ---------- 我的待考:排序 — 可继续 > 判分中 > 可重考 > 未开始,组内按截止日升序 ----------
function priorityWeight(status: AssignmentStatus): number {
  switch (status) {
    case "in_progress":
      return 0;
    case "grading":
      return 1;
    case "failed_retryable":
      return 2;
    case "not_started":
      return 3;
    default:
      return 4;
  }
}

const pendingList = computed(() => {
  const rows = allAssignments.value.filter(
    a => !TERMINAL_ASSIGNMENT_STATUSES.has(a.status)
  );
  return rows.sort((a, b) => {
    const wa = priorityWeight(a.status);
    const wb = priorityWeight(b.status);
    if (wa !== wb) return wa - wb;
    const da = a.due_at ? new Date(a.due_at).getTime() : Infinity;
    const db = b.due_at ? new Date(b.due_at).getTime() : Infinity;
    return da - db;
  });
});

// ---------- 状态徽章 ----------
const STATUS_LABEL: Record<AssignmentStatus, string> = {
  not_started: "待开始",
  in_progress: "进行中",
  grading: "判分中",
  passed: "已通过",
  failed_retryable: "未通过 · 可重考",
  failed_final: "未通过",
  expired: "已过期",
  completed: "已完成",
  canceled: "已取消"
};
const STATUS_TONE: Record<AssignmentStatus, string> = {
  not_started: "muted",
  in_progress: "brand",
  grading: "warning",
  passed: "success",
  failed_retryable: "warning",
  failed_final: "danger",
  expired: "faint",
  completed: "success",
  canceled: "faint"
};

const BLOCKED_REASON_LABEL: Record<string, string> = {
  assignment_canceled: "该考试已被取消",
  assignment_expired: "已超过截止时间",
  paper_inactive: "试卷已停用,请联系管理员",
  paper_pool_insufficient: "题库不足,请联系管理员",
  attempts_exhausted: "已用完全部考试次数",
  retake_not_ready: "距离上次交卷还未到可重考时间"
};

function isNearDeadline(dueAt: string | null): boolean {
  if (!dueAt) return false;
  const diff = new Date(dueAt).getTime() - Date.now();
  return diff > 0 && diff < 48 * 3600 * 1000;
}

// ---------- 主操作(唯一主操作:开始/继续/查看判分/查看复盘) ----------
type RowAction =
  | { kind: "start"; label: string }
  | { kind: "review"; label: string }
  | { kind: "blocked"; text: string };

function rowAction(row: MyAssignment): RowAction {
  if (row.can_resume) return { kind: "start", label: "继续答题" };
  if (row.status === "grading") return { kind: "review", label: "查看判分" };
  if (row.can_start) {
    return {
      kind: "start",
      label: row.attempts_used > 0 ? "重新开始" : "开始考试"
    };
  }
  if (row.status === "failed_retryable" && row.next_attempt_at) {
    return {
      kind: "blocked",
      text: `距下次可重考:${fmtDateTime(row.next_attempt_at)}`
    };
  }
  if (row.attempts_used > 0) return { kind: "review", label: "查看复盘" };
  if (row.blocked_reason) {
    return {
      kind: "blocked",
      text: BLOCKED_REASON_LABEL[row.blocked_reason] || row.blocked_reason
    };
  }
  return { kind: "blocked", text: "暂不可开始" };
}

async function goStart(row: MyAssignment) {
  rowActionLoading.value = row.assignment_id;
  try {
    const resp = await examMyApi.startAssignment(row.assignment_id);
    router.push({
      path: `/online-exam/take/${resp.attempt_id}`,
      query: { paper: row.paper_name }
    });
  } catch (e: any) {
    ElMessage.error(
      e?.response?.data?.detail?.message ||
        e?.response?.data?.detail ||
        "开始考试失败"
    );
    await loadAll();
  } finally {
    rowActionLoading.value = null;
  }
}

async function goReviewByAssignment(row: MyAssignment) {
  rowActionLoading.value = row.assignment_id;
  try {
    const detail = await examMyApi.getAssignment(row.assignment_id);
    const latest = detail.attempts[detail.attempts.length - 1];
    if (!latest) {
      ElMessage.warning("暂无可查看的答卷");
      return;
    }
    router.push(`/online-exam/review/${latest.attempt_id}`);
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "加载失败");
  } finally {
    rowActionLoading.value = null;
  }
}

function onRowAction(row: MyAssignment) {
  const action = rowAction(row);
  if (action.kind === "start") return goStart(row);
  if (action.kind === "review") return goReviewByAssignment(row);
}

// ---------- 我的记录 ----------
const SCORE_RULE_LABEL: Record<string, string> = {
  highest: "最高分",
  latest: "最新一次"
};

// 单次 attempt 自身分数不代表「通过/未通过」——真正的通过判定是指派级别的服务端权威口径
// (score_rule=latest 时,先过后败的重考会让 assignment.passed=false,但历史那次 attempt 分数仍 ≥ 及格线)。
// 这里只按指派聚合展示权威结论,不再对单条 attempt 下通过/未通过结论。
function assignmentVerdictText(row: MyAttemptSummary): string {
  const a = assignmentById.value.get(row.assignment_id ?? -1);
  if (!a || a.effective_score == null) return "";
  const ruleLabel = SCORE_RULE_LABEL[a.score_rule || "highest"];
  const verdict =
    a.passed == null ? "未设及格线" : a.passed ? "通过" : "未通过";
  return `有效成绩 ${a.effective_score} 分 · 口径:${ruleLabel} · ${verdict}`;
}
function assignmentVerdictTone(row: MyAttemptSummary): string {
  const a = assignmentById.value.get(row.assignment_id ?? -1);
  if (!a || a.passed == null) return "muted";
  return a.passed ? "success" : "danger";
}

function openAttemptRow(row: MyAttemptSummary) {
  if (row.status === "in_progress") {
    router.push(`/online-exam/take/${row.attempt_id}`);
  } else {
    router.push(`/online-exam/review/${row.attempt_id}`);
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

function passLine(row: MyAssignment): string {
  if (row.pass_score == null) return "不设及格线";
  return `${row.pass_score} / ${row.total_score ?? "—"} 分及格`;
}

function attemptsLine(row: MyAssignment): string {
  if (!row.max_attempts) return `已用 ${row.attempts_used} 次 · 不限次数`;
  return `已用 ${row.attempts_used} / ${row.max_attempts} 次`;
}
</script>

<template>
  <div v-loading="loading" class="oe-page">
    <PageHeader
      title="在线考试"
      subtitle="查看分配给你的在职考试,开始答题或查看历次记录"
    >
      <el-button @click="loadAll">
        <IconifyIconOffline class="oe-refresh-icon" icon="ri/refresh-line" />
        刷新
      </el-button>
    </PageHeader>

    <el-tabs v-model="activeTab">
      <el-tab-pane label="我的待考" name="pending" />
      <el-tab-pane label="我的记录" name="history" />
      <!-- 仅组长 / 管理员可见:scope_kind === 'none' 时后端明确表示「无可见团队」 -->
      <el-tab-pane v-if="teamVisible" :label="teamTabLabel" name="team" />
      <el-tab-pane label="性格测评" name="mbti" />
    </el-tabs>

    <!-- ============== 我的待考 ============== -->
    <template v-if="activeTab === 'pending'">
      <EmptyState
        v-if="!loading && pendingList.length === 0"
        icon="ri/task-line"
        title="暂无待考的考试"
        description="管理员指派考试给你后,会出现在这里"
      />
      <div v-else class="oe-list">
        <article
          v-for="row in pendingList"
          :key="row.assignment_id"
          class="oe-row"
        >
          <div class="oe-row-main">
            <div class="oe-row-head">
              <span class="oe-title">{{ row.paper_name }}</span>
              <span :class="['oe-badge', `tone-${STATUS_TONE[row.status]}`]">
                {{ STATUS_LABEL[row.status] }}
              </span>
              <span
                v-if="isNearDeadline(row.due_at)"
                class="oe-badge tone-warning"
                >临近截止</span
              >
            </div>
            <div class="oe-row-meta mono">
              <span
                >截止 {{ row.due_at ? fmtDateTime(row.due_at) : "不限" }}</span
              >
              <span class="oe-sep">·</span>
              <span>{{ row.duration_minutes ?? "—" }} 分钟</span>
              <span class="oe-sep">·</span>
              <span>{{ passLine(row) }}</span>
              <span class="oe-sep">·</span>
              <span>{{ attemptsLine(row) }}</span>
            </div>
          </div>
          <div class="oe-row-action">
            <template v-if="rowAction(row).kind === 'blocked'">
              <span class="oe-blocked-text">{{
                (rowAction(row) as any).text
              }}</span>
            </template>
            <el-button
              v-else
              :type="rowAction(row).kind === 'start' ? 'primary' : 'default'"
              :loading="rowActionLoading === row.assignment_id"
              @click="onRowAction(row)"
            >
              {{ (rowAction(row) as any).label }}
            </el-button>
          </div>
        </article>
      </div>
    </template>

    <!-- ============== 我的记录 ============== -->
    <template v-else-if="activeTab === 'history'">
      <EmptyState
        v-if="!loading && allAttempts.length === 0"
        icon="ri/history-line"
        title="还没有考试记录"
        description="开始一场考试后,记录会出现在这里"
      />
      <div v-else class="oe-list">
        <article
          v-for="row in allAttempts"
          :key="row.attempt_id"
          class="oe-row oe-row-clickable"
          @click="openAttemptRow(row)"
        >
          <div class="oe-row-main">
            <div class="oe-row-head">
              <span class="oe-title">{{ row.paper_name }}</span>
              <span
                v-if="row.status === 'in_progress'"
                class="oe-badge tone-brand"
                >进行中</span
              >
              <span
                v-else-if="row.status === 'submitted'"
                class="oe-badge tone-warning"
                >判分中</span
              >
            </div>
            <div class="oe-row-meta mono">
              <span>第 {{ row.attempt_no ?? "—" }} 次</span>
              <span class="oe-sep">·</span>
              <span>提交 {{ fmtDateTime(row.submitted_at) }}</span>
              <span class="oe-sep">·</span>
              <span>用时 {{ fmtDuration(row.duration_seconds) }}</span>
            </div>
            <!-- 指派级别权威通过/未通过口径(服务端 assignment_status 直出),不由本条 attempt 分数推断 -->
            <div
              v-if="assignmentVerdictText(row)"
              :class="[
                'oe-assignment-verdict',
                `verdict-${assignmentVerdictTone(row)}`
              ]"
            >
              {{ assignmentVerdictText(row) }}
            </div>
          </div>
          <div class="oe-row-score">
            <span v-if="row.status === 'in_progress'" class="oe-score-pending"
              >继续答题 →</span
            >
            <span v-else-if="row.score_total == null" class="oe-score-pending"
              >判分中…</span
            >
            <span v-else class="oe-score-num mono"
              >{{ row.score_total }} 分</span
            >
          </div>
        </article>
      </div>
    </template>

    <!-- ============== 性格测评(MBTI 十六型,与考试数据完全独立) ============== -->
    <template v-else-if="activeTab === 'mbti'">
      <MbtiPanel />
    </template>

    <!-- ============== 我的团队(组长 / 管理员,只读) ============== -->
    <template v-else-if="activeTab === 'team'">
      <div v-loading="teamLoading" class="oe-team">
        <div class="oe-team-scope mono">
          可见范围:{{ teamScope?.scope_label }}
        </div>

        <!-- ---- 分组一:指派考试(有及格线口径) ---- -->
        <section class="oe-team-block">
          <div class="oe-block-head">
            <span>指派考试</span>
            <span class="oe-block-count mono"
              >{{ teamAssignmentsTotal }} 条</span
            >
          </div>
          <!-- 请求失败**只说失败**:此时前端根本不知道有没有数据,画空态等于替
               服务端断言「没有指派」,而组长可能真有 30 条。留重试入口,不假装已加载。 -->
          <div v-if="teamAssignError" class="oe-team-error">
            <span>{{ teamAssignError }}</span>
            <button
              type="button"
              class="oe-retry"
              @click="loadTeamAssignments()"
            >
              重试
            </button>
          </div>
          <EmptyState
            v-else-if="teamAssignLoaded && teamAssignments.length === 0"
            icon="ri/team-line"
            title="团队还没有考试指派"
            description="管理员指派考试给团队成员后,成绩会出现在这里"
          />
          <template v-if="teamAssignments.length">
            <div v-if="teamTruncated" class="oe-team-note">
              筛选结果只覆盖最近
              {{ teamScanLimit }} 条指派,更早的没有纳入统计,请收窄范围。
            </div>
            <div v-for="g in teamGroups" :key="g.userId" class="oe-person">
              <div class="oe-person-head">
                <span class="oe-person-name">{{ g.name }}</span>
                <!-- 只能说本页:跨页的总场次前端没有,别拿截断窗口里的数字当事实 -->
                <span class="oe-person-count mono"
                  >本页 {{ g.rows.length }} 场</span
                >
              </div>
              <div class="oe-list">
                <article
                  v-for="row in g.rows"
                  :key="row.assignment_id"
                  class="oe-row"
                >
                  <div class="oe-row-main">
                    <div class="oe-row-head">
                      <span class="oe-title">{{ row.paper_name }}</span>
                      <span :class="['oe-badge', teamStatusClass(row)]">
                        {{ teamStatusLabel(row) }}
                      </span>
                      <span
                        v-if="teamVerdict(row)"
                        :class="['oe-badge', `tone-${teamVerdict(row)!.tone}`]"
                      >
                        {{ teamVerdict(row)!.text }}
                      </span>
                    </div>
                    <div class="oe-row-meta mono">
                      <span
                        >截止
                        {{
                          row.due_at ? fmtDateTime(row.due_at) : "不限"
                        }}</span
                      >
                      <span class="oe-sep">·</span>
                      <span>
                        {{
                          row.pass_score == null
                            ? "不设及格线"
                            : `${row.pass_score} / ${row.total_score ?? "—"} 分及格`
                        }}
                      </span>
                      <span class="oe-sep">·</span>
                      <span
                        >已考 {{ row.attempts_used
                        }}{{
                          row.max_attempts ? ` / ${row.max_attempts}` : ""
                        }}
                        次</span
                      >
                      <template v-if="teamScoreRuleText(row)">
                        <span class="oe-sep">·</span>
                        <span>{{ teamScoreRuleText(row) }}</span>
                      </template>
                    </div>
                    <!-- 下钻:每份答卷一枚 chip,分数写在 chip 上,点开必然对得上 -->
                    <div v-if="row.attempts.length" class="oe-attempts">
                      <span class="oe-attempts-label">答卷</span>
                      <button
                        v-for="a in row.attempts"
                        :key="a.attempt_id"
                        type="button"
                        class="oe-attempt-chip"
                        :class="{
                          effective: a.attempt_id === row.effective_attempt_id,
                          locked: !a.reviewable
                        }"
                        :disabled="!a.reviewable"
                        :title="
                          a.reviewable
                            ? '查看这次答卷的复盘'
                            : '考试进行中,交卷后才能查看复盘'
                        "
                        @click="openTeamReview(a.attempt_id)"
                      >
                        <span>第 {{ a.attempt_no ?? "—" }} 次</span>
                        <span class="mono">{{ teamAttemptChipText(a) }}</span>
                        <span
                          v-if="a.attempt_id === row.effective_attempt_id"
                          class="oe-attempt-tag"
                        >
                          计分
                        </span>
                      </button>
                    </div>
                  </div>
                  <div class="oe-row-score">
                    <span class="oe-score-num mono">{{
                      teamScoreText(row)
                    }}</span>
                    <div
                      v-if="teamPrevScoreText(row)"
                      class="oe-score-prev mono"
                    >
                      {{ teamPrevScoreText(row) }}
                    </div>
                  </div>
                </article>
              </div>
            </div>
            <el-pagination
              v-if="teamAssignmentsTotal > TEAM_PAGE_SIZE"
              class="oe-team-pager"
              layout="total, prev, pager, next"
              :total="teamAssignmentsTotal"
              :page-size="TEAM_PAGE_SIZE"
              :current-page="teamAssignPage"
              @current-change="loadTeamAssignments"
            />
          </template>
        </section>

        <!-- ---- 分组二:认领的历史答卷(无指派 · 无及格线,只有裸分数) ----
             加载失败时也要把这块渲染出来:整块消失 = 无声宣称「没有历史答卷」。 -->
        <section
          v-if="teamClaimedTotal || teamClaimedError"
          class="oe-team-block"
        >
          <div class="oe-block-head">
            <span>历史答卷(无指派)</span>
            <span class="oe-block-count mono">无指派 · 无及格线</span>
          </div>
          <div v-if="teamClaimedError" class="oe-team-error">
            <span>{{ teamClaimedError }}</span>
            <button type="button" class="oe-retry" @click="loadTeamClaimed()">
              重试
            </button>
          </div>
          <div v-if="teamClaimed.length" class="oe-list">
            <!-- 进行中的答卷复盘端点必 400:保留该行(组长该知道有人正在考),但不给链接 -->
            <article
              v-for="row in teamClaimed"
              :key="row.attempt_id"
              class="oe-row"
              :class="{ 'oe-row-clickable': row.reviewable }"
              @click="row.reviewable && openTeamReview(row.attempt_id)"
            >
              <div class="oe-row-main">
                <div class="oe-row-head">
                  <span class="oe-person-name">{{
                    row.user_name || `用户 ${row.user_id}`
                  }}</span>
                  <span class="oe-title">{{ row.paper_name }}</span>
                  <span v-if="!row.reviewable" class="oe-badge tone-brand"
                    >进行中</span
                  >
                </div>
                <div class="oe-row-meta mono">
                  <span>提交 {{ fmtDateTime(row.submitted_at) }}</span>
                  <span class="oe-sep">·</span>
                  <span>无指派 · 无及格线</span>
                </div>
              </div>
              <div class="oe-row-score">
                <span v-if="!row.reviewable" class="oe-score-pending"
                  >考试进行中</span
                >
                <span
                  v-else-if="row.score_total == null"
                  class="oe-score-pending"
                  >判分中…</span
                >
                <span v-else class="oe-score-num mono"
                  >{{ row.score_total }} 分</span
                >
              </div>
            </article>
          </div>
          <el-pagination
            v-if="teamClaimedTotal > TEAM_PAGE_SIZE"
            class="oe-team-pager"
            layout="total, prev, pager, next"
            :total="teamClaimedTotal"
            :page-size="TEAM_PAGE_SIZE"
            :current-page="teamClaimedPage"
            @current-change="loadTeamClaimed"
          />
        </section>
      </div>
    </template>
  </div>
</template>

<style scoped lang="scss">
/* ============================================================
 * 在线考试 · 员工端(STYLE.md §2.2/§4.2:紧凑 PageHeader + hairline 列表)
 * ============================================================ */
.oe-page {
  padding: 0 48px 64px;
  min-height: 100%;
  position: relative;
}
.mono {
  font-family: var(--font-mono);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}
.oe-refresh-icon {
  margin-right: 4px;
  :deep(svg) {
    width: 14px;
    height: 14px;
    vertical-align: -2px;
  }
}

:deep(.el-tabs__header) {
  margin-bottom: 16px;
}

/* ---- hairline 列表 ---- */
.oe-list {
  border: 1px solid var(--line);
  border-radius: calc(var(--radius-lg) + 4px);
  overflow: hidden;
  background: var(--surface-panel);
}
.oe-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 14px 18px;
  border-bottom: 1px solid var(--line);
  transition: background 0.12s ease-out;

  &:last-child {
    border-bottom: 0;
  }
}
.oe-row-clickable {
  cursor: pointer;
  &:hover {
    background: var(--surface-sunken);
  }
}
.oe-row-main {
  min-width: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.oe-row-head {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.oe-title {
  font-family: var(--font-sans);
  font-size: 14.5px;
  font-weight: 600;
  color: var(--ink-strong);
}
.oe-row-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 13.5px;
  color: var(--ink-muted);
}
.oe-sep {
  color: var(--ink-ghost);
}

.oe-assignment-verdict {
  font-family: var(--font-mono);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
  font-size: 13.5px;

  &.verdict-success {
    color: var(--success);
  }
  &.verdict-danger {
    color: var(--danger);
  }
  &.verdict-muted {
    color: var(--ink-muted);
  }
}

.oe-badge {
  font-family: var(--font-sans);
  font-size: 12px;
  font-weight: 600;
  padding: 2px 9px;
  border-radius: calc(var(--radius-lg) + 2px);
  white-space: nowrap;
}
.tone-muted {
  color: var(--ink-muted);
  background: var(--surface-sunken);
}
.tone-faint {
  color: var(--ink-faint);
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
.tone-danger {
  color: var(--danger);
  background: color-mix(in srgb, var(--danger) 12%, transparent);
}

.oe-row-action {
  flex-shrink: 0;
}
.oe-blocked-text {
  font-size: 13.5px;
  color: var(--ink-faint);
  white-space: nowrap;
}

.oe-row-score {
  flex-shrink: 0;
  text-align: right;
}
.oe-score-num {
  font-size: 16px;
  font-weight: 600;
  color: var(--ink-strong);
}
.oe-score-pending {
  font-size: 13.5px;
  color: var(--ink-muted);
}

/* ---- 我的团队(组长 / 管理员)---- */
.oe-team {
  display: flex;
  flex-direction: column;
  gap: 24px;
  min-height: 120px;
}
.oe-team-scope {
  font-size: 13.5px;
  color: var(--ink-muted);
}
.oe-team-block {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.oe-block-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  font-size: 14.5px;
  font-weight: 600;
  color: var(--ink-strong);
}
.oe-block-count {
  font-size: 13.5px;
  font-weight: 400;
  color: var(--ink-muted);
}
.oe-person {
  display: flex;
  flex-direction: column;
  gap: 8px;

  & + & {
    margin-top: 16px;
  }
}
.oe-person-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
}
.oe-person-name {
  font-size: 14px;
  font-weight: 600;
  color: var(--ink-strong);
}
.oe-person-count {
  font-size: 13.5px;
  color: var(--ink-muted);
}
.oe-team-note {
  padding: 10px 14px;
  background: color-mix(in srgb, var(--warning) 8%, transparent);
  border-left: 3px solid var(--warning);
  border-radius: 0 10px 10px 0;
  font-size: 13.5px;
  color: var(--ink-body);
}
/* 加载失败:与 note 同一套 hairline 提示条,只是换成 danger 色 + 一个重试入口 */
.oe-team-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 14px;
  background: color-mix(in srgb, var(--danger) 8%, transparent);
  border-left: 3px solid var(--danger);
  border-radius: 0 10px 10px 0;
  font-size: 13.5px;
  color: var(--ink-body);
}
.oe-retry {
  flex: none;
  padding: 4px 12px;
  border: 1px solid color-mix(in srgb, var(--danger) 40%, transparent);
  border-radius: 8px;
  background: transparent;
  font-size: 13.5px;
  color: var(--danger);
  cursor: pointer;
  &:hover {
    background: color-mix(in srgb, var(--danger) 12%, transparent);
  }
}
.oe-team-pager {
  justify-content: flex-end;
  margin-top: 4px;
}

/* 下钻 chip:每份答卷自带场次 + 它自己的分数,「计分」标记指向服务端 effective_attempt_id */
.oe-attempts {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.oe-attempts-label {
  font-size: 13.5px;
  color: var(--ink-faint);
}
.oe-attempt-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: var(--surface-panel);
  font-family: var(--font-sans);
  font-size: 13.5px;
  color: var(--ink-body);
  cursor: pointer;
  transition:
    background 0.12s ease-out,
    border-color 0.12s ease-out;

  &:hover:not(:disabled) {
    border-color: var(--brand-600);
    background: color-mix(in srgb, var(--brand-600) 8%, transparent);
    color: var(--ink-strong);
  }
  &.effective {
    border-color: color-mix(in srgb, var(--brand-600) 45%, var(--line));
    color: var(--ink-strong);
  }
  &.locked {
    cursor: default;
    color: var(--ink-faint);
  }
}
.oe-attempt-tag {
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.04em;
  color: var(--brand-600);
}
.oe-score-prev {
  margin-top: 2px;
  font-size: 13.5px;
  color: var(--ink-muted);
}

/* ---------- 手机端 ---------- */
@media (max-width: 720px) {
  .oe-page {
    padding: 0 16px 48px;
  }
  .oe-row {
    flex-direction: column;
    align-items: stretch;
  }
  .oe-row-action,
  .oe-row-score {
    align-self: flex-start;
  }
}

@media (max-width: 760px) {
  /* ---------- 手机端触控目标(移动端适配方案 §5-12 / §3.1) ----------
   * 375px 下本页已无横向溢出(实测 scrollWidth == innerWidth),只补触控尺寸:
   * el-button 默认高 32、el-tabs__item 默认高 40,均低于 44。min-height 覆盖二者的 height。
   * 断点 760 = layout/index.vue ResizeObserver 判定 mobile 的阈值;上面 720 块保持原样。
   *
   * 注释写在块内:本文件 <style> 顶层已有注释,stylelint order/order 已在报错,
   * --fix 会把 @media 全部提到基础规则之上(既有行为,非本次引入)。这两条不受影响 ——
   * min-height 与 Element Plus 的 height 是不同属性,不参与同属性层叠。 */
  :deep(.el-button) {
    min-height: 44px;
  }
  :deep(.el-tabs__item) {
    min-height: 44px;
  }
  .oe-attempt-chip {
    min-height: 44px;
  }
}
</style>
