<script setup lang="ts">
import { ref, computed, onMounted, onBeforeUnmount, watch } from "vue";
import { useRoute } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { http } from "@/utils/http";
import {
  type ExamAiDetail,
  type ExamAiScoreItem,
  type ExamGradeEvent,
  type ExamRubricItem,
  papersApi,
  type ExamPaper,
  attemptsApi
} from "@/api/exam";
import {
  applyCurrentAiPollingResult,
  createAiGradeBusyOwner,
  createAiPollingLifecycle,
  hasFailedAiAnswers,
  hasUnfinishedAiAnswers,
  runWithAiGradeBusyOwnership
} from "./examAiPolling";
import { examAttemptStatus } from "./examAttemptStatus";

defineOptions({ name: "PortalAdminExamAttempts" });

const route = useRoute();

interface Attempt {
  id: number;
  paper_id: number | null;
  paper_name?: string;
  candidate_name: string;
  candidate_phone: string;
  started_at: string;
  submitted_at: string | null;
  duration_seconds: number | null;
  score_objective: number | null;
  score_subjective: number | null;
  score_total: number | null;
  status: string;
  ai_pending_count: number;
  ai_failed_count: number;
  cheating_count?: number;
  is_cheating?: boolean;
  cheating_at?: string | null;
  // ---- 来源(设计 §7.2)---- 面试答卷的 user_id / assignment_id / batch_id 都是 null
  source?: string | null;
  user_id?: number | null;
  user_username?: string | null;
  assignment_id?: number | null;
  batch_id?: number | null;
  attempt_no?: number | null;
}

interface Detail {
  question_id: number;
  section: string;
  section_no: number;
  type: string;
  title: string;
  title_image_url: string | null;
  score: number;
  // 多选题「漏选得分」冻结值,仅 multi_choice 下发;null / 缺省 = 全对才给分
  miss_score?: number | null;
  options_displayed:
    | { displayed_key: string; real_key: string; text: string }[]
    | null;
  correct_key_real: string | null;
  correct_key_displayed: string | null;
  correct_keys_displayed: string[] | null;
  reference_answer: string | null;
  rubric_items: ExamRubricItem[] | null;
  your_answer_key: string | null;
  your_answer_text: string | null;
  your_answer_keys: string[] | null;
  your_answer_blanks: string[] | null;
  is_correct: boolean | null;
  rule_score: number | null;
  manual_score: number | null;
  reviewer_comment: string | null;
  ai_score: number | null;
  ai_feedback: string | null;
  ai_detail: ExamAiDetail | null;
  ai_status: string | null;
}

interface AttemptDetail extends Attempt {
  ip: string | null;
  user_agent: string | null;
  section_labels?: Record<string, string>;
  section_order?: string[];
  details: Detail[];
  grade_events: ExamGradeEvent[];
}

// section 中文 — 优先使用答卷快照,兜底 5 个 legacy short label(空间小用短名)
const SECTION_LABELS_FALLBACK: Record<string, string> = {
  verbal: "言语",
  logic: "判断",
  quant: "数量",
  definition: "定义",
  data_analysis: "资料"
};
const sectionLabelMap = ref<Record<string, string>>({
  ...SECTION_LABELS_FALLBACK
});
function sectionLabelOf(key: string): string {
  return sectionLabelMap.value[key] || SECTION_LABELS_FALLBACK[key] || key;
}
function setAttemptSectionLabels(labels?: Record<string, string>) {
  sectionLabelMap.value = { ...SECTION_LABELS_FALLBACK, ...(labels || {}) };
}

// 试卷(Paper)— 筛选下拉(含「全部试卷」)+ 记录行的所属卷名映射
const papers = ref<ExamPaper[]>([]);
function paperNameOf(id: number | null): string {
  return papers.value.find(p => p.id === id)?.name || "—";
}
function attemptPaperName(attempt: Attempt): string {
  return attempt.paper_name || paperNameOf(attempt.paper_id);
}
async function loadPapers() {
  try {
    const res: any = await papersApi.list();
    papers.value = (res.data ?? res) as ExamPaper[];
  } catch (e: any) {
    if (import.meta.env.DEV)
      console.warn("[exam-attempts] loadPapers failed", e);
  }
}

const list = ref<Attempt[]>([]);
const loading = ref(false);

// ---------- 批次 / 指派追溯(设计 §8.2 答卷入口)----------
// 考试指派页的「答卷」入口带 ?batch_id= / ?assignment_id= 跳进来,列表就只显示该批次 / 该人的答卷,
// 复用后端 /attempts 已有的同名参数。没有 query 时两者都是 null,行为与改动前完全一致。
// 在 setup 阶段直接读 query 初始化(不放 onMounted):这样赋值发生在下面的 watch 注册之前,
// 不会因为「初始化即变更」多打一次请求。
function readIdQuery(raw: unknown): number | null {
  const v = Array.isArray(raw) ? raw[0] : raw;
  if (v == null || v === "") return null;
  const n = Number(v);
  return Number.isInteger(n) && n > 0 ? n : null;
}
const filterBatchId = ref<number | null>(readIdQuery(route.query.batch_id));
const filterAssignmentId = ref<number | null>(
  readIdQuery(route.query.assignment_id)
);

// 追溯范围提示:后端过滤是隐形的,不给个可见的出口用户会以为「记录丢了」
const scopeNote = computed(() => {
  if (filterAssignmentId.value !== null)
    return `只看指派 #${filterAssignmentId.value} 的答卷`;
  if (filterBatchId.value !== null)
    return `只看指派批次 #${filterBatchId.value} 的答卷`;
  return "";
});
function clearScope() {
  filterBatchId.value = null;
  filterAssignmentId.value = null;
}

// ---------- 过滤状态 ----------
const filterPaperId = ref<number | null>(null); // 试卷筛选(null = 全部试卷,走后端 paper_id 参数)
const filterSource = ref<"" | "interview" | "employee">(""); // 来源筛选(空 = 全部,走后端 source 参数)
const filterStatus = ref<"all" | "in_progress" | "submitted" | "graded">("all");
const filterCheating = ref(false); // 仅作弊 toggle
const search = ref(""); // 姓名 / 手机 实时过滤
const dateRange = ref<[string, string] | null>(null); // 日期范围(YYYY-MM-DD)

// ---------- 抽屉 ----------
const drawerVisible = ref(false);
const drawerLoading = ref(false);
const detail = ref<AttemptDetail | null>(null);
const grading = ref<
  Record<number, { score: number; comment: string; dirty: boolean }>
>({});
const saveGrading = ref(false);

// ---------- 加载(一次拉全量,后续过滤纯前端) ----------
async function fetchAttemptList(): Promise<Attempt[]> {
  const params: Record<string, unknown> = {};
  if (filterPaperId.value) params.paper_id = filterPaperId.value;
  if (filterSource.value) params.source = filterSource.value;
  if (filterBatchId.value) params.batch_id = filterBatchId.value;
  if (filterAssignmentId.value) params.assignment_id = filterAssignmentId.value;
  return http.request<Attempt[]>("get", "/api/exam-admin/attempts", {
    params
  });
}

function applyAttemptList(data: Attempt[]) {
  list.value = data;
}

async function loadList() {
  loading.value = true;
  try {
    applyAttemptList(await fetchAttemptList());
  } catch (e: any) {
    ElMessage.error(e?.message || "加载失败");
  } finally {
    loading.value = false;
  }
}
onMounted(() => {
  loadList();
  loadPapers();
});
watch([filterPaperId, filterSource, filterBatchId, filterAssignmentId], () =>
  loadList()
);

// ---------- 统计(基于 list) ----------
// 注意口径:list 是**后端已经收窄过**的结果 —— 试卷 / 来源 / 批次 / 指派 这四个筛选走服务端参数,
// 一动就重新拉数,这些卡片跟着一起变(如选「来源=员工」,下面就只统计员工答卷)。
// 只有前端过滤(状态 tab / 仅作弊 / 搜索 / 日期)不影响这里 —— 那才是 visibleList 的事。
const stats = computed(() => {
  const total = list.value.length;
  const submitted = list.value.filter(a => a.status === "submitted").length;
  const graded = list.value.filter(a => a.status === "graded").length;
  const inProgress = list.value.filter(a => a.status === "in_progress").length;
  const cheating = list.value.filter(a => a.is_cheating).length;
  const scores = list.value
    .filter(a => a.score_total != null)
    .map(a => a.score_total!);
  const avg = scores.length
    ? Math.round(scores.reduce((a, b) => a + b, 0) / scores.length)
    : 0;
  const max = scores.length ? Math.max(...scores) : 0;
  const min = scores.length ? Math.min(...scores) : 0;
  return {
    total,
    submitted,
    graded,
    inProgress,
    cheating,
    avg,
    max,
    min,
    scored: scores.length
  };
});

// ---------- 状态 tab 各自的总数(显示在 tab 后面) ----------
const tabCounts = computed(() => ({
  all: list.value.length,
  in_progress: stats.value.inProgress,
  submitted: stats.value.submitted,
  graded: stats.value.graded
}));

// ---------- 过滤后的可见列表 ----------
const visibleList = computed(() => {
  let arr = list.value;

  // 状态
  if (filterStatus.value !== "all") {
    arr = arr.filter(a => a.status === filterStatus.value);
  }
  // 作弊
  if (filterCheating.value) {
    arr = arr.filter(a => !!a.is_cheating);
  }
  // 关键字(姓名 / 手机,前缀 + 包含)
  const kw = search.value.trim().toLowerCase();
  if (kw) {
    arr = arr.filter(
      a =>
        (a.candidate_name || "").toLowerCase().includes(kw) ||
        (a.candidate_phone || "").toLowerCase().includes(kw)
    );
  }
  // 日期范围(按 started_at 当地日期匹配)
  if (dateRange.value && dateRange.value[0] && dateRange.value[1]) {
    const [from, to] = dateRange.value;
    const fromTs = new Date(from + "T00:00:00").getTime();
    // 截止日是当天 23:59:59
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
    filterPaperId.value !== null ||
    filterSource.value !== "" ||
    filterBatchId.value !== null ||
    filterAssignmentId.value !== null ||
    filterStatus.value !== "all" ||
    filterCheating.value ||
    search.value.trim().length > 0 ||
    !!(dateRange.value && dateRange.value[0])
);

function clearAllFilters() {
  filterPaperId.value = null;
  filterSource.value = "";
  filterStatus.value = "all";
  filterCheating.value = false;
  search.value = "";
  dateRange.value = null;
  clearScope();
}

// 来源展示:面试答卷 source 为 "interview"(历史记录可能是 null)且 user_id 为 null —— 都按面试渲染,
// 账号 / 批次列对它们显示「—」,其余列与改动前完全一致。
function isEmployeeAttempt(row: Attempt): boolean {
  return row.source === "employee";
}

// fill_blank / subjective 走 AI 判分(ai_status);single_choice / multi_choice 走规则判分(is_correct)
function isAiType(type: string): boolean {
  return type === "fill_blank" || type === "subjective";
}
function isPicked(q: Detail, key: string): boolean {
  return q.type === "multi_choice"
    ? (q.your_answer_keys || []).includes(key)
    : q.your_answer_key === key;
}
function isCorrectOpt(q: Detail, key: string): boolean {
  return q.type === "multi_choice"
    ? (q.correct_keys_displayed || []).includes(key)
    : q.correct_key_displayed === key;
}
/** 单一真相:一个选项只出一个徽标(网格恒 3 列,不会折行),同时决定整行染色。
 *  多选按「候选人对这一项的处置对不对」四态:选对(绿)/ 漏选(琥珀)/ 错选(红)/ 未涉及(中性);
 *  漏选才是丢分原因,不能和选对同为绿。文字自带语义,不靠色相区分。
 *  单选沿用本页原有语义与配色(作答=品牌色、正确答案=绿),只是把两个徽标并成一个。 */
type OptTone = "right" | "miss" | "wrong" | "pick";
interface OptMark {
  text: string;
  tone: OptTone;
}
function optionMark(q: Detail, key: string): OptMark | null {
  const picked = isPicked(q, key);
  const correct = isCorrectOpt(q, key);
  if (q.type === "multi_choice") {
    if (correct && picked) return { text: "选对", tone: "right" };
    if (correct) return { text: "漏选", tone: "miss" };
    if (picked) return { text: "错选", tone: "wrong" };
    return null;
  }
  if (picked && correct) return { text: "候选人作答 · 正确", tone: "right" };
  if (picked) return { text: "候选人作答", tone: "pick" };
  if (correct) return { text: "正确答案", tone: "right" };
  return null;
}
/** 行染色与徽标配色同源;返回 "" = 该项无徽标,保持中性 */
function optionToneClass(q: Detail, key: string): string {
  const mark = optionMark(q, key);
  return mark ? `t-${mark.tone}` : "";
}
function optionMarkText(q: Detail, key: string): string {
  return optionMark(q, key)?.text || "";
}
/** 多选题计分规则(漏选与错选的后果不同,得把规则写在题头)。miss_score 来自答卷冻结值。 */
function multiRuleText(q: Detail): string {
  return q.miss_score != null ? `漏选得 ${q.miss_score} 分` : "全对才给分";
}
// 多选漏选部分分:得了分但非满分(0 < rule_score < 满分)
function isPartialMulti(q: Detail): boolean {
  return (
    q.type === "multi_choice" &&
    q.rule_score != null &&
    q.rule_score > 0 &&
    q.rule_score < q.score
  );
}
function aiScoreItems(q: Detail): ExamAiScoreItem[] {
  return q.ai_detail?.items || q.ai_detail?.blanks || [];
}
function aiScoreItemLabel(q: Detail, item: ExamAiScoreItem): string {
  if (q.type === "subjective") {
    return q.rubric_items?.[item.i]?.criterion || `评分点 ${item.i + 1}`;
  }
  return `第 ${item.i + 1} 空`;
}
function aiScoreItemPoints(q: Detail, item: ExamAiScoreItem): string {
  const points = q.rubric_items?.[item.i]?.points;
  if (q.type !== "subjective" || !points)
    return `完成度 ${Math.round(item.score * 100)}%`;
  return `完成度 ${Math.round(item.score * 100)}% · ${points} 分`;
}
function eventQuestionLabel(event: ExamGradeEvent): string {
  const index =
    detail.value?.details.findIndex(
      question => question.question_id === event.question_id
    ) ?? -1;
  return index >= 0 ? `第 ${index + 1} 题` : `题目 #${event.question_id}`;
}

// ---------- 抽屉:详情 / 评分 ----------
async function fetchAttemptDetail(id: number): Promise<AttemptDetail> {
  return http.request<AttemptDetail>("get", `/api/exam-admin/attempts/${id}`);
}

function applyAttemptDetail(data: AttemptDetail) {
  detail.value = data;
  setAttemptSectionLabels(data.section_labels);
  grading.value = {};
  for (const d of data.details) {
    if (isAiType(d.type)) {
      grading.value[d.question_id] = {
        score: d.manual_score ?? d.ai_score ?? 0,
        comment: d.reviewer_comment ?? "",
        dirty: false
      };
    }
  }
}

async function loadDetail(
  id: number,
  keepOpenOnError = false,
  generation?: number
) {
  const acceptsResult = () =>
    generation === undefined || aiPollingLifecycle.accepts(generation, id);
  drawerLoading.value = true;
  try {
    const data = await fetchAttemptDetail(id);
    if (!acceptsResult()) return;
    applyAttemptDetail(data);
  } catch (e: any) {
    if (!acceptsResult()) return;
    ElMessage.error(e?.message || "加载详情失败");
    if (!keepOpenOnError) drawerVisible.value = false;
  } finally {
    if (acceptsResult()) drawerLoading.value = false;
  }
}
function markGradingDirty(questionId: number) {
  grading.value[questionId].dirty = true;
}

const hasDirtyGrading = computed(() =>
  Object.values(grading.value).some(item => item.dirty)
);
async function openDetail(row: Attempt) {
  let generation = aiPollingLifecycle.generationForAttempt(row.id);
  if (generation === null) {
    generation = stopAiPolling();
    aiPollingLifecycle.bind(generation, row.id);
  }
  drawerVisible.value = true;
  detail.value = null;
  await loadDetail(row.id, false, generation);
}

// submitted 且有主观/填空题 AI 判分待处理(pending/failed)— 高亮提示 + 驱动「AI 判分/重判」按钮
const needsAiGrade = computed(() => {
  const d = detail.value;
  if (!d || d.status !== "submitted") return false;
  return hasUnfinishedAiAnswers(d.details) || hasFailedAiAnswers(d.details);
});

const AI_POLL_INTERVAL_MS = 3_000;
const AI_POLL_DEADLINE_MS = 2 * 60_000;
let aiPollTimer: ReturnType<typeof setTimeout> | null = null;
let aiPollDeadlineAt = 0;
const aiPollingLifecycle = createAiPollingLifecycle();

function stopAiPolling(): number {
  if (aiPollTimer !== null) {
    clearTimeout(aiPollTimer);
    aiPollTimer = null;
  }
  aiPollDeadlineAt = 0;
  return aiPollingLifecycle.invalidate();
}

function finishAiPollingAtDeadline(generation: number, attemptId: number) {
  if (!aiPollingLifecycle.accepts(generation, attemptId)) return;
  stopAiPolling();
  ElMessage.info("AI 判分仍在后台进行,请稍后刷新查看");
}

function scheduleAiPoll(attemptId: number, generation: number) {
  aiPollTimer = setTimeout(() => {
    void pollAiGrading(attemptId, generation);
  }, AI_POLL_INTERVAL_MS);
}

async function pollAiGrading(attemptId: number, generation: number) {
  aiPollTimer = null;
  if (!aiPollingLifecycle.accepts(generation, attemptId)) return;
  if (Date.now() >= aiPollDeadlineAt) {
    finishAiPollingAtDeadline(generation, attemptId);
    return;
  }

  try {
    const detailResult = await applyCurrentAiPollingResult(
      aiPollingLifecycle,
      generation,
      attemptId,
      () => fetchAttemptDetail(attemptId),
      applyAttemptDetail
    );
    if (!detailResult.accepted) return;
    const data = detailResult.value;

    const listResult = await applyCurrentAiPollingResult(
      aiPollingLifecycle,
      generation,
      attemptId,
      fetchAttemptList,
      applyAttemptList
    );
    if (!listResult.accepted) return;

    if (
      hasFailedAiAnswers(data.details) ||
      !hasUnfinishedAiAnswers(data.details)
    ) {
      stopAiPolling();
      return;
    }
  } catch {
    if (!aiPollingLifecycle.accepts(generation, attemptId)) return;
  }

  if (Date.now() >= aiPollDeadlineAt) {
    finishAiPollingAtDeadline(generation, attemptId);
    return;
  }
  scheduleAiPoll(attemptId, generation);
}

function startAiPolling(attemptId: number, generation: number) {
  if (!aiPollingLifecycle.accepts(generation, attemptId)) return;
  if (aiPollTimer !== null) clearTimeout(aiPollTimer);
  aiPollTimer = null;
  if (!aiPollingLifecycle.bind(generation, attemptId)) return;
  aiPollDeadlineAt = Date.now() + AI_POLL_DEADLINE_MS;
  scheduleAiPoll(attemptId, generation);
}

function showAiQueueMessage(queued: number, alreadyPending: number) {
  if (queued > 0) {
    ElMessage.success("已加入后台判分");
  } else if (alreadyPending > 0) {
    ElMessage.info("后台正在判分");
  } else {
    ElMessage.info("没有需要重新判分的题目");
  }
}

async function handleAiGradeQueued(
  attemptId: number,
  queued: number,
  alreadyPending: number,
  stopWhenDrawerClosed = false
) {
  const generation = stopAiPolling();
  aiPollingLifecycle.bind(generation, attemptId);
  showAiQueueMessage(queued, alreadyPending);
  if (stopWhenDrawerClosed && !drawerVisible.value) return;

  try {
    const detailResult = await applyCurrentAiPollingResult(
      aiPollingLifecycle,
      generation,
      attemptId,
      () => fetchAttemptDetail(attemptId),
      applyAttemptDetail
    );
    if (!detailResult.accepted) return;
    if (stopWhenDrawerClosed && !drawerVisible.value) return;
    const data = detailResult.value;

    const listResult = await applyCurrentAiPollingResult(
      aiPollingLifecycle,
      generation,
      attemptId,
      fetchAttemptList,
      applyAttemptList
    );
    if (!listResult.accepted) return;

    if (
      (!stopWhenDrawerClosed || drawerVisible.value) &&
      !hasFailedAiAnswers(data.details) &&
      hasUnfinishedAiAnswers(data.details)
    ) {
      startAiPolling(attemptId, generation);
    }
  } catch (e: any) {
    if (!aiPollingLifecycle.accepts(generation, attemptId)) return;
    ElMessage.error(e?.message || "刷新判分状态失败");
    if (
      (!stopWhenDrawerClosed || drawerVisible.value) &&
      (queued > 0 || alreadyPending > 0)
    ) {
      startAiPolling(attemptId, generation);
    }
  }
}

watch(drawerVisible, visible => {
  if (!visible) stopAiPolling();
});
onBeforeUnmount(stopAiPolling);

const aiGrading = ref(false);
async function aiGradeAttempt() {
  if (!detail.value) return;
  const id = detail.value.id;
  const requestGeneration = stopAiPolling();
  aiPollingLifecycle.bind(requestGeneration, id);
  aiGrading.value = true;
  try {
    const result = await attemptsApi.aiGrade(id);
    if (!aiPollingLifecycle.accepts(requestGeneration, id)) return;
    await handleAiGradeQueued(id, result.queued, result.already_pending, true);
  } catch (e: any) {
    if (!aiPollingLifecycle.accepts(requestGeneration, id)) return;
    ElMessage.error(e?.response?.data?.detail || e?.message || "AI 判分失败");
  } finally {
    aiGrading.value = false;
  }
}

// 列表行内「AI 判分」— 无需打开抽屉,直接对该条答题记录判分后刷新列表
const aiGradingRowId = ref<number | null>(null);
const aiGradeBusyOwner = createAiGradeBusyOwner();
async function aiGradeRow(row: Attempt) {
  await runWithAiGradeBusyOwnership(
    aiGradeBusyOwner,
    row.id,
    async () => {
      const requestGeneration = stopAiPolling();
      aiPollingLifecycle.bind(requestGeneration, row.id);
      try {
        const result = await attemptsApi.aiGrade(row.id);
        if (!aiPollingLifecycle.accepts(requestGeneration, row.id)) return;
        await handleAiGradeQueued(
          row.id,
          result.queued,
          result.already_pending
        );
      } catch (e: any) {
        if (!aiPollingLifecycle.accepts(requestGeneration, row.id)) return;
        ElMessage.error(
          e?.response?.data?.detail || e?.message || "AI 判分失败"
        );
      }
    },
    attemptId => {
      aiGradingRowId.value = attemptId;
    }
  );
}

async function submitGrading() {
  if (!detail.value) return;
  const items = Object.entries(grading.value)
    .filter(([, g]) => g.dirty)
    .map(([qid, g]) => ({
      question_id: Number(qid),
      manual_score: g.score,
      reviewer_comment: g.comment || null
    }));
  if (items.length === 0) {
    ElMessage.warning("没有已修改的人工评分");
    return;
  }
  saveGrading.value = true;
  try {
    const res: any = await http.post(
      `/api/exam-admin/attempts/${detail.value.id}/grade`,
      { data: items }
    );
    const r = res.data ?? res;
    ElMessage.success(
      `已评分,AI 题 ${r.score_subjective} 分 / 总分 ${r.score_total}`
    );
    await loadDetail(detail.value.id, true);
    loadList();
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "保存失败");
  } finally {
    saveGrading.value = false;
  }
}

async function removeAttempt(row: Attempt) {
  try {
    await ElMessageBox.confirm(
      `确定删除「${row.candidate_name}」的答题记录?此操作不可恢复`,
      "删除答题记录",
      {
        type: "warning",
        confirmButtonText: "永久删除",
        cancelButtonText: "取消",
        confirmButtonClass: "el-button--danger"
      }
    );
    await http.delete(`/api/exam-admin/attempts/${row.id}`);
    ElMessage.success("已删除");
    loadList();
  } catch (e: any) {
    if (e === "cancel" || e === "close") return;
    ElMessage.error(e?.message || "删除失败");
  }
}

// ---------- 展示 ----------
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
  <div v-loading="loading" class="ea-page">
    <!-- ============== Sticky page head ============== -->
    <div class="page-head">
      <h2>面试记录</h2>
    </div>

    <!-- ============== 统计条 4 格 ============== -->
    <div class="ea-hero">
      <div class="eh-block">
        <div class="eh-eyebrow">总答题</div>
        <div class="eh-num mono">{{ stats.total }}</div>
        <div class="eh-unit">条记录</div>
      </div>
      <div
        class="eh-block"
        :class="{ has: stats.submitted > 0 }"
        data-tone="warning"
      >
        <div class="eh-eyebrow">待评分</div>
        <div class="eh-num mono">{{ stats.submitted }}</div>
        <div class="eh-unit">
          {{ stats.submitted > 0 ? "需手动评" : "全部已评" }}
        </div>
      </div>
      <div class="eh-block eh-block-muted">
        <div class="eh-eyebrow">已完成</div>
        <div class="eh-num mono">{{ stats.graded }}</div>
        <div class="eh-unit">已发送结果</div>
      </div>
      <div
        class="eh-block"
        :class="{ has: stats.cheating > 0 }"
        data-tone="danger"
      >
        <div class="eh-eyebrow">作弊</div>
        <div class="eh-num mono">{{ stats.cheating }}</div>
        <div class="eh-unit">
          {{ stats.cheating > 0 ? "需注意" : "无作弊判定" }}
        </div>
      </div>
    </div>

    <!-- ============== 总览副条:平均/最高/最低分 ============== -->
    <div v-if="stats.scored > 0" class="ea-meta">
      <span class="em-pair">
        <span class="em-eyebrow mono">AVG</span>
        <b class="em-num mono">{{ stats.avg }}</b>
      </span>
      <span class="em-x">·</span>
      <span class="em-pair">
        <span class="em-eyebrow mono">MAX</span>
        <b class="em-num mono">{{ stats.max }}</b>
      </span>
      <span class="em-x">·</span>
      <span class="em-pair">
        <span class="em-eyebrow mono">MIN</span>
        <b class="em-num mono">{{ stats.min }}</b>
      </span>
      <span class="em-spacer" />
      <span class="em-note">基于 {{ stats.scored }} 份已评分答卷</span>
    </div>

    <!-- 从考试指派页追溯进来时的范围提示 —— 后端过滤是隐形的,必须给个可见的出口 -->
    <div v-if="scopeNote" class="ea-scope">
      <span class="es-text">{{ scopeNote }}</span>
      <el-button link type="primary" @click="clearScope"
        >显示全部答卷</el-button
      >
    </div>

    <!-- ============== 工具行:搜索 + 日期 + 刷新 ============== -->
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

      <el-select
        v-model="filterSource"
        placeholder="全部来源"
        size="default"
        class="qt-source-select"
      >
        <el-option label="全部来源" value="" />
        <el-option label="面试" value="interview" />
        <el-option label="员工" value="employee" />
      </el-select>

      <el-select
        v-model="filterPaperId"
        placeholder="全部试卷"
        size="default"
        class="qt-paper-select"
      >
        <el-option label="全部试卷" :value="null" />
        <el-option
          v-for="p in papers"
          :key="p.id"
          :label="p.name"
          :value="p.id"
        />
      </el-select>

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

    <!-- ============== Tabs(状态切换 + 仅作弊 toggle) ============== -->
    <div class="ea-tabs">
      <div class="tabs">
        <button
          v-for="t in [
            { k: 'all', label: '全部' },
            { k: 'in_progress', label: '进行中' },
            { k: 'submitted', label: '待评分' },
            { k: 'graded', label: '已完成' }
          ]"
          :key="t.k"
          class="tab"
          :class="{
            active: filterStatus === t.k,
            danger: t.k === 'submitted' && tabCounts.submitted > 0
          }"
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
      <span class="ea-tabs-spacer" />
      <button
        class="cheat-toggle"
        :class="{ active: filterCheating }"
        type="button"
        @click="filterCheating = !filterCheating"
      >
        <span class="ct-dot" :class="{ on: filterCheating }" />
        仅作弊
        <span v-if="stats.cheating > 0" class="ct-count mono">{{
          stats.cheating
        }}</span>
      </button>
    </div>

    <!-- ============== 列表(单白卡 wrap 表格) ============== -->
    <section class="ea-list">
      <div v-if="!visibleList.length" class="q-empty">
        <div class="qe-mark mono">∅</div>
        <div class="qe-title">没有符合筛选的答题记录</div>
        <div class="qe-sub">
          {{ filterActive ? "试着清除部分筛选条件" : "还没有任何答题记录" }}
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
        class="ea-table"
        style="cursor: pointer"
        @row-click="openDetail"
      >
        <el-table-column prop="candidate_name" label="姓名" min-width="150">
          <template #default="{ row }">
            <span class="cell-name">{{ row.candidate_name }}</span>
            <span v-if="row.is_cheating" class="cheat-tag" title="判定作弊"
              >作弊</span
            >
            <span
              v-else-if="row.cheating_count && row.cheating_count > 0"
              class="cheat-tag warn"
              :title="`切屏 ${row.cheating_count} 次`"
              >切屏 {{ row.cheating_count }}</span
            >
          </template>
        </el-table-column>

        <el-table-column label="试卷" width="130">
          <template #default="{ row }">
            <span class="cell-mono mono">{{ attemptPaperName(row) }}</span>
          </template>
        </el-table-column>

        <el-table-column prop="candidate_phone" label="手机" width="140">
          <template #default="{ row }">
            <span class="cell-mono mono">{{ row.candidate_phone }}</span>
          </template>
        </el-table-column>

        <!-- 员工来源答卷才有账号 / 批次;面试答卷 user_id 为 null,显示「—」 -->
        <el-table-column label="账号" width="150">
          <template #default="{ row }">
            <span
              v-if="isEmployeeAttempt(row) && row.user_username"
              class="cell-mono mono"
            >
              {{ row.user_username }}
              <span
                v-if="row.attempt_no && row.attempt_no > 1"
                class="attempt-no"
              >
                第 {{ row.attempt_no }} 次
              </span>
            </span>
            <span v-else class="cell-empty mono">—</span>
          </template>
        </el-table-column>

        <el-table-column label="批次" width="90">
          <template #default="{ row }">
            <span v-if="row.batch_id != null" class="cell-mono mono"
              >#{{ row.batch_id }}</span
            >
            <span v-else class="cell-empty mono">—</span>
          </template>
        </el-table-column>

        <el-table-column label="开始" width="140">
          <template #default="{ row }">
            <span class="cell-time mono">{{
              fmtDateShort(row.started_at)
            }}</span>
          </template>
        </el-table-column>

        <el-table-column label="用时" width="100">
          <template #default="{ row }">
            <span class="cell-mono mono">{{
              fmtDuration(row.duration_seconds)
            }}</span>
          </template>
        </el-table-column>

        <el-table-column label="客观" width="80" align="center">
          <template #default="{ row }">
            <span v-if="row.score_objective != null" class="cell-mono mono">{{
              row.score_objective
            }}</span>
            <span v-else class="cell-empty mono">—</span>
          </template>
        </el-table-column>

        <el-table-column label="主观" width="80" align="center">
          <template #default="{ row }">
            <span v-if="row.score_subjective != null" class="cell-mono mono">{{
              row.score_subjective
            }}</span>
            <span v-else class="cell-empty mono">—</span>
          </template>
        </el-table-column>

        <el-table-column label="总分" width="80" align="center">
          <template #default="{ row }">
            <span v-if="row.score_total != null" class="cell-total mono">{{
              row.score_total
            }}</span>
            <span v-else class="cell-empty mono">—</span>
          </template>
        </el-table-column>

        <el-table-column label="状态" width="150">
          <template #default="{ row }">
            <span
              class="status-pill"
              :class="`status-${examAttemptStatus(row).type}`"
            >
              {{ examAttemptStatus(row).label }}
            </span>
          </template>
        </el-table-column>

        <el-table-column label="操作" width="200" fixed="right">
          <template #default="{ row }">
            <button class="rowbtn" type="button" @click.stop="openDetail(row)">
              查看
            </button>
            <button
              v-if="row.status !== 'in_progress'"
              class="rowbtn"
              type="button"
              :disabled="aiGradingRowId === row.id"
              @click.stop="aiGradeRow(row)"
            >
              {{ aiGradingRowId === row.id ? "判分中…" : "AI 判分" }}
            </button>
            <button
              class="rowbtn rowbtn-danger"
              type="button"
              @click.stop="removeAttempt(row)"
            >
              删除
            </button>
          </template>
        </el-table-column>
      </el-table>
    </section>

    <!-- ============== 抽屉(详情 + 评分) ============== -->
    <el-drawer
      v-model="drawerVisible"
      :title="`${detail?.candidate_name || ''} · 答题详情`"
      direction="rtl"
      size="780px"
    >
      <div v-if="detail" v-loading="drawerLoading" class="dr-body">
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
            <span class="ds-label mono">EXAM</span>
            <span>{{ attemptPaperName(detail) }}</span>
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
            <span class="ds-label mono">IP</span>
            <span class="mono ds-time">{{ detail.ip || "—" }}</span>
          </div>
          <div
            v-if="(detail.cheating_count ?? 0) > 0 || detail.is_cheating"
            class="ds-row"
          >
            <span class="ds-label mono">CHEAT</span>
            <span class="ds-cheat">
              <span v-if="detail.is_cheating" class="cheat-tag">作弊</span>
              <span class="mono">
                切屏 {{ detail.cheating_count ?? 0 }} 次
                <template v-if="detail.cheating_at">
                  <span class="ds-x">·</span>
                  判定时间 {{ fmtDate(detail.cheating_at) }}
                </template>
              </span>
            </span>
          </div>
          <div class="ds-row ds-score-row">
            <span class="ds-label mono">SCORE</span>
            <span class="ds-scores">
              <span class="ds-score-pair">
                <span class="ds-score-lab">客观</span>
                <strong class="ds-score-num mono">{{
                  detail.score_objective ?? "—"
                }}</strong>
              </span>
              <span class="ds-x">·</span>
              <span class="ds-score-pair">
                <span class="ds-score-lab">主观</span>
                <strong class="ds-score-num mono">{{
                  detail.score_subjective ?? "—"
                }}</strong>
              </span>
              <span class="ds-x">·</span>
              <span class="ds-score-pair">
                <span class="ds-score-lab">总分</span>
                <strong class="ds-score-num ds-score-total mono">{{
                  detail.score_total ?? "—"
                }}</strong>
              </span>
            </span>
          </div>
          <div v-if="needsAiGrade" class="ds-ai-banner">
            <span class="mono">⚠</span> 有主观 / 填空题待 AI
            判分或判分失败,点击下方「AI 判分 / 重判」处理
          </div>
        </section>

        <!-- 题目列表 -->
        <section class="d-questions">
          <div class="dq-eyebrow">题目作答</div>
          <article
            v-for="(q, i) in detail.details"
            :key="q.question_id"
            class="dq-item"
            :class="{
              correct: q.is_correct === true,
              partial: isPartialMulti(q),
              wrong:
                (q.is_correct === false && !isPartialMulti(q)) ||
                (isAiType(q.type) &&
                  q.manual_score === null &&
                  q.ai_status === 'failed'),
              pending:
                isAiType(q.type) &&
                q.manual_score === null &&
                (q.ai_status === 'pending' || !q.ai_status)
            }"
          >
            <div class="dq-head">
              <span class="dq-no mono">{{
                String(i + 1).padStart(2, "0")
              }}</span>
              <span class="dq-section"
                >{{ sectionLabelOf(q.section) }} · #{{ q.section_no }}</span
              >
              <span class="dq-score">{{ q.score }} 分</span>
              <span v-if="q.type === 'multi_choice'" class="dq-rule">
                {{ multiRuleText(q) }}
              </span>
              <span v-if="isPartialMulti(q)" class="dq-mark partial"
                >漏选 · {{ q.rule_score }}/{{ q.score }} 分</span
              >
              <span v-else-if="q.is_correct === true" class="dq-mark ok"
                >✓ 对</span
              >
              <span v-else-if="q.is_correct === false" class="dq-mark err"
                >✗ 错</span
              >
              <template v-else-if="isAiType(q.type) && q.manual_score === null">
                <span v-if="q.ai_status === 'graded'" class="dq-mark ai"
                  >AI {{ q.ai_score ?? "—" }} 分</span
                >
                <span v-else-if="q.ai_status === 'failed'" class="dq-mark err"
                  >判分失败</span
                >
                <span v-else class="dq-mark hold">AI 判分中</span>
              </template>
            </div>

            <div class="dq-title">{{ q.title }}</div>
            <img
              v-if="q.title_image_url"
              :src="q.title_image_url"
              class="dq-img"
            />

            <div
              v-if="
                (q.type === 'single_choice' || q.type === 'multi_choice') &&
                q.options_displayed
              "
              class="dq-options"
            >
              <div
                v-for="opt in q.options_displayed"
                :key="opt.displayed_key"
                class="dqo"
                :class="optionToneClass(q, opt.displayed_key)"
              >
                <span class="dqo-key mono">{{ opt.displayed_key }}</span>
                <span class="dqo-text">{{ opt.text || "(看上方题图)" }}</span>
                <span
                  v-if="optionMarkText(q, opt.displayed_key)"
                  class="dqo-tag"
                  :class="optionToneClass(q, opt.displayed_key)"
                  >{{ optionMarkText(q, opt.displayed_key) }}</span
                >
              </div>
            </div>

            <div v-else-if="isAiType(q.type)" class="dq-subjective">
              <div class="ds-block">
                <div class="ds-block-label">候选人作答</div>
                <pre v-if="q.type === 'fill_blank'" class="ds-pre">{{
                  q.your_answer_blanks && q.your_answer_blanks.length
                    ? q.your_answer_blanks.join(" / ")
                    : "（未作答）"
                }}</pre>
                <pre v-else class="ds-pre">{{
                  q.your_answer_text || "（未作答）"
                }}</pre>
              </div>
              <div v-if="q.reference_answer" class="ds-block">
                <div class="ds-block-label">参考答案</div>
                <pre class="ds-pre ref">{{ q.reference_answer }}</pre>
              </div>

              <div
                class="ds-ai"
                :class="{
                  failed: q.ai_status === 'failed',
                  pending: q.ai_status === 'pending' || !q.ai_status
                }"
              >
                <div class="ds-ai-eyebrow">AI 判分</div>
                <div v-if="q.ai_status === 'graded'" class="ds-ai-body">
                  AI 得分
                  <strong class="mono">{{ q.ai_score ?? "—" }}</strong> /
                  {{ q.score }}
                  <p v-if="q.ai_feedback" class="ds-ai-feedback">
                    {{ q.ai_feedback }}
                  </p>
                </div>
                <div v-else-if="q.ai_status === 'failed'" class="ds-ai-body">
                  AI 判分失败{{ q.ai_feedback ? "：" + q.ai_feedback : "" }}
                </div>
                <div v-else class="ds-ai-body">AI 判分中…</div>
              </div>

              <div v-if="aiScoreItems(q).length" class="ds-ai-items">
                <div class="ds-ai-items-label">AI 分项判定</div>
                <div
                  v-for="item in aiScoreItems(q)"
                  :key="item.i"
                  class="ds-ai-item"
                >
                  <div class="ds-ai-item-head">
                    <span>{{ aiScoreItemLabel(q, item) }}</span>
                    <span class="mono">{{ aiScoreItemPoints(q, item) }}</span>
                  </div>
                  <p v-if="item.reason" class="ds-ai-item-reason">
                    {{ item.reason }}
                  </p>
                </div>
              </div>

              <div v-if="isAiType(q.type)" class="ds-grading">
                <div class="ds-grading-eyebrow">
                  人工评分(可选,覆盖 AI 判分)
                </div>
                <div class="dsg-row">
                  <label>评分(0 - {{ q.score }})</label>
                  <el-input-number
                    v-if="grading[q.question_id]"
                    v-model="grading[q.question_id].score"
                    :min="0"
                    :max="q.score"
                    style="width: 140px"
                    @change="markGradingDirty(q.question_id)"
                  />
                </div>
                <div class="dsg-row">
                  <label>评语</label>
                  <el-input
                    v-if="grading[q.question_id]"
                    v-model="grading[q.question_id].comment"
                    type="textarea"
                    :rows="2"
                    placeholder="可选"
                    @input="markGradingDirty(q.question_id)"
                  />
                </div>
              </div>
            </div>
          </article>
        </section>

        <section v-if="detail.grade_events.length" class="ds-events">
          <div class="dq-eyebrow">评分记录</div>
          <ol class="ds-event-list">
            <li
              v-for="event in detail.grade_events"
              :key="event.id"
              class="ds-event-item"
            >
              <div class="ds-event-head">
                <span class="ds-event-source" :class="event.source">
                  {{ event.source === "ai" ? "AI 判分" : "人工评分" }}
                </span>
                <span>{{ eventQuestionLabel(event) }}</span>
                <span v-if="event.score != null" class="mono"
                  >{{ event.score }} 分</span
                >
                <span class="mono ds-event-time">{{
                  fmtDate(event.created_at)
                }}</span>
              </div>
              <div class="ds-event-meta">
                {{
                  event.actor_id == null
                    ? "系统记录"
                    : `操作人 #${event.actor_id}`
                }}
              </div>
              <p v-if="event.comment" class="ds-event-comment">
                {{ event.comment }}
              </p>
            </li>
          </ol>
        </section>
      </div>

      <template #footer>
        <div class="dr-footer">
          <el-button @click="drawerVisible = false">关闭</el-button>
          <el-button
            v-if="detail && detail.status !== 'in_progress'"
            :type="needsAiGrade ? 'warning' : 'default'"
            :loading="aiGrading"
            @click="aiGradeAttempt"
          >
            AI 判分 / 重判
          </el-button>
          <el-button
            v-if="detail && Object.keys(grading).length > 0"
            type="primary"
            :disabled="!hasDirtyGrading"
            :loading="saveGrading"
            @click="submitGrading"
          >
            保存评分
          </el-button>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
/* ============================================================
 * Exam Attempts(§2.2 紧凑收敛)
 *   - .page-head 走全局轻量规则,不在本页加装饰
 *   - 统计条:紧凑数字 + sans 标签,无 brand 短条
 *   - quick-tools 行(白卡 wrap):搜索 + 日期 + 刷新
 *   - Tabs 横向 flat + 2px brand 下划 + 仅作弊 quick filter
 *   - 列表:单白卡 wrap el-table,表头 mono uppercase
 * ============================================================ */
.ea-page {
  padding: 0 48px 64px;
  min-height: 100%;

  .mono {
    font-family: var(--font-mono);
    font-feature-settings:
      "tnum" 1,
      "lnum" 1;
  }
}

/* .page-head 走全局规则(src/style/index.scss) */

/* ============================================================ 统计条 4 cell */
.ea-hero {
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
    letter-spacing: 0;
    color: var(--ink-muted);
    font-weight: 500;
  }
  .eh-num {
    font-size: 24px;
    font-weight: 600;
    letter-spacing: -0.02em;
    line-height: 1.1;
    color: var(--ink-strong);
    margin: 2px 0;
  }
  .eh-unit {
    font-size: 13px;
    color: var(--ink-muted);
  }

  &.has[data-tone="warning"] {
    background: color-mix(in srgb, var(--warning) 6%, transparent);
    .eh-eyebrow,
    .eh-num,
    .eh-unit {
      color: var(--warning);
    }
    .eh-unit {
      font-weight: 500;
    }
  }
  &.has[data-tone="danger"] {
    background: color-mix(in srgb, var(--danger) 6%, transparent);
    .eh-eyebrow,
    .eh-num,
    .eh-unit {
      color: var(--danger);
    }
    .eh-unit {
      font-weight: 500;
    }
  }
  &.eh-block-muted .eh-num {
    color: var(--ink-muted);
  }
}
@media (max-width: 900px) {
  .ea-hero {
    grid-template-columns: repeat(2, 1fr);
  }
  .eh-block:nth-child(2n) {
    border-right: 0;
  }
  .eh-block:nth-child(-n + 2) {
    border-bottom: 1px solid var(--line);
  }
}

/* ============================================================ 副条:平均/最高/最低 */
.ea-meta {
  display: flex;
  align-items: baseline;
  gap: 12px;
  margin-bottom: 18px;
  padding: 10px 16px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  flex-wrap: wrap;
}
.em-pair {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
}
.em-eyebrow {
  font-size: 10px;
  letter-spacing: 0.22em;
  text-transform: uppercase;
  color: var(--ink-faint);
  font-weight: 600;
}
.em-num {
  font-size: 18px;
  font-weight: 600;
  letter-spacing: -0.01em;
  color: var(--ink-strong);
}
.em-x {
  color: var(--ink-300);
  font-size: 13px;
  user-select: none;
}
.em-spacer {
  flex: 1;
  min-width: 8px;
}
.em-note {
  font-family: var(--font-sans);
  font-size: 13px;
  color: var(--ink-faint);
  letter-spacing: 0;
}

/* ============ 追溯范围提示(从考试指派页带 batch_id / assignment_id 进来)============
 * 新增块走 Apple HIG 圆角(12px),不用 --radius-* 的小 token(用户铁律)。 */
.ea-scope {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  margin-bottom: 18px;
  padding: 10px 16px;
  background: color-mix(in srgb, var(--brand-600) 8%, transparent);
  border: 1px solid color-mix(in srgb, var(--brand-600) 24%, transparent);
  border-radius: 12px;
}
.es-text {
  font-family: var(--font-sans);
  font-size: 13.5px;
  color: var(--ink-strong);
}

/* ============================================================ 工具行 */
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

  :deep(.el-input__wrapper),
  :deep(.el-select__wrapper) {
    box-shadow: none !important;
    border: 1px solid var(--line);
    border-radius: var(--radius-sm);
    background: var(--surface-base);
    &.is-focus,
    &.is-focused {
      border-color: var(--brand-600) !important;
    }
  }
}
.qt-paper-select {
  width: 160px;
}
.qt-source-select {
  width: 120px;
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

/* ============================================================ Tabs */
.ea-tabs {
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
  &.danger:not(.active) {
    color: var(--warning);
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
  &.danger:not(.active) .tab-count {
    color: var(--warning);
    border-color: var(--warning);
  }
}
.ea-tabs-spacer {
  flex: 1;
  min-width: 8px;
}

/* 仅作弊 toggle */
.cheat-toggle {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 12px;
  margin-bottom: 6px;
  background: transparent;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 500;
  color: var(--ink-muted);
  cursor: pointer;
  transition: all 0.15s ease-out;

  &:hover {
    border-color: var(--danger);
    color: var(--danger);
  }
  &.active {
    background: color-mix(in srgb, var(--danger) 10%, transparent);
    border-color: var(--danger);
    color: var(--danger);
    font-weight: 600;
  }
}
.ct-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--ink-300);
  transition:
    background 0.15s ease-out,
    box-shadow 0.15s ease-out;

  &.on {
    background: var(--danger);
    box-shadow: 0 0 0 3px color-mix(in srgb, var(--danger) 22%, transparent);
  }
}
.ct-count {
  margin-left: 4px;
  font-size: 10.5px;
  letter-spacing: 0.06em;
  padding: 1px 6px;
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--danger) 14%, transparent);
}

/* ============================================================ 列表 */
.ea-list {
  margin-top: 0;
}

/* 空态 */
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
  letter-spacing: 0.04em;
}
.qe-title {
  font-family: var(--font-sans);
  font-size: 18px;
  font-weight: 500;
  color: var(--ink-strong);
  margin-bottom: 8px;
}
.qe-sub {
  font-family: var(--font-sans);
  font-size: 13.5px;
  letter-spacing: 0;
  color: var(--ink-faint);
}
.qe-btn {
  margin-top: 16px;
  padding: 7px 16px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  font-family: var(--font-sans);
  font-size: 13px;
  color: var(--ink-body);
  cursor: pointer;
  transition: all 0.15s ease-out;
  &:hover {
    border-color: var(--brand-600);
    color: var(--brand-600);
  }
}

/* 表格 */
.ea-table {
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
    letter-spacing: 0;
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
  font-size: 13.5px;
  color: var(--ink-muted);
}
.cell-total {
  font-size: 16px;
  font-weight: 700;
  color: var(--brand-600);
  letter-spacing: -0.01em;
}
.cell-empty {
  color: var(--ink-300);
  font-size: 12px;
}

/* 员工重考序号 — 含中文,走 sans 13px(§3.2:中文不进 10-11px mono 标签) */
.attempt-no {
  display: inline-block;
  margin-left: 6px;
  padding: 1px 5px;
  font-family: var(--font-sans);
  font-size: 13px;
  color: var(--ink-muted);
  background: var(--surface-sunken);
  border-radius: var(--radius-sm);
}

/* 状态 pill(替代 el-tag) */
.status-pill {
  display: inline-flex;
  align-items: center;
  padding: 2px 10px;
  border-radius: var(--radius-sm);
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 500;
  letter-spacing: 0;
  border: 1px solid transparent;

  &.status-success {
    background: color-mix(in srgb, var(--success) 12%, transparent);
    color: var(--success);
    border-color: color-mix(in srgb, var(--success) 28%, transparent);
  }
  &.status-warning {
    background: color-mix(in srgb, var(--warning) 12%, transparent);
    color: var(--warning);
    border-color: color-mix(in srgb, var(--warning) 28%, transparent);
  }
  &.status-info {
    background: color-mix(in srgb, var(--brand-600) 8%, transparent);
    color: var(--brand-600);
    border-color: color-mix(in srgb, var(--brand-600) 24%, transparent);
  }
  &.status-danger {
    background: color-mix(in srgb, var(--danger) 12%, transparent);
    color: var(--danger);
    border-color: color-mix(in srgb, var(--danger) 28%, transparent);
  }
}

/* 作弊小标签 */
.cheat-tag {
  display: inline-flex;
  align-items: center;
  margin-left: 8px;
  padding: 1px 8px;
  background: var(--danger);
  color: var(--surface-base);
  border-radius: var(--radius-sm);
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 600;
  letter-spacing: 0;
  vertical-align: middle;

  &.warn {
    background: color-mix(in srgb, var(--warning) 12%, transparent);
    color: var(--warning);
    border: 1px solid color-mix(in srgb, var(--warning) 32%, transparent);
  }
}

/* 行内操作 link */
.rowbtn {
  background: transparent;
  border: 0;
  font-family: var(--font-sans);
  font-size: 13px;
  cursor: pointer;
  padding: 3px 6px;
  letter-spacing: 0;
  color: var(--brand-600);
  transition: color 0.15s ease-out;
  &:hover {
    color: var(--brand-700);
    text-decoration: underline;
    text-underline-offset: 2px;
  }
  &:disabled {
    color: var(--ink-faint);
    cursor: not-allowed;
    &:hover {
      text-decoration: none;
    }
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

/* ============================================================ Drawer */
.dr-body {
  padding: 0 24px;
  display: flex;
  flex-direction: column;
  gap: 22px;
}

/* 摘要面板 */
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
  grid-template-columns: 80px 1fr;
  gap: 12px;
  align-items: baseline;
  font-size: 13.5px;
  color: var(--ink-body);

  &.ds-score-row {
    padding-top: 6px;
    border-top: 1px dashed var(--line);
    margin-top: 4px;
  }
}
.ds-label {
  font-size: 10px;
  letter-spacing: 0.18em;
  color: var(--ink-faint);
  font-weight: 600;
  text-transform: uppercase;
}
.ds-phone {
  margin-left: 6px;
  color: var(--ink-muted);
}
.ds-time {
  font-size: 13.5px;
  color: var(--ink-muted);
}
.ds-x {
  color: var(--ink-300);
  margin: 0 4px;
}
.ds-cheat {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.ds-scores {
  display: inline-flex;
  align-items: baseline;
  gap: 8px;
  flex-wrap: wrap;
}
.ds-score-pair {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
}
.ds-score-lab {
  font-family: var(--font-sans);
  font-size: 13px;
  letter-spacing: 0;
  color: var(--ink-muted);
  font-weight: 600;
}
.ds-score-num {
  font-size: 16px;
  font-weight: 600;
  color: var(--ink-strong);
  letter-spacing: -0.01em;
}
.ds-score-total {
  font-size: 22px;
  font-weight: 700;
  color: var(--brand-600);
  letter-spacing: -0.02em;
}
.ds-ai-banner {
  margin-top: 4px;
  padding: 8px 12px;
  background: color-mix(in srgb, var(--warning) 8%, transparent);
  border: 1px solid color-mix(in srgb, var(--warning) 26%, transparent);
  border-radius: var(--radius-sm);
  font-family: var(--font-sans);
  font-size: 13px;
  color: var(--warning);
  font-weight: 500;
}

/* 题目 */
.d-questions {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.dq-eyebrow {
  font-family: var(--font-sans);
  font-size: 13.5px;
  letter-spacing: 0;
  font-weight: 600;
  color: var(--ink-strong);
  padding-bottom: 6px;
  border-bottom: 1px solid var(--line);
  margin-bottom: 4px;
}

.dq-item {
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  padding: 14px 18px;
  position: relative;

  &::before {
    content: "";
    position: absolute;
    top: -1px;
    bottom: -1px;
    left: -1px;
    width: 3px;
    background: transparent;
    border-radius: var(--radius-md) 0 0 var(--radius-md);
  }
  &.correct::before {
    background: var(--success);
  }
  &.wrong::before {
    background: var(--danger);
  }
  &.wrong {
    background: color-mix(in srgb, var(--danger) 3%, transparent);
  }
  &.pending::before {
    background: var(--warning);
  }
  &.pending {
    background: color-mix(in srgb, var(--warning) 3%, transparent);
  }
  &.partial::before {
    background: var(--warning);
  }
  &.partial {
    background: color-mix(in srgb, var(--warning) 3%, transparent);
  }
}
.dq-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
  font-size: 11px;
}
.dq-no {
  width: 28px;
  height: 22px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  font-size: 11px;
  font-weight: 600;
  color: var(--ink-strong);
  letter-spacing: 0.04em;
}
.dq-section {
  font-family: var(--font-sans);
  letter-spacing: 0;
  color: var(--brand-600);
  font-weight: 600;
  font-size: 13px;
}
.dq-score {
  background: var(--surface-base);
  border: 1px solid var(--line);
  padding: 1px 8px;
  border-radius: var(--radius-sm);
  font-family: var(--font-sans);
  font-size: 13px;
  color: var(--ink-muted);
}
/* 多选题计分规则(全对才给分 / 漏选得 N 分)—— 漏选和错选后果不同,规则得写在题头 */
.dq-rule {
  font-family: var(--font-sans);
  font-size: 13.5px;
  letter-spacing: 0;
  color: var(--ink-muted);

  &::before {
    content: "·";
    margin-right: 6px;
  }
}
.dq-mark {
  margin-left: auto;
  font-size: 13px;
  font-weight: 600;
  padding: 2px 9px;
  border-radius: var(--radius-sm);
  letter-spacing: 0;

  &.ok {
    background: color-mix(in srgb, var(--success) 14%, transparent);
    color: var(--success);
    border: 1px solid color-mix(in srgb, var(--success) 30%, transparent);
  }
  &.err {
    background: color-mix(in srgb, var(--danger) 12%, transparent);
    color: var(--danger);
    border: 1px solid color-mix(in srgb, var(--danger) 30%, transparent);
  }
  &.hold {
    background: color-mix(in srgb, var(--warning) 12%, transparent);
    color: var(--warning);
    border: 1px solid color-mix(in srgb, var(--warning) 28%, transparent);
  }
  &.ai {
    background: color-mix(in srgb, var(--brand-600) 12%, transparent);
    color: var(--brand-600);
    border: 1px solid color-mix(in srgb, var(--brand-600) 30%, transparent);
  }
  &.partial {
    background: color-mix(in srgb, var(--warning) 14%, transparent);
    color: var(--warning);
    border: 1px solid color-mix(in srgb, var(--warning) 30%, transparent);
  }
}

.dq-title {
  font-size: 14px;
  line-height: 1.65;
  color: var(--ink-strong);
  margin-bottom: 10px;
  white-space: pre-wrap;
}
.dq-img {
  display: block;
  max-width: 100%;
  margin: 8px 0;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
}

/* 选项 */
.dq-options {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
/* 三列恰好对应模板的三个子元素:键 / 文字 / 唯一徽标。徽标必须只有一个 ——
   多出来的第 4 个子元素会折行掉进 26px 的键列,把「正确答案」压成一列一字。 */
.dqo {
  display: grid;
  grid-template-columns: 26px 1fr auto;
  gap: 10px;
  align-items: center;
  padding: 8px 12px;
  border: 1px solid var(--line);
  border-radius: 10px;
  font-size: 13.5px;
  color: var(--ink-body);

  &.t-pick {
    background: color-mix(in srgb, var(--brand-600) 5%, transparent);
    border-color: color-mix(in srgb, var(--brand-600) 32%, transparent);
  }
  &.t-right {
    background: color-mix(in srgb, var(--success) 10%, transparent);
    border-color: color-mix(in srgb, var(--success) 32%, transparent);
  }
  &.t-miss {
    background: color-mix(in srgb, var(--warning) 12%, transparent);
    border-color: color-mix(in srgb, var(--warning) 36%, transparent);
  }
  &.t-wrong {
    background: color-mix(in srgb, var(--danger) 8%, transparent);
    border-color: color-mix(in srgb, var(--danger) 32%, transparent);
  }
}
.dqo-key {
  width: 24px;
  height: 22px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  font-size: 11px;
  font-weight: 600;
}
.dqo-text {
  line-height: 1.55;
}
/* 徽标文字自带语义(选对 / 漏选 / 错选),不靠色相区分,红绿色盲也读得出 */
.dqo-tag {
  font-family: var(--font-sans);
  font-size: 13px;
  padding: 2px 8px;
  border-radius: 6px;
  letter-spacing: 0;
  font-weight: 600;
  white-space: nowrap;

  &.t-pick {
    background: color-mix(in srgb, var(--brand-600) 14%, transparent);
    color: var(--brand-600);
  }
  &.t-right {
    background: color-mix(in srgb, var(--success) 16%, transparent);
    color: var(--success);
  }
  &.t-miss {
    background: color-mix(in srgb, var(--warning) 20%, transparent);
    color: var(--warning);
  }
  &.t-wrong {
    background: color-mix(in srgb, var(--danger) 14%, transparent);
    color: var(--danger);
  }
}

/* 主观题 */
.dq-subjective {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.ds-block-label {
  font-family: var(--font-sans);
  font-size: 13px;
  letter-spacing: 0;
  color: var(--ink-muted);
  font-weight: 600;
  margin-bottom: 4px;
}
.ds-pre {
  margin: 0;
  padding: 10px 12px;
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  font-family: inherit;
  font-size: 13.5px;
  line-height: 1.7;
  color: var(--ink-strong);
  white-space: pre-wrap;
  word-wrap: break-word;

  &.ref {
    background: color-mix(in srgb, var(--brand-600) 4%, transparent);
    border-color: color-mix(in srgb, var(--brand-600) 22%, transparent);
  }
}
.ds-ai {
  background: color-mix(in srgb, var(--brand-600) 5%, transparent);
  border: 1px solid color-mix(in srgb, var(--brand-600) 22%, transparent);
  border-radius: var(--radius-sm);
  padding: 12px 14px;

  &.pending {
    background: color-mix(in srgb, var(--warning) 5%, transparent);
    border-color: color-mix(in srgb, var(--warning) 22%, transparent);
  }
  &.failed {
    background: color-mix(in srgb, var(--danger) 5%, transparent);
    border-color: color-mix(in srgb, var(--danger) 22%, transparent);
  }
}
.ds-ai-eyebrow {
  font-family: var(--font-sans);
  font-size: 13px;
  letter-spacing: 0;
  color: var(--brand-600);
  font-weight: 600;
  margin-bottom: 4px;
}
.ds-ai.pending .ds-ai-eyebrow {
  color: var(--warning);
}
.ds-ai.failed .ds-ai-eyebrow {
  color: var(--danger);
}
.ds-ai-body {
  font-size: 13.5px;
  color: var(--ink-body);
  strong {
    color: var(--ink-strong);
    font-size: 15px;
  }
}
.ds-ai-feedback {
  margin: 6px 0 0;
  font-size: 13px;
  line-height: 1.6;
  color: var(--ink-muted);
  white-space: pre-wrap;
}
.ds-ai-items {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 14px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-base);
}
.ds-ai-items-label {
  color: var(--ink-strong);
  font-size: 14px;
  font-weight: 600;
}
.ds-ai-item {
  padding-top: 8px;
  border-top: 1px solid var(--line);
}
.ds-ai-item-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  color: var(--ink-body);
  font-size: 14px;
  line-height: 1.5;
  overflow-wrap: anywhere;

  .mono {
    color: var(--ink-strong);
    white-space: nowrap;
  }
}
.ds-ai-item-reason {
  margin: 4px 0 0;
  color: var(--ink-muted);
  font-size: 14px;
  line-height: 1.6;
  white-space: pre-wrap;
}

.ds-events {
  margin-top: 20px;

  .dq-eyebrow {
    font-size: 14px;
  }
}
.ds-event-list {
  display: flex;
  flex-direction: column;
  gap: 0;
  margin: 10px 0 0;
  padding: 0;
  list-style: none;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-panel);
}
.ds-event-item {
  padding: 12px 14px;
  border-top: 1px solid var(--line);

  &:first-child {
    border-top: 0;
  }
}
.ds-event-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 12px;
  color: var(--ink-body);
  font-size: 14px;
  line-height: 1.5;
}
.ds-event-source {
  color: var(--ink-muted);
  font-weight: 600;

  &.ai {
    color: var(--brand-600);
  }
  &.manual {
    color: var(--warning);
  }
}
.ds-event-time {
  color: var(--ink-muted);
}
.ds-event-meta {
  margin-top: 4px;
  color: var(--ink-muted);
  font-size: 14px;
  line-height: 1.5;
}
.ds-event-comment {
  margin: 6px 0 0;
  color: var(--ink-body);
  font-size: 14px;
  line-height: 1.6;
  white-space: pre-wrap;
}

.ds-grading {
  background: color-mix(in srgb, var(--warning) 5%, transparent);
  border: 1px solid color-mix(in srgb, var(--warning) 22%, transparent);
  border-radius: var(--radius-sm);
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-top: 4px;
}
.ds-grading-eyebrow {
  font-family: var(--font-sans);
  font-size: 13px;
  letter-spacing: 0;
  color: var(--warning);
  font-weight: 600;
  margin-bottom: 4px;
}
.dsg-row {
  display: grid;
  grid-template-columns: 80px 1fr;
  gap: 10px;
  align-items: start;

  label {
    font-family: var(--font-sans);
    font-size: 13px;
    letter-spacing: 0;
    color: var(--ink-muted);
    font-weight: 600;
    padding-top: 7px;
  }
}

.dr-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding: 0 24px 4px;
}

/* ---------- 移动端 ---------- */
@media (max-width: 720px) {
  .ea-page {
    padding: 0 16px 48px;
  }

  .ea-hero {
    grid-template-columns: repeat(2, 1fr);
  }
  .eh-block {
    padding: 12px 14px;
  }
  .eh-block .eh-num {
    font-size: 22px;
  }

  .quick-tools {
    padding: 10px 12px;
    gap: 8px;
  }
  .qt-search {
    width: 100%;
    min-width: 0;
  }
  .qt-paper-select {
    width: 100%;
  }
  .qt-daterange {
    width: 100% !important;
  }

  .ea-tabs {
    gap: 8px;
  }
  .tab {
    padding: 10px 12px;
    font-size: 13.5px;
  }
  .cheat-toggle {
    padding: 6px 10px;
    font-size: 13px;
  }

  .dr-body {
    padding: 0 16px;
  }
  .ds-row {
    grid-template-columns: 64px 1fr;
  }
}
</style>
