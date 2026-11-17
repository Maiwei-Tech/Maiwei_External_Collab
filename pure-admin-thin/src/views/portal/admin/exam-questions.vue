<script setup lang="ts">
import { ref, computed, onMounted, nextTick } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { http } from "@/utils/http";
import {
  adminSectionsApi,
  type ExamRubricItem,
  type ExamSection,
  type ExamSectionMergeResult,
  papersApi,
  type ExamPaper,
  type PaperAudience,
  type PaperScoreRule,
  type PaperAntiCheatLevel
} from "@/api/exam";
import { useClipboard } from "@/composables/useClipboard";
import BulkImportButton from "@/components/BulkImportButton.vue";
import { apiErrorInfo } from "./examAdminErrors";
import { createQuestionRemovalRunner } from "./examQuestionRemoval";
import { refreshAfterSectionMerge } from "./examSectionMerge";
import ExamSectionMergeDialog from "./ExamSectionMergeDialog.vue";

defineOptions({ name: "PortalAdminExamQuestions" });

interface Question {
  id: number;
  section: string;
  section_no: number;
  type: string;
  title: string;
  options: { key: string; text: string }[] | null;
  correct_key: string | null;
  correct_keys: string[] | null;
  blanks: string[] | null;
  reference_answer: string | null;
  rubric_items: ExamRubricItem[] | null;
  title_image_url: string | null;
  option_images: any;
  score: number;
  active: boolean;
}

type QuestionType =
  | "single_choice"
  | "multi_choice"
  | "fill_blank"
  | "subjective";

interface DrawRule {
  section: string;
  type: QuestionType;
  score: number;
  count: number;
  miss_score?: number; // 多选漏选得分(0<值<score);留空 = 不启用(全对才给分)
}

interface ExamConfig {
  duration_minutes: number;
  per_section_count: Record<string, number>;
  total_score: number;
  total_questions: number;
  score_per_question: number;
  pool_by_section: Record<string, number>;
  draw_rules: DrawRule[];
}

const QUESTION_TYPE_OPTIONS: { value: QuestionType; label: string }[] = [
  { value: "single_choice", label: "单选" },
  { value: "multi_choice", label: "多选" },
  { value: "fill_blank", label: "填空" },
  { value: "subjective", label: "主观" }
];

// 题库分组从 server 拉(取代 hardcode 的 SECTION_LABELS / SECTION_KEYS)
// — admin 可在「管理分组」抽屉里增删改名 + 拖拽排序
const sections = ref<ExamSection[]>([]);
const sectionsLoading = ref(false);
// active=true 的分组 — 作为题目 tab + 配置面板「每组随机抽题数」的迭代源
const activeSections = computed(() => sections.value.filter(s => s.active));
function sectionLabelOf(key: string): string {
  return sections.value.find(s => s.key === key)?.label || key;
}

// 试卷(Paper)容器 — 题库现在按卷隔离(server /questions、/config 都要求 paper_id)
const papers = ref<ExamPaper[]>([]);
const papersLoading = ref(false);
const currentPaperId = ref<number | null>(null);
const currentPaper = computed(
  () => papers.value.find(paper => paper.id === currentPaperId.value) ?? null
);

async function loadPapers() {
  papersLoading.value = true;
  try {
    const res: any = await papersApi.list();
    papers.value = (res.data ?? res) as ExamPaper[];
    if (!papers.value.some(p => p.id === currentPaperId.value)) {
      currentPaperId.value =
        papers.value.find(p => p.is_default)?.id ?? papers.value[0]?.id ?? null;
    }
  } finally {
    papersLoading.value = false;
  }
}

const list = ref<Question[]>([]);
const loading = ref(false);
const deletingQuestionId = ref<number | null>(null);
const filterMissing = ref<"all" | "yes" | "no">("all");
const activeSection = ref<string>(""); // 由 loadSections 初始化为第一个 active 分组

// 考试配置(v3: 合并进 sidebar footer, 不再需要 cfgExpanded)
const cfg = ref<ExamConfig | null>(null);
const cfgDraft = ref<ExamConfig | null>(null);
const cfgSaving = ref(false);
const cfgDirty = computed(() => {
  if (!cfg.value || !cfgDraft.value) return false;
  return JSON.stringify(cfg.value) !== JSON.stringify(cfgDraft.value);
});

// v3 新加: 当前 active section 的元数据(用于右栏 inspector 头 + mini Hero 状态)
const currentSectionMeta = computed(() =>
  sections.value.find(s => s.key === activeSection.value)
);

// drawer 顶部 stats — 跨所有分组的汇总
const totalQuestionsAcrossSections = computed(() =>
  sections.value.reduce((sum, s) => sum + (s.question_count || 0), 0)
);
const activeSectionsCount = computed(
  () => sections.value.filter(s => s.active).length
);

async function loadConfig(throwOnError = false) {
  if (currentPaperId.value == null) return;
  try {
    const res: any = await http.get<any, any>("/api/exam-admin/config", {
      params: { paper_id: currentPaperId.value }
    });
    cfg.value = (res.data ?? res) as ExamConfig;
    cfg.value.draw_rules ??= [];
    cfgDraft.value = JSON.parse(JSON.stringify(cfg.value));
  } catch (e: any) {
    console.warn("[exam-config] load failed", e);
    if (throwOnError) throw e;
  }
}
async function saveConfig() {
  if (!cfgDraft.value || currentPaperId.value == null) return;
  cfgSaving.value = true;
  try {
    const body = {
      duration_minutes: cfgDraft.value.duration_minutes,
      draw_rules: cfgDraft.value.draw_rules
    };
    const res: any = await http.put("/api/exam-admin/config", {
      params: { paper_id: currentPaperId.value },
      data: body
    });
    cfg.value = (res.data ?? res) as ExamConfig;
    cfg.value.draw_rules ??= [];
    cfgDraft.value = JSON.parse(JSON.stringify(cfg.value));
    ElMessage.success("已保存");
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "保存失败");
  } finally {
    cfgSaving.value = false;
  }
}
function resetConfig() {
  if (cfg.value) cfgDraft.value = JSON.parse(JSON.stringify(cfg.value));
}

const usesWeightedRules = computed(
  () => (cfgDraft.value?.draw_rules ?? []).length > 0
);

const draftTotalQuestions = computed(() => {
  if (!cfgDraft.value) return 0;
  if (!usesWeightedRules.value) {
    return Object.values(cfgDraft.value.per_section_count).reduce(
      (total, count) => total + (Number(count) || 0),
      0
    );
  }
  return cfgDraft.value.draw_rules.reduce(
    (total, rule) => total + (Number(rule.count) || 0),
    0
  );
});
const draftTotalScore = computed(() => {
  if (!cfgDraft.value) return 0;
  if (!usesWeightedRules.value) return cfgDraft.value.total_score;
  return cfgDraft.value.draw_rules.reduce(
    (total, rule) =>
      total + (Number(rule.score) || 0) * (Number(rule.count) || 0),
    0
  );
});

// 数字字段步进
function bump(field: "duration_minutes", delta: number) {
  if (!cfgDraft.value) return;
  const min = 1;
  const max = 300;
  cfgDraft.value[field] = Math.max(
    min,
    Math.min(max, (cfgDraft.value[field] || 0) + delta)
  );
}

const activeDrawRules = computed(() =>
  (cfgDraft.value?.draw_rules ?? [])
    .map((rule, index) => ({ rule, index }))
    .filter(({ rule }) => rule.section === activeSection.value)
);

function rulePoolCount(rule: DrawRule): number {
  return list.value.filter(
    question =>
      question.active &&
      question.section === rule.section &&
      question.type === rule.type &&
      question.score === Number(rule.score)
  ).length;
}

function normalizeDrawRule(rule: DrawRule) {
  rule.score = Math.max(1, Math.min(1000, Math.round(Number(rule.score) || 1)));
  const pool = rulePoolCount(rule);
  rule.count = Math.max(
    1,
    Math.min(Math.max(1, pool), Math.round(Number(rule.count) || 1))
  );
  // 漏选得分:仅多选,约束 0 < miss_score < score;留空则不启用(漏选按 0)
  if (rule.type !== "multi_choice") {
    rule.miss_score = undefined;
  } else if (
    rule.miss_score == null ||
    (rule.miss_score as unknown as string) === "" ||
    rule.score <= 1
  ) {
    rule.miss_score = undefined;
  } else {
    rule.miss_score = Math.max(
      1,
      Math.min(rule.score - 1, Math.round(Number(rule.miss_score) || 1))
    );
  }
}

function addDrawRule() {
  if (!cfgDraft.value || !activeSection.value) return;
  const example = list.value.find(
    question =>
      question.active &&
      question.section === activeSection.value &&
      !cfgDraft.value?.draw_rules.some(
        rule =>
          rule.section === question.section &&
          rule.type === question.type &&
          rule.score === question.score
      )
  );
  if (!example) {
    ElMessage.warning("请先创建未配置的题型和分值组合");
    return;
  }
  cfgDraft.value.draw_rules.push({
    section: activeSection.value,
    type: example.type as QuestionType,
    score: example.score,
    count: 1
  });
}

function removeDrawRule(index: number) {
  cfgDraft.value?.draw_rules.splice(index, 1);
}

const drawerVisible = ref(false);
const editingId = ref<number | null>(null);
const submitLoading = ref(false);
const drawerTab = ref<"basic" | "options" | "image">("basic");

const form = ref<Question>({
  // section 在 openCreate/openEdit 时再填,初始空串避免拿不存在的 hardcode key
  id: 0,
  section: "",
  section_no: 1,
  type: "single_choice",
  title: "",
  options: [
    { key: "A", text: "" },
    { key: "B", text: "" },
    { key: "C", text: "" },
    { key: "D", text: "" }
  ],
  correct_key: null,
  correct_keys: null,
  blanks: null,
  reference_answer: null,
  rubric_items: null,
  title_image_url: null,
  option_images: null,
  score: 4,
  active: true
});

async function loadList() {
  if (currentPaperId.value == null) {
    list.value = [];
    return;
  }
  loading.value = true;
  try {
    const res: any = await http.get<any, any>("/api/exam-admin/questions", {
      params: { paper_id: currentPaperId.value }
    });
    list.value = (res.data ?? res) as Question[];
  } finally {
    loading.value = false;
  }
}

async function loadSections(throwOnError = false) {
  if (currentPaperId.value == null) {
    sections.value = [];
    activeSection.value = "";
    return;
  }
  sectionsLoading.value = true;
  try {
    const res: any = await adminSectionsApi.list(currentPaperId.value);
    sections.value = (res.data ?? res) as ExamSection[];
    // 兜底:activeSection 不在新列表里(分组被删/停用)→ 切到第一个 active
    if (!sections.value.some(s => s.key === activeSection.value && s.active)) {
      activeSection.value = activeSections.value[0]?.key || "";
    }
  } catch (e: any) {
    if (import.meta.env.DEV)
      console.error("[exam-questions] loadSections failed", e);
    if (throwOnError) throw e;
  } finally {
    sectionsLoading.value = false;
  }
}

onMounted(async () => {
  await loadPapers();
  await loadSections();
  await Promise.all([loadList(), loadConfig()]);
});

// 切卷:重新拉当前卷的分组、题目列表和配置
async function switchPaper(pid: number) {
  currentPaperId.value = pid;
  await Promise.all([loadSections(), loadList(), loadConfig()]);
}

// 批量导入成功后刷新:分组可能被自动新建, 题量变化会影响试卷统计 → 四件都刷
async function onBulkImported() {
  await loadPapers();
  await loadSections();
  await Promise.all([loadList(), loadConfig()]);
}

async function onSectionsMerged(result: ExamSectionMergeResult) {
  await refreshAfterSectionMerge(result, {
    loadPapers,
    loadSections: () => loadSections(true),
    selectSection: key => {
      if (!sections.value.some(section => section.key === key)) {
        throw new Error("刷新后未找到合并题组");
      }
      activeSection.value = key;
    },
    loadQuestions: loadList,
    loadConfig: () => loadConfig(true)
  });
  ElMessage.success(`已合并 ${result.moved_question_count} 道题`);
}

// 是否已设「答案key」— 按题型区分:单选看 correct_key,多选看 correct_keys 非空,
// 填空看 blanks 里至少一空非空白(它是 AI 判分的对照依据);主观题没有固定答案概念,恒不算缺答案
function hasAnswerKey(q: Question): boolean {
  if (q.type === "multi_choice")
    return !!(q.correct_keys && q.correct_keys.length);
  if (q.type === "fill_blank")
    return !!(q.blanks && q.blanks.some(b => (b || "").trim()));
  if (q.type === "subjective") return true;
  return !!q.correct_key;
}

const stats = computed(() => {
  const total = list.value.length;
  const subj = list.value.filter(q => q.type === "subjective").length;
  const obj = total - subj;
  const missing = list.value.filter(q => !hasAnswerKey(q)).length;
  return { total, obj, subj, missing };
});

// 当前 tab 的题目 — 按 sections.value 动态算(同 key 也支持已 inactive 的历史分组)
const sectionStats = computed(() => {
  const out: Record<
    string,
    { count: number; missing: number; pool: number; pick: number }
  > = {};
  for (const s of sections.value) {
    const items = list.value.filter(q => q.section === s.key);
    out[s.key] = {
      count: items.length,
      missing: items.filter(q => !hasAnswerKey(q)).length,
      pool: cfg.value?.pool_by_section?.[s.key] || 0,
      pick: usesWeightedRules.value
        ? (cfgDraft.value?.draw_rules ?? [])
            .filter(rule => rule.section === s.key)
            .reduce((total, rule) => total + (Number(rule.count) || 0), 0)
        : (cfgDraft.value?.per_section_count?.[s.key] ?? 0)
    };
  }
  return out;
});

const currentItems = computed(() => {
  return list.value
    .filter(q => q.section === activeSection.value)
    .filter(q => {
      if (filterMissing.value === "yes" && hasAnswerKey(q)) return false;
      if (filterMissing.value === "no" && !hasAnswerKey(q)) return false;
      return true;
    })
    .sort((a, b) => a.section_no - b.section_no);
});

function openCreate() {
  editingId.value = null;
  drawerTab.value = "basic";
  const exists = list.value.filter(q => q.section === activeSection.value);
  // 用 max(section_no) + 1 而不是 length + 1 — 删过题后号会有空挡,
  // 算 length 会撞上仍存在的尾号 → 后端唯一性校验报「该 section + section_no 已存在」400
  const nextNo = exists.length
    ? Math.max(...exists.map(e => e.section_no)) + 1
    : 1;
  form.value = {
    id: 0,
    section: activeSection.value,
    section_no: nextNo,
    type: "single_choice",
    title: "",
    options: [
      { key: "A", text: "" },
      { key: "B", text: "" },
      { key: "C", text: "" },
      { key: "D", text: "" }
    ],
    correct_key: null,
    correct_keys: null,
    blanks: null,
    reference_answer: null,
    rubric_items: null,
    title_image_url: null,
    option_images: null,
    score: 4,
    active: true
  };
  drawerVisible.value = true;
}

function openEdit(row: Question) {
  editingId.value = row.id;
  drawerTab.value = "basic";
  form.value = JSON.parse(JSON.stringify(row));
  if (!form.value.options || form.value.options.length === 0) {
    form.value.options = [
      { key: "A", text: "" },
      { key: "B", text: "" },
      { key: "C", text: "" },
      { key: "D", text: "" }
    ];
  }
  if (form.value.type === "multi_choice" && !form.value.correct_keys) {
    form.value.correct_keys = [];
  }
  if (
    form.value.type === "fill_blank" &&
    (!form.value.blanks || form.value.blanks.length === 0)
  ) {
    form.value.blanks = [""];
  }
  ensureSubjectiveRubric();
  drawerVisible.value = true;
}

// 题型 radio 切换:多选/填空首次切入时兜底初始化对应字段(不清空已有数据,只补空)
function onTypeChange() {
  if (form.value.type === "multi_choice" && !form.value.correct_keys) {
    form.value.correct_keys = [];
  }
  if (
    form.value.type === "fill_blank" &&
    (!form.value.blanks || form.value.blanks.length === 0)
  ) {
    form.value.blanks = [""];
  }
  ensureSubjectiveRubric();
}

const rubricAllocatedPoints = computed(() =>
  (form.value.rubric_items || []).reduce(
    (total, item) => total + (Number(item.points) || 0),
    0
  )
);
const rubricMatchesQuestionScore = computed(
  () => rubricAllocatedPoints.value === Number(form.value.score || 0)
);

function ensureSubjectiveRubric() {
  if (form.value.type !== "subjective" || form.value.rubric_items?.length)
    return;
  form.value.rubric_items = [
    {
      criterion: form.value.reference_answer?.trim() || "",
      points: Math.max(1, Number(form.value.score) || 1)
    }
  ];
}

function addRubricItem() {
  if (!form.value.rubric_items) form.value.rubric_items = [];
  form.value.rubric_items.push({ criterion: "", points: 1 });
}

function removeRubricItem(index: number) {
  if (!form.value.rubric_items || form.value.rubric_items.length <= 1) return;
  form.value.rubric_items.splice(index, 1);
}

function validateSubjectiveRubric(): boolean {
  if (form.value.type !== "subjective") return true;
  const items = form.value.rubric_items || [];
  if (!items.length) {
    ElMessage.warning("主观题至少需要一个评分点");
    return false;
  }
  if (
    items.some(
      item =>
        !item.criterion.trim() ||
        !Number.isInteger(Number(item.points)) ||
        Number(item.points) <= 0
    )
  ) {
    ElMessage.warning("每个评分点都要填写内容和正整数分值");
    return false;
  }
  if (!rubricMatchesQuestionScore.value) {
    ElMessage.warning(
      `评分点合计 ${rubricAllocatedPoints.value} 分，必须等于题目分值 ${form.value.score} 分`
    );
    return false;
  }
  return true;
}

// 多选:标记/取消标记某选项为正确答案(维护 form.correct_keys 数组)
function toggleCorrectKey(key: string) {
  const keys = form.value.correct_keys ? [...form.value.correct_keys] : [];
  const idx = keys.indexOf(key);
  if (idx >= 0) keys.splice(idx, 1);
  else keys.push(key);
  form.value.correct_keys = keys;
}

// 填空:增删「空 N 参考答案」
function addBlank() {
  if (!form.value.blanks) form.value.blanks = [];
  form.value.blanks.push("");
}
function removeBlank(idx: number) {
  if (!form.value.blanks || form.value.blanks.length <= 1) return;
  form.value.blanks.splice(idx, 1);
}

async function submit() {
  if (!form.value.title.trim()) {
    ElMessage.warning("题干必填");
    drawerTab.value = "basic";
    return;
  }
  if (!validateSubjectiveRubric()) {
    drawerTab.value = "basic";
    return;
  }
  submitLoading.value = true;
  try {
    // 注意:不传 section_no — server 会自动赋最小可用号(填洞), client 不参与
    // paper_id 仅新建时后端必须校验, 编辑已有题目时后端按题目自身 paper_id 处理, 传了也无害
    // 每种题型只传自己相关的答案字段,其余置 null(避免切换题型后残留旧字段污染)
    const body: any = {
      paper_id: currentPaperId.value,
      section: form.value.section,
      type: form.value.type,
      title: form.value.title,
      options:
        form.value.type === "single_choice" ||
        form.value.type === "multi_choice"
          ? form.value.options
          : null,
      correct_key:
        form.value.type === "single_choice" ? form.value.correct_key : null,
      correct_keys:
        form.value.type === "multi_choice" ? form.value.correct_keys : null,
      blanks: form.value.type === "fill_blank" ? form.value.blanks : null,
      reference_answer:
        form.value.type === "subjective" || form.value.type === "fill_blank"
          ? form.value.reference_answer
          : null,
      title_image_url: form.value.title_image_url,
      score: form.value.score,
      active: form.value.active
    };
    if (form.value.type === "subjective")
      body.rubric_items = form.value.rubric_items;
    if (editingId.value == null) {
      await http.post("/api/exam-admin/questions", { data: body });
      ElMessage.success("已创建");
    } else {
      await http.put(`/api/exam-admin/questions/${editingId.value}`, {
        data: body
      });
      ElMessage.success("已更新");
    }
    drawerVisible.value = false;
    loadList();
  } catch (e: any) {
    // server 自动赋值 section_no 后, 不再需要 client 重试唯一性冲突
    ElMessage.error(apiErrorInfo(e, "保存失败").message);
  } finally {
    submitLoading.value = false;
  }
}

const runQuestionRemoval = createQuestionRemovalRunner({
  confirmDelete: async prompt => {
    await ElMessageBox.confirm(prompt, "提示", { type: "warning" });
  },
  deleteQuestion: async id => {
    await http.delete(`/api/exam-admin/questions/${id}`);
  },
  confirmDisable: async prompt => {
    await ElMessageBox.confirm(prompt, "题目已有答题记录", {
      type: "warning",
      confirmButtonText: "停用题目",
      cancelButtonText: "取消"
    });
  },
  disableQuestion: async id => {
    await http.put(`/api/exam-admin/questions/${id}`, {
      data: { active: false }
    });
  },
  refreshAfterDelete: loadList,
  refreshAfterDisable: async () => {
    await Promise.all([loadList(), loadConfig()]);
  },
  errorInfo: apiErrorInfo
});

async function remove(row: Question, displayNo: number) {
  if (deletingQuestionId.value !== null) return;
  deletingQuestionId.value = row.id;
  try {
    // displayNo 是列表行的 view-side index+1, 不是 DB 的 section_no
    const noStr = String(displayNo).padStart(3, "0");
    const result = await runQuestionRemoval({
      id: row.id,
      deletePrompt: `删除题目 ${sectionLabelOf(row.section)} #${noStr}?`
    });
    if (result.kind === "success") {
      ElMessage.success(
        result.action === "deleted" ? "已删除" : "题目已停用，历史答卷不受影响"
      );
    } else if (result.kind === "refresh_failed") {
      ElMessage.warning("操作已成功，但页面刷新失败，请手动刷新");
    } else if (result.kind === "mutation_failed") {
      ElMessage.error(result.message);
    }
  } finally {
    deletingQuestionId.value = null;
  }
}

const uploading = ref(false);
async function onUploadImage(e: Event) {
  const input = e.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file || !editingId.value) return;
  uploading.value = true;
  try {
    const fd = new FormData();
    fd.append("file", file);
    const res: any = await http.request(
      "post",
      `/api/exam-admin/questions/${editingId.value}/upload-image`,
      { data: fd, headers: { "Content-Type": "multipart/form-data" } }
    );
    form.value.title_image_url = (res.data ?? res).url;
    ElMessage.success("图片已上传");
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "上传失败");
  } finally {
    uploading.value = false;
    input.value = "";
  }
}

async function deleteImage() {
  if (!editingId.value) return;
  try {
    await http.delete(`/api/exam-admin/questions/${editingId.value}/image`);
    form.value.title_image_url = null;
    ElMessage.success("已删除图片");
  } catch (e: any) {
    ElMessage.error(e?.message || "删除失败");
  }
}

// ============ 分组管理 ============
const sectionsDrawerVisible = ref(false);
const mergeDialogVisible = ref(false);
const newSectionLabel = ref("");
const newSectionLoading = ref(false);
// 行内编辑 label: 记录正在编辑的 id 和 draft 值
const editingSectionId = ref<number | null>(null);
const editingSectionLabel = ref("");

function openSectionsDrawer() {
  sectionsDrawerVisible.value = true;
  newSectionLabel.value = "";
  editingSectionId.value = null;
}

async function addSection() {
  const label = newSectionLabel.value.trim();
  if (!label) {
    ElMessage.warning("请输入分组名");
    return;
  }
  newSectionLoading.value = true;
  try {
    if (currentPaperId.value == null) return;
    await adminSectionsApi.create(currentPaperId.value, label);
    ElMessage.success(`已新增分组「${label}」`);
    newSectionLabel.value = "";
    await loadSections();
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "新增失败");
  } finally {
    newSectionLoading.value = false;
  }
}

function startEditSection(s: ExamSection) {
  editingSectionId.value = s.id;
  editingSectionLabel.value = s.label;
  nextTick(() => {
    const el = document.querySelector<HTMLInputElement>(
      `[data-edit-section="${s.id}"]`
    );
    el?.focus();
    el?.select();
  });
}

function cancelEditSection() {
  editingSectionId.value = null;
  editingSectionLabel.value = "";
}

async function saveEditSection(s: ExamSection) {
  const label = editingSectionLabel.value.trim();
  if (!label) {
    ElMessage.warning("分组名不能为空");
    return;
  }
  if (label === s.label) {
    cancelEditSection();
    return;
  }
  try {
    if (currentPaperId.value == null) return;
    await adminSectionsApi.update(currentPaperId.value, s.id, { label });
    ElMessage.success("已保存");
    cancelEditSection();
    await loadSections();
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "保存失败");
  }
}

async function toggleSectionActive(s: ExamSection) {
  try {
    if (currentPaperId.value == null) return;
    await adminSectionsApi.update(currentPaperId.value, s.id, {
      active: !s.active
    });
    await loadSections();
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "操作失败");
  }
}

async function removeSection(s: ExamSection) {
  if (s.question_count > 0) {
    ElMessage.warning(
      `「${s.label}」下还有 ${s.question_count} 道题, 请先删除或迁移题目`
    );
    return;
  }
  try {
    await ElMessageBox.confirm(
      `确定删除分组「${s.label}」? 此操作不可恢复.`,
      "删除分组",
      { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" }
    );
    if (currentPaperId.value == null) return;
    await adminSectionsApi.remove(currentPaperId.value, s.id);
    ElMessage.success("已删除");
    await loadSections();
    // 配置面板的 cfg 也要刷新(后端会清掉残留 key, 这里反映出来)
    await loadConfig();
  } catch (e: any) {
    if (e === "cancel") return;
    ElMessage.error(e?.response?.data?.detail || e?.message || "删除失败");
  }
}

async function moveSection(idx: number, delta: number) {
  const arr = [...sections.value];
  const target = idx + delta;
  if (target < 0 || target >= arr.length) return;
  [arr[idx], arr[target]] = [arr[target], arr[idx]];
  try {
    if (currentPaperId.value == null) return;
    await adminSectionsApi.reorder(
      currentPaperId.value,
      arr.map(s => s.id)
    );
    await loadSections();
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "排序失败");
  }
}

// ============ 试卷管理 ============
const { copy } = useClipboard();
const papersDrawerVisible = ref(false);
const newPaperName = ref("");
const newPaperLoading = ref(false);
// 行内编辑卷名: 记录正在编辑的 id 和 draft 值(同分组管理的编辑模式)
const editingPaperId = ref<number | null>(null);
const editingPaperName = ref("");

function openPapersDrawer() {
  papersDrawerVisible.value = true;
  newPaperName.value = "";
  editingPaperId.value = null;
}

async function addPaper() {
  const name = newPaperName.value.trim();
  if (!name) {
    ElMessage.warning("请输入卷名");
    return;
  }
  newPaperLoading.value = true;
  try {
    await papersApi.create(name);
    ElMessage.success(`已新建试卷「${name}」`);
    newPaperName.value = "";
    await loadPapers();
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "新建失败");
  } finally {
    newPaperLoading.value = false;
  }
}

async function renamePaper(p: ExamPaper, name: string) {
  await papersApi.update(p.id, { name });
  await loadPapers();
}

function startEditPaper(p: ExamPaper) {
  editingPaperId.value = p.id;
  editingPaperName.value = p.name;
  nextTick(() => {
    const el = document.querySelector<HTMLInputElement>(
      `[data-edit-paper="${p.id}"]`
    );
    el?.focus();
    el?.select();
  });
}

function cancelEditPaper() {
  editingPaperId.value = null;
  editingPaperName.value = "";
}

async function saveEditPaper(p: ExamPaper) {
  const name = editingPaperName.value.trim();
  if (!name) {
    ElMessage.warning("卷名不能为空");
    return;
  }
  if (name === p.name) {
    cancelEditPaper();
    return;
  }
  try {
    await renamePaper(p, name);
    ElMessage.success("已保存");
    cancelEditPaper();
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "保存失败");
  }
}

async function togglePaperActive(p: ExamPaper) {
  try {
    await papersApi.update(p.id, { active: !p.active });
    await loadPapers();
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "操作失败");
  }
}

async function makeDefaultPaper(p: ExamPaper) {
  try {
    await papersApi.update(p.id, { is_default: true });
    ElMessage.success(`「${p.name}」已设为默认试卷`);
    await loadPapers();
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "操作失败");
  }
}

async function duplicatePaper(p: ExamPaper) {
  try {
    const res: any = await papersApi.duplicate(p.id);
    ElMessage.success("已复制整卷");
    await loadPapers();
    const created = (res.data ?? res) as ExamPaper;
    await switchPaper(created.id);
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "复制失败");
  }
}

async function removePaper(p: ExamPaper) {
  try {
    await ElMessageBox.confirm(
      `确定删除试卷「${p.name}」? 此操作不可恢复.`,
      "删除试卷",
      { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" }
    );
    await papersApi.remove(p.id);
    ElMessage.success("已删除");
    await loadPapers();
    await Promise.all([loadSections(), loadList(), loadConfig()]);
  } catch (e: any) {
    if (e === "cancel") return;
    ElMessage.error(e?.response?.data?.detail || e?.message || "删除失败");
  }
}

// ============ 员工考试策略(设计 §5.1)============
// 6 个字段全部走 PUT /papers/{id}(schemas.PaperUpdate)。audience 是总闸:
// 面试卷(interview)不用其余 5 项,只有 employee/both 才展开。
const POLICY_AUDIENCE_OPTIONS: { value: PaperAudience; label: string }[] = [
  { value: "interview", label: "面试(外部候选人)" },
  { value: "employee", label: "员工(在职指派)" },
  { value: "both", label: "通用(面试 + 员工)" }
];
const POLICY_SCORE_RULE_OPTIONS: { value: PaperScoreRule; label: string }[] = [
  { value: "highest", label: "取最高分" },
  { value: "latest", label: "取最新一次" }
];
const POLICY_ANTI_CHEAT_OPTIONS: {
  value: PaperAntiCheatLevel;
  label: string;
}[] = [
  { value: "strict", label: "严格(累计 3 次离页判作弊并强制交卷)" },
  { value: "lenient", label: "宽松(只记录离页次数供参考)" },
  { value: "off", label: "关闭(不监听离页)" }
];

// 展开策略面板的试卷 id(每次只展开一张卷)
const policyPaperId = ref<number | null>(null);
const policyDraft = ref<{
  audience: PaperAudience;
  pass_score: number | null;
  max_attempts: number;
  retake_interval_days: number;
  score_rule: PaperScoreRule;
  anti_cheat_level: PaperAntiCheatLevel;
} | null>(null);
const policySaving = ref(false);
// 及格线是「有 / 无」两态(null = 只记分不判通过),用显式开关表达,
// 不依赖 el-input-number 清空时是否吐 null —— 这个区别是批次看板通过率口径的根。
const policyHasPassScore = ref(false);

function togglePolicy(p: ExamPaper) {
  if (policyPaperId.value === p.id) {
    policyPaperId.value = null;
    policyDraft.value = null;
    return;
  }
  policyPaperId.value = p.id;
  policyHasPassScore.value = p.pass_score !== null;
  policyDraft.value = {
    audience: p.audience,
    pass_score: p.pass_score,
    max_attempts: p.max_attempts,
    retake_interval_days: p.retake_interval_days,
    score_rule: p.score_rule,
    anti_cheat_level: p.anti_cheat_level
  };
}

// 开关关 → 清成 null;开关开且原本为 null → 给个 60% 的起始值,避免留 null 混淆
function onPassScoreToggle(total: number) {
  if (!policyDraft.value) return;
  policyDraft.value.pass_score = policyHasPassScore.value
    ? (policyDraft.value.pass_score ?? Math.round(total * 0.6))
    : null;
}

// audience 是总闸 — 面试卷只提交 audience,不写其余 5 项
const policyNeedsEmployeeFields = computed(
  () =>
    policyDraft.value?.audience === "employee" ||
    policyDraft.value?.audience === "both"
);

async function savePolicy(p: ExamPaper) {
  const draft = policyDraft.value;
  if (!draft) return;
  // pass_score 允许显式 null(只记分不判通过);有值时后端按试卷总分校验上限
  if (
    policyNeedsEmployeeFields.value &&
    draft.pass_score !== null &&
    (draft.pass_score < 0 || draft.pass_score > p.total_score)
  ) {
    ElMessage.warning(`及格分需在 0 到试卷总分 ${p.total_score} 之间`);
    return;
  }
  policySaving.value = true;
  try {
    await papersApi.update(
      p.id,
      policyNeedsEmployeeFields.value
        ? { ...draft }
        : { audience: draft.audience }
    );
    ElMessage.success("已保存员工考试策略");
    await loadPapers();
    policyPaperId.value = null;
    policyDraft.value = null;
  } catch (e) {
    ElMessage.error(apiErrorInfo(e, "保存失败").message);
  } finally {
    policySaving.value = false;
  }
}

function audienceLabel(a: PaperAudience): string {
  return POLICY_AUDIENCE_OPTIONS.find(o => o.value === a)?.label ?? a;
}

// 复制候选人链接 — 用 useClipboard(内网 HTTP 部署下 navigator.clipboard.writeText 会被浏览器静默拒绝,
// 见 src/composables/useClipboard.ts 顶部注释), 不要改回裸 navigator.clipboard 调用
function copyPaperLink(p: ExamPaper) {
  const url = `${location.origin}${location.pathname}#/exam/start/${p.code}`;
  copy(url, "候选人链接已复制");
}
</script>

<template>
  <div v-loading="loading" class="eq-page">
    <!-- ============== Sticky page head ============== -->
    <div class="page-head">
      <h2>考试题库</h2>
    </div>

    <!-- ============== 试卷切换器 ============== -->
    <div class="paper-switch">
      <button
        v-for="p in papers"
        :key="p.id"
        class="ps-tab"
        :class="{ active: p.id === currentPaperId, off: !p.active }"
        type="button"
        @click="switchPaper(p.id)"
      >
        <span class="ps-name">{{ p.name }}</span>
        <span v-if="p.is_default" class="ps-badge mono">默认</span>
      </button>
      <button class="ps-mgr" type="button" @click="openPapersDrawer">
        <span class="mono mr-1">⚙</span> 管理试卷
      </button>
      <BulkImportButton
        v-if="currentPaperId != null"
        label="批量导入"
        variant="ghost"
        :template-url="`/api/exam-admin/questions/import-template?paper_id=${currentPaperId}`"
        :import-url="`/api/exam-admin/questions/bulk-import?paper_id=${currentPaperId}`"
        template-filename="题库导入模板.xlsx"
        @success="onBulkImported"
      />
    </div>

    <!-- ============== 双栏 console ============== -->
    <div class="eq-console">
      <!-- 左栏 sidebar: 分组导航 + 配置 footer -->
      <aside class="eq-side">
        <header class="es-head">
          <span class="es-eyebrow mono"
            >SECTIONS · {{ String(sections.length).padStart(2, "0") }}</span
          >
          <button class="es-mgr" type="button" @click="openSectionsDrawer">
            <span class="mono mr-1">⚙</span> 管理考题组
          </button>
        </header>

        <ul class="es-list">
          <li
            v-for="s in sections"
            :key="s.id"
            class="es-row"
            :class="{
              active: activeSection === s.key,
              inactive: !s.active,
              danger: (sectionStats[s.key]?.missing || 0) > 0
            }"
            @click="activeSection = s.key"
          >
            <span class="es-label">{{ s.label }}</span>
            <!-- chip 显示「抽题数 / 总题数」 — 抽题=0 染 warning(该组不参与考卷) -->
            <span
              class="es-count mono"
              :class="{
                'is-zero': (sectionStats[s.key]?.pick ?? 0) === 0,
                'is-over':
                  (sectionStats[s.key]?.pick ?? 0) >
                  (sectionStats[s.key]?.count ?? 0)
              }"
              :title="`本组抽题 ${sectionStats[s.key]?.pick ?? 0} 道 / 共 ${sectionStats[s.key]?.count ?? 0} 题`"
            >
              <b>{{ sectionStats[s.key]?.pick ?? 0 }}</b>
              <i>/</i>
              <span>{{ sectionStats[s.key]?.count ?? 0 }}</span>
            </span>
            <!-- 行内 hover icon 已删除 — 所有管理动作走顶部「管理考题组」按钮唤起的 drawer -->
          </li>
          <li v-if="!sections.length" class="es-empty">
            <span class="mono">∅</span> 暂无分组
          </li>
        </ul>

        <!-- footer:全局考试配置(用户决策:合并进 sidebar 底部) -->
        <footer v-if="cfgDraft" class="es-foot">
          <div class="es-foot-head">
            <span class="es-foot-eyebrow mono">EXAM CONFIG</span>
            <span v-if="cfgDirty" class="es-foot-dirty">● 未保存</span>
          </div>

          <div class="es-foot-field">
            <label class="es-foot-label">时长</label>
            <div class="num-input small">
              <button
                class="ni-btn"
                type="button"
                @click="bump('duration_minutes', -1)"
              >
                −
              </button>
              <input
                v-model.number="cfgDraft.duration_minutes"
                type="number"
                min="1"
                max="300"
                class="ni-input mono"
              />
              <span class="ni-unit">分</span>
              <button
                class="ni-btn"
                type="button"
                @click="bump('duration_minutes', 1)"
              >
                +
              </button>
            </div>
          </div>

          <div v-if="activeSection" class="es-rules">
            <div class="es-rules-head">
              <span class="es-foot-label">本组抽题规则</span>
              <button class="es-rule-add" type="button" @click="addDrawRule">
                + 添加
              </button>
            </div>
            <div v-if="!activeDrawRules.length" class="es-rules-empty">
              <template
                v-if="
                  !usesWeightedRules &&
                  (cfgDraft.per_section_count[activeSection] ?? 0) > 0
                "
              >
                当前为旧版按分组抽题（{{
                  cfgDraft.per_section_count[activeSection]
                }}
                题）；添加规则后可按题型和分值抽题。
              </template>
              <template v-else>按题型和分值设置本组抽题数量</template>
            </div>
            <div v-else class="es-rule-list">
              <div class="es-rule-labels mono">
                <span>题型</span><span>分值</span><span>抽题</span
                ><span>漏选</span><span>题库</span>
              </div>
              <div
                v-for="entry in activeDrawRules"
                :key="entry.index"
                class="es-rule-row"
              >
                <el-select
                  v-model="entry.rule.type"
                  @change="normalizeDrawRule(entry.rule)"
                >
                  <el-option
                    v-for="option in QUESTION_TYPE_OPTIONS"
                    :key="option.value"
                    :label="option.label"
                    :value="option.value"
                  />
                </el-select>
                <input
                  v-model.number="entry.rule.score"
                  type="number"
                  min="1"
                  max="1000"
                  step="1"
                  class="es-rule-input mono"
                  aria-label="题目分值"
                  @change="normalizeDrawRule(entry.rule)"
                />
                <input
                  v-model.number="entry.rule.count"
                  type="number"
                  min="1"
                  :max="Math.max(1, rulePoolCount(entry.rule))"
                  step="1"
                  class="es-rule-input mono"
                  aria-label="抽题数量"
                  @change="normalizeDrawRule(entry.rule)"
                />
                <input
                  v-if="entry.rule.type === 'multi_choice'"
                  v-model.number="entry.rule.miss_score"
                  type="number"
                  min="1"
                  :max="Math.max(1, entry.rule.score - 1)"
                  step="1"
                  class="es-rule-input mono"
                  placeholder="—"
                  title="漏选得分:选对部分、无错选时给的分;留空=全对才给分"
                  aria-label="漏选得分"
                  @change="normalizeDrawRule(entry.rule)"
                />
                <span v-else class="es-rule-void mono" aria-hidden="true"
                  >—</span
                >
                <span
                  class="es-rule-pool mono"
                  :class="{ 'is-empty': rulePoolCount(entry.rule) === 0 }"
                >
                  {{ rulePoolCount(entry.rule) }}
                </span>
                <button
                  class="es-rule-remove"
                  type="button"
                  title="删除规则"
                  @click="removeDrawRule(entry.index)"
                >
                  ×
                </button>
              </div>
            </div>
          </div>

          <div class="es-foot-summary">
            合计
            <b class="mono">{{ draftTotalQuestions }}</b> 题 · 自动满分
            <b class="mono">{{ draftTotalScore }}</b> 分
          </div>

          <div class="es-foot-actions">
            <el-button size="small" :disabled="!cfgDirty" @click="resetConfig"
              >撤销</el-button
            >
            <el-button
              size="small"
              type="primary"
              :loading="cfgSaving"
              :disabled="!cfgDirty"
              @click="saveConfig"
              >保存</el-button
            >
          </div>

          <button
            class="es-foot-link"
            type="button"
            @click="openSectionsDrawer"
          >
            管理分组 · 排序 →
          </button>
        </footer>
      </aside>

      <!-- 右栏 inspector: 题目主区 -->
      <main class="eq-main">
        <!-- 无 active section 时空态 -->
        <div v-if="!activeSection" class="eq-pick">
          <div class="ep-mark mono">←</div>
          <div class="ep-title">从左侧选择一个分组</div>
          <div class="ep-sub mono">SELECT A SECTION TO BROWSE QUESTIONS</div>
        </div>

        <template v-else>
          <!-- inspector 头 — 紧凑 toolbar(标题 + 筛选 + 主操作一行) -->
          <header class="eq-head">
            <div class="eq-head-text">
              <h3 class="eq-head-name">{{ sectionLabelOf(activeSection) }}</h3>
              <p class="eq-head-meta mono">
                {{ activeSection }} ·
                {{ currentSectionMeta?.active ? "ACTIVE" : "INACTIVE" }}
              </p>
            </div>
            <div class="eq-head-actions">
              <el-radio-group v-model="filterMissing" size="small">
                <el-radio-button value="all">全部</el-radio-button>
                <el-radio-button value="yes">缺答案</el-radio-button>
              </el-radio-group>
              <el-button type="primary" @click="openCreate">
                <span class="mono mr-1">+</span> 新增题目
              </el-button>
            </div>
          </header>

          <!-- 嵌套紧凑 stat 条 (该分组 stats, 4-cell hairline 分隔) -->
          <div class="eq-mini-hero">
            <div class="emh-block">
              <div class="emh-eyebrow">总题数</div>
              <div class="emh-num mono">
                {{ sectionStats[activeSection]?.count || 0 }}
              </div>
              <div class="emh-unit">题</div>
            </div>
            <div
              class="emh-block"
              :class="{ has: (sectionStats[activeSection]?.missing || 0) > 0 }"
              data-tone="danger"
            >
              <div class="emh-eyebrow">缺答案</div>
              <div class="emh-num mono">
                {{ sectionStats[activeSection]?.missing || 0 }}
              </div>
              <div class="emh-unit">
                {{
                  (sectionStats[activeSection]?.missing || 0) > 0
                    ? "需补全"
                    : "已全标注"
                }}
              </div>
            </div>
            <div class="emh-block emh-block-muted">
              <div class="emh-eyebrow">考试抽题</div>
              <div class="emh-num mono">
                {{ sectionStats[activeSection]?.pick || 0 }}
              </div>
              <div class="emh-unit">
                / {{ cfg?.pool_by_section?.[activeSection] || 0 }} 池
              </div>
            </div>
            <div class="emh-block emh-block-muted">
              <div class="emh-eyebrow">状态</div>
              <div class="emh-num emh-num-text">
                {{ currentSectionMeta?.active ? "启用" : "停用" }}
              </div>
              <div class="emh-unit">
                {{ currentSectionMeta?.active ? "出现在考卷" : "候选人跳过" }}
              </div>
            </div>
          </div>

          <!-- 题目列表 -->
          <section :key="activeSection" class="q-list">
            <div v-if="!currentItems.length" class="q-empty">
              <div class="qe-mark mono">∅</div>
              <div class="qe-title">
                {{
                  filterMissing === "yes"
                    ? "该组没有缺答案的题"
                    : "该组暂无题目"
                }}
              </div>
              <div class="qe-sub">
                {{
                  filterMissing === "yes"
                    ? "切回「全部」查看本组题目"
                    : "点击右上角「+ 新增题目」"
                }}
              </div>
            </div>

            <ol v-else class="q-rows">
              <li
                v-for="(q, i) in currentItems"
                :key="q.id"
                class="qrow"
                :class="{
                  missing: !hasAnswerKey(q),
                  inactive: !q.active
                }"
                :style="{ '--idx': i }"
                @click="openEdit(q)"
              >
                <!-- 题号 = 列表行 view-side index + 1, 不是 DB 的 section_no
                     删除留洞 / DB section_no 不连续 都不影响这里显示 -->
                <span class="qr-no mono">{{
                  String(i + 1).padStart(3, "0")
                }}</span>

                <div class="qr-body">
                  <div class="qr-title">{{ q.title }}</div>
                  <div
                    v-if="
                      q.title_image_url || q.type === 'subjective' || !q.active
                    "
                    class="qr-subline"
                  >
                    <span v-if="q.title_image_url" class="qr-tag">含图</span>
                    <span v-if="q.type === 'subjective'" class="qr-tag warn"
                      >主观</span
                    >
                    <span v-if="!q.active" class="qr-tag">停用</span>
                  </div>
                </div>

                <div class="qr-answer">
                  <span class="qr-score mono">{{ q.score }} 分</span>
                  <span class="qr-ans">
                    <span
                      v-if="q.type === 'single_choice' && q.correct_key"
                      class="qr-pill ok mono"
                      >{{ q.correct_key }}</span
                    >
                    <span
                      v-else-if="
                        q.type === 'multi_choice' &&
                        q.correct_keys &&
                        q.correct_keys.length
                      "
                      class="qr-pill ok mono"
                      >{{ q.correct_keys.join("") }}</span
                    >
                    <span
                      v-else-if="
                        q.type === 'fill_blank' || q.type === 'subjective'
                      "
                      class="qr-pill subj"
                      >AI</span
                    >
                    <span v-else class="qr-pill miss">缺</span>
                  </span>
                </div>

                <button
                  class="qr-del"
                  type="button"
                  title="删除题目"
                  :disabled="deletingQuestionId === q.id"
                  @click.stop="remove(q, i + 1)"
                >
                  ×
                </button>
              </li>
            </ol>
          </section>
        </template>
      </main>
    </div>

    <!-- ============== Drawer ============== -->
    <el-drawer
      v-model="drawerVisible"
      :title="editingId == null ? '新增题目' : '编辑题目'"
      direction="rtl"
      size="640px"
    >
      <div class="dr-form">
        <div class="dr-section">
          <div class="field">
            <label>分组</label>
            <el-select v-model="form.section" style="width: 100%">
              <el-option
                v-for="s in activeSections"
                :key="s.key"
                :label="s.label"
                :value="s.key"
              />
            </el-select>
          </div>

          <div class="field">
            <label>题型</label>
            <el-radio-group v-model="form.type" @change="onTypeChange">
              <el-radio value="single_choice">单选</el-radio>
              <el-radio value="multi_choice">多选</el-radio>
              <el-radio value="fill_blank">填空</el-radio>
              <el-radio value="subjective">主观</el-radio>
            </el-radio-group>
          </div>

          <div class="field field-score">
            <label>分值</label>
            <el-input-number
              v-model="form.score"
              :min="1"
              :max="1000"
              :step="1"
              controls-position="right"
            />
            <p class="dr-hint">抽题规则会按题型和分值匹配题目</p>
          </div>

          <div class="field">
            <label>题干</label>
            <el-input
              v-model="form.title"
              type="textarea"
              :rows="5"
              placeholder="题目内容"
            />
          </div>

          <!-- 单选 -->
          <div v-if="form.type === 'single_choice'" class="field">
            <label>选项与正确答案</label>
            <p class="dr-hint">点击右侧 ✓ 标记该项为正确答案</p>
            <div v-for="opt in form.options" :key="opt.key" class="opt-row">
              <span class="opt-key mono">{{ opt.key }}</span>
              <el-input v-model="opt.text" placeholder="选项内容" />
              <button
                class="opt-pick"
                :class="{ active: form.correct_key === opt.key }"
                type="button"
                @click="form.correct_key = opt.key"
              >
                {{ form.correct_key === opt.key ? "✓ 正确" : "标记为正确" }}
              </button>
            </div>
            <div v-if="!form.correct_key" class="dr-warn">
              <span class="mono">⚠</span> 还没设正确答案,该题不会被自动判分
            </div>
          </div>

          <!-- 多选:复用选项行,「标记为正确」改可多选 toggle -->
          <div v-else-if="form.type === 'multi_choice'" class="field">
            <label>选项与正确答案(可多选)</label>
            <p class="dr-hint">点击右侧标记该项为正确答案,可标记多个</p>
            <div v-for="opt in form.options" :key="opt.key" class="opt-row">
              <span class="opt-key mono">{{ opt.key }}</span>
              <el-input v-model="opt.text" placeholder="选项内容" />
              <button
                class="opt-pick"
                :class="{ active: (form.correct_keys || []).includes(opt.key) }"
                type="button"
                @click="toggleCorrectKey(opt.key)"
              >
                {{
                  (form.correct_keys || []).includes(opt.key)
                    ? "✓ 正确"
                    : "标记为正确"
                }}
              </button>
            </div>
            <div
              v-if="!form.correct_keys || !form.correct_keys.length"
              class="dr-warn"
            >
              <span class="mono">⚠</span> 还没设正确答案,该题不会被自动判分
            </div>
          </div>

          <!-- 填空:一组「空 N 参考答案」+ 复用 reference_answer 作 AI 评分要点 -->
          <template v-else-if="form.type === 'fill_blank'">
            <div class="field">
              <label>填空参考答案(按顺序)</label>
              <p class="dr-hint">
                按题干里空的顺序,依次填每空的参考答案,供 AI 判分对照
              </p>
              <div v-for="(b, i) in form.blanks" :key="i" class="blank-row">
                <span class="opt-key mono">{{ i + 1 }}</span>
                <el-input
                  v-model="form.blanks![i]"
                  placeholder="该空参考答案"
                />
                <button
                  class="blank-del"
                  type="button"
                  title="删除该空"
                  :disabled="(form.blanks?.length || 0) <= 1"
                  @click="removeBlank(i)"
                >
                  ×
                </button>
              </div>
              <button class="blank-add" type="button" @click="addBlank">
                <span class="mono">+</span> 加一空
              </button>
              <div
                v-if="!form.blanks || !form.blanks.some(b => (b || '').trim())"
                class="dr-warn"
              >
                <span class="mono">⚠</span> 还没填参考答案,AI
                判分会缺少对照依据
              </div>
            </div>

            <div class="field">
              <label>AI 评分要点(可选)</label>
              <el-input
                v-model="form.reference_answer"
                type="textarea"
                :rows="3"
                placeholder="给 AI 判分参考(候选人不会看到)"
              />
            </div>
          </template>

          <!-- 主观题 -->
          <div v-else class="field rubric-field">
            <label>评分点</label>
            <p class="dr-hint">
              每个评分点由 AI
              单独判定；分值合计必须等于题目分值，候选人不会看到。
            </p>
            <div
              v-for="(item, index) in form.rubric_items"
              :key="index"
              class="rubric-row"
            >
              <span class="rubric-index">评分点 {{ index + 1 }}</span>
              <el-input
                v-model="item.criterion"
                placeholder="例如：说明核心原因"
              />
              <el-input-number
                v-model="item.points"
                :min="1"
                :max="1000"
                :step="1"
                :precision="0"
                controls-position="right"
              />
              <button
                class="rubric-remove"
                type="button"
                title="删除评分点"
                :disabled="(form.rubric_items?.length || 0) <= 1"
                @click="removeRubricItem(index)"
              >
                ×
              </button>
            </div>
            <div
              class="rubric-summary"
              :class="{ matched: rubricMatchesQuestionScore }"
            >
              <span
                >已分配 <strong>{{ rubricAllocatedPoints }}</strong> 分</span
              >
              <span
                >题目分值 <strong>{{ form.score }}</strong> 分</span
              >
              <span class="rubric-status">{{
                rubricMatchesQuestionScore ? "分值已匹配" : "分值未匹配"
              }}</span>
            </div>
            <button class="rubric-add" type="button" @click="addRubricItem">
              ＋ 添加评分点
            </button>
          </div>

          <!-- 图片 -->
          <div v-if="editingId" class="field">
            <label>题干配图</label>
            <div v-if="form.title_image_url" class="img-preview-block">
              <img :src="form.title_image_url" class="img-preview" />
              <div class="img-meta">
                <code class="mono">{{ form.title_image_url }}</code>
                <el-button size="small" type="danger" link @click="deleteImage"
                  >删除图片</el-button
                >
              </div>
            </div>
            <div class="upload-block">
              <input
                type="file"
                accept="image/*"
                :disabled="uploading"
                class="upload-input"
                @change="onUploadImage"
              />
              <p class="dr-hint">PNG / JPG / GIF / WebP,≤ 10 MB</p>
            </div>
          </div>

          <div class="field row-inline">
            <label>启用</label>
            <el-switch v-model="form.active" />
            <span class="dr-hint inline">停用的题不会出现在考试卷里</span>
          </div>
        </div>
      </div>

      <template #footer>
        <div class="dr-footer">
          <el-button @click="drawerVisible = false">取消</el-button>
          <el-button type="primary" :loading="submitLoading" @click="submit">
            {{ editingId == null ? "创建" : "保存" }}
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- ============== 分组管理 Drawer (v4 重做) ============== -->
    <el-drawer
      v-model="sectionsDrawerVisible"
      :with-header="false"
      direction="rtl"
      size="600px"
      class="smg-drawer"
    >
      <div v-loading="sectionsLoading" class="smg">
        <!-- 自定义 header -->
        <header class="smg-head">
          <div class="smg-head-text">
            <span v-if="currentPaper" class="smg-scope mono"
              >CURRENT PAPER · {{ currentPaper.name }}</span
            >
            <h2 class="smg-head-title">分组管理</h2>
          </div>
          <div class="smg-head-actions">
            <el-button
              :disabled="sections.length < 2"
              @click="mergeDialogVisible = true"
            >
              合并题组
            </el-button>
            <button
              class="smg-close"
              type="button"
              @click="sectionsDrawerVisible = false"
            >
              ×
            </button>
          </div>
        </header>

        <!-- 顶部 3 cell stats — 跨所有分组汇总 -->
        <div class="smg-stats">
          <div class="smg-stat">
            <span class="smg-stat-num mono">{{ sections.length }}</span>
            <span class="smg-stat-label">分组</span>
          </div>
          <div class="smg-stat">
            <span class="smg-stat-num mono">{{
              totalQuestionsAcrossSections
            }}</span>
            <span class="smg-stat-label">题目</span>
          </div>
          <div class="smg-stat">
            <span class="smg-stat-num mono">{{ activeSectionsCount }}</span>
            <span class="smg-stat-label">启用</span>
          </div>
        </div>

        <!-- 新建分组 — 一行大输入框 + brand 按钮 -->
        <div class="smg-add">
          <input
            v-model="newSectionLabel"
            class="smg-add-input"
            placeholder="输入新分组名,例如「言语理解」"
            maxlength="120"
            @keyup.enter="addSection"
          />
          <button
            class="smg-add-btn"
            :disabled="!newSectionLabel.trim() || newSectionLoading"
            @click="addSection"
          >
            <span class="mono">+</span>
            新建
          </button>
        </div>

        <!-- 分组列表 — 卡片型 -->
        <ol v-if="sections.length" class="smg-list">
          <li
            v-for="(s, idx) in sections"
            :key="s.id"
            class="smg-row"
            :class="{ inactive: !s.active, editing: editingSectionId === s.id }"
          >
            <!-- 左侧:拖柄 + 行号 -->
            <div class="smg-lead">
              <span class="smg-handle" title="拖动排序(占位)">⋮⋮</span>
              <span class="smg-no mono">{{
                String(idx + 1).padStart(2, "0")
              }}</span>
            </div>

            <!-- 主体 -->
            <div class="smg-main">
              <template v-if="editingSectionId === s.id">
                <input
                  v-model="editingSectionLabel"
                  :data-edit-section="s.id"
                  class="smg-edit-input"
                  maxlength="120"
                  @keyup.enter="saveEditSection(s)"
                  @keyup.esc="cancelEditSection"
                />
                <div class="smg-edit-actions">
                  <button
                    class="smg-mini primary"
                    type="button"
                    @click="saveEditSection(s)"
                  >
                    保存
                  </button>
                  <button
                    class="smg-mini"
                    type="button"
                    @click="cancelEditSection"
                  >
                    取消
                  </button>
                </div>
              </template>
              <template v-else>
                <div class="smg-label">{{ s.label }}</div>
                <div class="smg-meta">
                  <b class="mono">{{ s.question_count }}</b> 道题
                  <span v-if="!s.active" class="smg-flag">已停用</span>
                </div>
              </template>
            </div>

            <!-- 右侧操作 -->
            <div v-if="editingSectionId !== s.id" class="smg-actions">
              <div class="smg-order">
                <button
                  class="smg-tiny"
                  type="button"
                  title="上移"
                  :disabled="idx === 0"
                  @click="moveSection(idx, -1)"
                >
                  ↑
                </button>
                <button
                  class="smg-tiny"
                  type="button"
                  title="下移"
                  :disabled="idx === sections.length - 1"
                  @click="moveSection(idx, 1)"
                >
                  ↓
                </button>
              </div>
              <el-switch
                :model-value="s.active"
                size="default"
                class="smg-switch"
                @change="toggleSectionActive(s)"
              />
              <button
                class="smg-icon"
                type="button"
                title="改名"
                @click="startEditSection(s)"
              >
                ✎
              </button>
              <button
                class="smg-icon danger"
                type="button"
                :title="
                  s.question_count > 0
                    ? `分组下还有 ${s.question_count} 道题, 请先去主页面删除`
                    : '删除分组'
                "
                :disabled="s.question_count > 0"
                @click="removeSection(s)"
              >
                ×
              </button>
            </div>
          </li>
        </ol>

        <!-- 空态 -->
        <div v-else class="smg-empty">
          <div class="smg-empty-mark mono">∅</div>
          <div class="smg-empty-title">还没有分组</div>
          <div class="smg-empty-sub">在上方输入名称,新建第一个分组</div>
        </div>
      </div>
    </el-drawer>

    <ExamSectionMergeDialog
      v-model:open="mergeDialogVisible"
      :paper-id="currentPaperId"
      :sections="sections"
      :on-merged="onSectionsMerged"
    />

    <!-- ============== 试卷管理 Drawer ============== -->
    <el-drawer
      v-model="papersDrawerVisible"
      :with-header="false"
      direction="rtl"
      size="600px"
      class="smg-drawer"
    >
      <div v-loading="papersLoading" class="smg">
        <!-- 自定义 header -->
        <header class="smg-head">
          <div class="smg-head-text">
            <h2 class="smg-head-title">试卷管理</h2>
          </div>
          <button
            class="smg-close"
            type="button"
            @click="papersDrawerVisible = false"
          >
            ×
          </button>
        </header>

        <!-- 顶部 3 cell stats — 跨所有试卷汇总 -->
        <div class="smg-stats">
          <div class="smg-stat">
            <span class="smg-stat-num mono">{{ papers.length }}</span>
            <span class="smg-stat-label">试卷</span>
          </div>
          <div class="smg-stat">
            <span class="smg-stat-num mono">{{
              papers.reduce((s, p) => s + p.question_count, 0)
            }}</span>
            <span class="smg-stat-label">题目</span>
          </div>
          <div class="smg-stat">
            <span class="smg-stat-num mono">{{
              papers.reduce((s, p) => s + p.attempt_count, 0)
            }}</span>
            <span class="smg-stat-label">答题记录</span>
          </div>
        </div>

        <!-- 新建试卷 — 一行大输入框 + brand 按钮 -->
        <div class="smg-add">
          <input
            v-model="newPaperName"
            class="smg-add-input"
            placeholder="输入新卷名,例如「秋招卷B」"
            maxlength="120"
            @keyup.enter="addPaper"
          />
          <button
            class="smg-add-btn"
            :disabled="!newPaperName.trim() || newPaperLoading"
            @click="addPaper"
          >
            <span class="mono">+</span>
            新建
          </button>
        </div>

        <!-- 试卷列表 — 卡片型 -->
        <ol v-if="papers.length" class="smg-list">
          <li
            v-for="(p, idx) in papers"
            :key="p.id"
            class="smg-row"
            :class="{ inactive: !p.active, editing: editingPaperId === p.id }"
          >
            <!-- 左侧:行号 -->
            <div class="smg-lead">
              <span class="smg-no mono">{{
                String(idx + 1).padStart(2, "0")
              }}</span>
            </div>

            <!-- 主体 -->
            <div class="smg-main">
              <template v-if="editingPaperId === p.id">
                <input
                  v-model="editingPaperName"
                  :data-edit-paper="p.id"
                  class="smg-edit-input"
                  maxlength="120"
                  @keyup.enter="saveEditPaper(p)"
                  @keyup.esc="cancelEditPaper"
                />
                <div class="smg-edit-actions">
                  <button
                    class="smg-mini primary"
                    type="button"
                    @click="saveEditPaper(p)"
                  >
                    保存
                  </button>
                  <button
                    class="smg-mini"
                    type="button"
                    @click="cancelEditPaper"
                  >
                    取消
                  </button>
                </div>
              </template>
              <template v-else>
                <div class="smg-label">
                  {{ p.name }}
                  <span v-if="p.is_default" class="ps-badge mono">默认</span>
                </div>
                <div class="smg-meta">
                  <b class="mono">{{ p.question_count }}</b> 道题 ·
                  <b class="mono">{{ p.attempt_count }}</b> 条答题记录 ·
                  {{ audienceLabel(p.audience) }}
                  <span v-if="!p.active" class="smg-flag">已停用</span>
                </div>
              </template>
            </div>

            <!-- 右侧操作 -->
            <div
              v-if="editingPaperId !== p.id"
              class="smg-actions paper-actions"
            >
              <button class="smg-mini" type="button" @click="togglePolicy(p)">
                {{ policyPaperId === p.id ? "收起策略" : "员工考试策略" }}
              </button>
              <button class="smg-mini" type="button" @click="copyPaperLink(p)">
                复制链接
              </button>
              <button class="smg-mini" type="button" @click="duplicatePaper(p)">
                复制整卷
              </button>
              <button
                v-if="!p.is_default"
                class="smg-mini"
                type="button"
                @click="makeDefaultPaper(p)"
              >
                设默认
              </button>
              <el-switch
                :model-value="p.active"
                size="default"
                class="smg-switch"
                @change="togglePaperActive(p)"
              />
              <button
                class="smg-icon"
                type="button"
                title="改名"
                @click="startEditPaper(p)"
              >
                ✎
              </button>
              <button
                class="smg-icon danger"
                type="button"
                :title="
                  p.is_default
                    ? '默认试卷不能删除, 请先把其它卷设为默认'
                    : '删除试卷'
                "
                :disabled="p.is_default"
                @click="removePaper(p)"
              >
                ×
              </button>
            </div>

            <!-- 员工考试策略(设计 §5.1)—— audience 是总闸,面试卷不展开其余字段 -->
            <div v-if="policyPaperId === p.id && policyDraft" class="pol-panel">
              <div class="pol-field">
                <label class="pol-label">受众</label>
                <el-select v-model="policyDraft.audience" class="pol-control">
                  <el-option
                    v-for="o in POLICY_AUDIENCE_OPTIONS"
                    :key="o.value"
                    :label="o.label"
                    :value="o.value"
                  />
                </el-select>
                <p class="pol-hint">
                  只有「员工」/「通用」卷能被指派给员工;改成「面试」后下面的策略不生效
                </p>
              </div>

              <template v-if="policyNeedsEmployeeFields">
                <div class="pol-field">
                  <label class="pol-label">及格线</label>
                  <div class="pol-inline">
                    <el-switch
                      v-model="policyHasPassScore"
                      @change="onPassScoreToggle(p.total_score)"
                    />
                    <span class="pol-inline-text">
                      {{
                        policyHasPassScore
                          ? "判定通过 / 未通过"
                          : "只记分,不判通过"
                      }}
                    </span>
                    <el-input-number
                      v-if="policyHasPassScore"
                      v-model="policyDraft.pass_score"
                      class="pol-number"
                      :min="0"
                      :max="p.total_score"
                      :step="1"
                      controls-position="right"
                    />
                  </div>
                  <p class="pol-hint">
                    关闭则只记分不判通过,批次看板的通过率显示「未设及格线」(不是
                    0%); 满分 {{ p.total_score }} 分
                  </p>
                </div>

                <div class="pol-field">
                  <label class="pol-label">最大考试次数</label>
                  <el-input-number
                    v-model="policyDraft.max_attempts"
                    class="pol-control"
                    :min="0"
                    :step="1"
                    controls-position="right"
                  />
                  <p class="pol-hint">0 = 不限次数;每开考一次即占用一次</p>
                </div>

                <div class="pol-field">
                  <label class="pol-label">重考间隔(天)</label>
                  <el-input-number
                    v-model="policyDraft.retake_interval_days"
                    class="pol-control"
                    :min="0"
                    :step="1"
                    controls-position="right"
                  />
                  <p class="pol-hint">0 = 无间隔;从上一份答卷的交卷时间起算</p>
                </div>

                <div class="pol-field">
                  <label class="pol-label">成绩口径</label>
                  <el-select
                    v-model="policyDraft.score_rule"
                    class="pol-control"
                  >
                    <el-option
                      v-for="o in POLICY_SCORE_RULE_OPTIONS"
                      :key="o.value"
                      :label="o.label"
                      :value="o.value"
                    />
                  </el-select>
                  <p class="pol-hint">
                    多次考试时的有效成绩;选「取最新一次」意味着通过状态可能回退
                  </p>
                </div>

                <div class="pol-field">
                  <label class="pol-label">反作弊等级</label>
                  <el-select
                    v-model="policyDraft.anti_cheat_level"
                    class="pol-control"
                  >
                    <el-option
                      v-for="o in POLICY_ANTI_CHEAT_OPTIONS"
                      :key="o.value"
                      :label="o.label"
                      :value="o.value"
                    />
                  </el-select>
                  <p class="pol-hint">
                    各等级都保留计时、随机抽题和题序/选项乱序
                  </p>
                </div>
              </template>

              <div class="pol-note">
                策略在创建指派批次时冻结进批次快照;之后改这里不影响已存在的批次。
              </div>

              <div class="pol-actions">
                <button
                  class="smg-mini primary"
                  type="button"
                  :disabled="policySaving"
                  @click="savePolicy(p)"
                >
                  {{ policySaving ? "保存中…" : "保存策略" }}
                </button>
                <button class="smg-mini" type="button" @click="togglePolicy(p)">
                  取消
                </button>
              </div>
            </div>
          </li>
        </ol>

        <!-- 空态 -->
        <div v-else class="smg-empty">
          <div class="smg-empty-mark mono">∅</div>
          <div class="smg-empty-title">还没有试卷</div>
          <div class="smg-empty-sub">在上方输入名称,新建第一套试卷</div>
        </div>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
/* ============================================================
 * Exam Question Bank — Apple HIG 式清晰克制(STYLE.md §2.2)
 *   - 全局 .page-head 走 index.scss,页内不复刻标题横幅
 *   - 双栏 console: 左 sidebar 分组导航 + 配置 footer / 右 inspector
 *   - 右栏头是紧凑 toolbar(标题 + 筛选 + 主操作一行),无竖条无 eyebrow
 *   - 统计以中性紧凑 stat 条呈现,数字可读优先于装饰
 *   - color-mix 整格染色仅用于警示态(缺答案 / 抽题=0)
 *   - 列表 = 单卡 wrap + hairline 行,hover 浅灰
 *   - 语义色 success/warning/danger 仅做语义,品牌色克制
 * ============================================================ */
.eq-page {
  padding: 0 48px 64px;
  min-height: 100%;

  .mono {
    font-family: var(--font-mono);
    font-feature-settings:
      "tnum" 1,
      "lnum" 1;
  }
  .mr-1 {
    margin-right: 4px;
  }
}

/* .page-head 走全局规则(src/style/index.scss),含展开/折叠过渡 */

/* ============================================================
 * 试卷切换器 — page-head 下方一行 tab, 复用 .es-mgr 的按钮质感
 *   - active: 左侧 3px brand 竖条 + brand 文本(同 .es-row.active 手势)
 *   - is_default 用 .ps-badge(同 smg 卡片里的默认徽章共用)
 * ============================================================ */
.paper-switch {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin: 0 0 20px;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--line);
}
.ps-tab {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  height: 36px;
  padding: 0 14px 0 11px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-left: 3px solid transparent;
  border-radius: var(--radius-sm);
  font-family: inherit;
  font-size: 13.5px;
  font-weight: 500;
  color: var(--ink-muted);
  cursor: pointer;
  transition: all 0.12s ease-out;

  &:hover {
    border-color: var(--brand-600);
    color: var(--ink-strong);
  }
  &.active {
    border-left-color: var(--brand-600);
    color: var(--brand-600);
    font-weight: 600;
    background: color-mix(in srgb, var(--brand-600) 8%, transparent);
  }
  /* 停用卷仍可选中查看(candidate 端才真正拦, 这里只淡化), active 优先级更高 */
  &.off:not(.active) {
    opacity: 0.5;
  }
}
.ps-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 200px;
}
.ps-badge {
  font-size: 10.5px;
  padding: 1px 6px;
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--brand-600) 14%, transparent);
  color: var(--brand-600);
  font-weight: 600;
  letter-spacing: 0.04em;
}
/* 中文「⚙ 管理试卷」— 跟 .es-mgr 同质感, 靠右对齐 */
.ps-mgr {
  height: 36px;
  padding: 0 14px;
  background: transparent;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  font-family: inherit;
  font-size: 13px;
  font-weight: 500;
  color: var(--ink-muted);
  cursor: pointer;
  margin-left: auto;
  transition: all 0.12s ease-out;
  white-space: nowrap;

  &:hover {
    border-color: var(--brand-600);
    color: var(--brand-600);
  }
  .mono {
    color: var(--brand-600);
    font-weight: 600;
  }
}

/* ============================================================
 * 双栏 console: 左 sidebar (分组导航 + 配置 footer) + 右 inspector
 *   - 无顶部 Hero 横幅; KPI 数字以右栏内嵌的紧凑 stat 条呈现 (≤24px)
 * ============================================================ */
.eq-console {
  display: grid;
  grid-template-columns: 320px minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

/* ============== 左栏 sidebar ============== */
.eq-side {
  position: sticky;
  top: 24px;
  display: flex;
  flex-direction: column;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  max-height: calc(100vh - 64px);
  overflow: hidden;
}
.es-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 16px;
  border-bottom: 1px solid var(--line);
  flex-shrink: 0;
}
.es-eyebrow {
  font-size: 11px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--ink-faint);
  font-weight: 500;
}
/* 中文「⚙ 管理考题组」— 13px sans, ⚙ 符号 inline mono, sidebar 唯一管理入口 */
.es-mgr {
  background: transparent;
  border: 1px solid var(--line);
  padding: 5px 11px;
  font-family: inherit;
  font-size: 13px;
  font-weight: 500;
  color: var(--ink-muted);
  cursor: pointer;
  border-radius: var(--radius-sm);
  transition: all 0.12s ease-out;
  white-space: nowrap;
  &:hover {
    border-color: var(--brand-600);
    color: var(--brand-600);
  }
  .mono {
    color: var(--brand-600);
    font-weight: 600;
  }
}

.es-list {
  flex: 1;
  overflow-y: auto;
  list-style: none;
  margin: 0;
  padding: 4px 0;
  /* 滚动条收紧 */
  scrollbar-width: thin;
  &::-webkit-scrollbar {
    width: 6px;
  }
  &::-webkit-scrollbar-thumb {
    background: color-mix(in srgb, var(--ink-faint) 30%, transparent);
    border-radius: 3px;
  }
}
.es-row {
  display: grid;
  /* label + chip (无行内 actions, 所有管理走 drawer) */
  grid-template-columns: 1fr auto;
  align-items: center;
  gap: 10px;
  padding: 11px 16px;
  cursor: pointer;
  position: relative;
  transition: background 0.12s ease-out;

  &::before {
    content: "";
    position: absolute;
    left: 0;
    top: 8px;
    bottom: 8px;
    width: 3px;
    background: transparent;
    transition: background 0.15s ease-out;
  }
  &:hover {
    background: var(--surface-sunken);
  }
  &.active {
    background: color-mix(in srgb, var(--brand-600) 8%, transparent);
    &::before {
      background: var(--brand-600);
    }
    .es-label {
      color: var(--brand-600);
      font-weight: 600;
    }
    /* active 时 chip 边 + 分子(抽题数) 变 brand;
       但 is-zero / is-over 状态色优先, 不被 brand 覆盖 */
    .es-count:not(.is-zero):not(.is-over) {
      border-color: var(--brand-600);
      b {
        color: var(--brand-600);
      }
    }
  }
  &.inactive .es-label,
  &.inactive .es-count {
    opacity: 0.5;
  }
  /* danger = 该组有缺答案 — 染分母提示, 分子保持(避免跟 is-zero 状态色撞) */
  &.danger:not(.active) .es-count:not(.is-zero):not(.is-over) {
    border-color: color-mix(in srgb, var(--danger) 40%, transparent);
    > span:last-child {
      color: var(--danger);
    }
  }
}
.es-label {
  font-size: 14.5px;
  color: var(--ink-strong);
  font-weight: 500;
  letter-spacing: -0.005em;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* chip = 「抽题数 / 总题数」, 11.5px mono 纯数字, 跟 STYLE.md §2.3.1 中文红线无关 */
.es-count {
  font-size: 11.5px;
  font-family: var(--font-mono);
  padding: 2px 8px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
  display: inline-flex;
  align-items: baseline;
  justify-content: center;
  gap: 0;
  min-width: 48px;
  transition:
    border-color 0.12s ease-out,
    background 0.12s ease-out;

  /* 分子: 抽题数 — 主体, 字重 600 ink-strong, 视觉主角 */
  b {
    font-style: normal;
    font-weight: 600;
    color: var(--ink-strong);
  }
  /* 斜线: 装饰, 弱化 */
  i {
    font-style: normal;
    margin: 0 2px;
    color: var(--ink-300, #c8ccd4);
  }
  /* 分母: 总题数 — ink-faint 灰, 跟分子拉开主次 */
  > span:last-child {
    color: var(--ink-faint);
    font-weight: 500;
  }

  /* 状态语义 (优先级最高, 覆盖 active / danger 行的 chip 样式) */
  &.is-zero {
    /* 抽题数 = 0 → warning 染色, 提醒「这组不参与考试」 */
    border-color: color-mix(in srgb, var(--warning) 36%, transparent);
    background: color-mix(in srgb, var(--warning) 10%, transparent);
    b {
      color: var(--warning);
    }
  }
  &.is-over {
    /* 抽题数 > 总题数 → danger (cfg 配置超出实际池容量) */
    border-color: var(--danger);
    background: color-mix(in srgb, var(--danger) 8%, transparent);
    b {
      color: var(--danger);
    }
  }
}
/* .es-actions / .es-icon 已删除 — sidebar 行无管理按钮, 所有管理走 drawer */

/* 中文「暂无分组」 — 13.5px sans, ∅ 符号用 mono inline */
.es-empty {
  padding: 28px 16px;
  text-align: center;
  font-size: 13.5px;
  color: var(--ink-faint);

  .mono {
    margin-right: 4px;
    font-size: 15px;
    color: var(--ink-300, #c8ccd4);
  }
}

/* sidebar footer — 考试配置(合并进来,Notion-like) */
.es-foot {
  flex-shrink: 0;
  padding: 14px 16px 14px;
  border-top: 1px solid var(--line);
  background: var(--surface-panel);
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.es-foot-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
}
.es-foot-eyebrow {
  font-size: 10.5px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--brand-600);
  font-weight: 600;
}
/* 中文「未保存」— 字号 ≥ 12.5px, sans, 不 uppercase (uppercase 对中文无效) */
.es-foot-dirty {
  font-size: 12.5px;
  color: var(--warning);
  font-weight: 600;
  animation: live-pulse 2s ease-in-out infinite;
}
.es-foot-field {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
/* 中文「时长 / 本组抽题规则」 — 13px sans, BI 红线对齐 */
.es-foot-label {
  font-size: 13px;
  color: var(--ink-muted);
  font-weight: 500;
}
.es-rules {
  display: flex;
  flex-direction: column;
  gap: 7px;
}
.es-rules-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.es-rule-add,
.es-rule-remove {
  border: 0;
  background: transparent;
  font-family: inherit;
  cursor: pointer;
}
.es-rule-add {
  padding: 2px 0;
  color: var(--brand-600);
  font-size: 13.5px;
  font-weight: 600;
  &:hover {
    text-decoration: underline;
  }
}
.es-rule-list {
  display: flex;
  flex-direction: column;
  gap: 5px;
}
.es-rule-labels,
.es-rule-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 42px 42px 42px 28px 20px;
  gap: 5px;
  align-items: center;
}
.es-rule-labels {
  color: var(--ink-faint);
  font-size: 13.5px;
  letter-spacing: 0.02em;
}
.es-rule-row {
  min-width: 0;

  .el-select {
    min-width: 0;
  }
}
.es-rule-input {
  width: 100%;
  height: 32px;
  padding: 0 3px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-base);
  color: var(--ink-strong);
  font-size: 13.5px;
  text-align: center;
  outline: none;
  -moz-appearance: textfield;

  &:focus {
    border-color: var(--brand-600);
    box-shadow: 0 0 0 2px color-mix(in srgb, var(--brand-600) 14%, transparent);
  }
  &::-webkit-outer-spin-button,
  &::-webkit-inner-spin-button {
    -webkit-appearance: none;
    margin: 0;
  }
}
.es-rule-void {
  font-size: 13.5px;
  color: var(--ink-faint);
  text-align: center;
}
.es-rule-pool {
  font-size: 13.5px;
  color: var(--ink-muted);
  text-align: center;

  &.is-empty {
    color: var(--danger);
  }
}
.es-rule-remove {
  min-height: 32px;
  padding: 0;
  color: var(--ink-faint);
  font-size: 18px;
  line-height: 1;
  border-radius: var(--radius-sm);

  &:hover {
    color: var(--danger);
    background: color-mix(in srgb, var(--danger) 10%, transparent);
  }
}
.es-rules-empty {
  padding: 8px 10px;
  border: 1px dashed var(--line);
  border-radius: var(--radius-sm);
  color: var(--ink-faint);
  font-size: 13.5px;
  line-height: 1.5;
}
/* 中文「合计 N 题 · X 分/题」 — 13px sans, 数字部分 inline 14px mono */
.es-foot-summary {
  font-size: 13px;
  color: var(--ink-muted);
  text-align: center;
  padding: 6px 0 0;
  border-top: 1px dashed color-mix(in srgb, var(--brand-600) 20%, transparent);

  b.mono {
    font-size: 14px;
    font-weight: 600;
    color: var(--brand-600);
    font-feature-settings:
      "tnum" 1,
      "lnum" 1;
    margin: 0 2px;
  }
}
.es-foot-actions {
  display: flex;
  gap: 6px;
  justify-content: flex-end;
}
/* 中文「管理分组 · 排序 →」 — 13px sans, 不 mono, 不 uppercase */
.es-foot-link {
  align-self: flex-end;
  background: transparent;
  border: 0;
  font-family: inherit;
  font-size: 13px;
  font-weight: 500;
  color: var(--brand-600);
  cursor: pointer;
  padding: 4px 0;
  margin-top: 2px;
  transition: opacity 0.12s ease-out;
  &:hover {
    text-decoration: underline;
  }
}

/* ============== 右栏 inspector ============== */
.eq-main {
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  padding: 28px 32px 32px;
  min-height: 560px;
  position: relative;
}

/* 空态 ← 提示 */
.eq-pick {
  text-align: center;
  padding: 120px 24px 80px;

  .ep-mark {
    font-size: 64px;
    color: var(--ink-300, #c8ccd4);
    line-height: 1;
    margin-bottom: 18px;
    letter-spacing: -0.02em;
  }
  .ep-title {
    font-size: 18px;
    color: var(--ink-strong);
    font-weight: 500;
    margin-bottom: 10px;
  }
  .ep-sub {
    font-size: 11.5px;
    letter-spacing: 0.18em;
    color: var(--ink-faint);
    text-transform: uppercase;
  }
}

/* inspector 头 */
.eq-head {
  display: grid;
  grid-template-columns: 1fr auto;
  align-items: end;
  gap: 16px;
  margin-bottom: 22px;
}
.eq-head-text {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.eq-head-name {
  font-size: 18px;
  font-weight: 600;
  letter-spacing: -0.01em;
  color: var(--ink-strong);
  margin: 0;
  line-height: 1.3;
}
.eq-head-meta {
  font-size: 11.5px;
  color: var(--ink-faint);
  letter-spacing: 0.06em;
  margin: 4px 0 0;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}
.eq-head-actions {
  display: flex;
  gap: 10px;
  align-items: center;
  flex-shrink: 0;
}

/* 嵌套紧凑 stat 条 — 4-cell hairline 分隔, ≤24px 数字 */
.eq-mini-hero {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 0;
  margin-bottom: 26px;
  border: 1px solid var(--line);
  background: var(--surface-base);
  border-radius: var(--radius-sm);
  overflow: hidden;
}
.emh-block {
  padding: 14px 16px 12px;
  border-right: 1px solid var(--line);
  display: flex;
  flex-direction: column;
  gap: 2px;

  &:last-child {
    border-right: 0;
  }

  /* 中文「总题数 / 缺答案 / 考试抽题 / 状态」— 12px sans, 不 mono, 不 uppercase (uppercase 对中文无效) */
  .emh-eyebrow {
    font-size: 12px;
    letter-spacing: 0.02em;
    color: var(--ink-faint);
    font-weight: 500;
  }
  .emh-num {
    font-size: 24px;
    font-weight: 600;
    letter-spacing: -0.02em;
    line-height: 1;
    color: var(--ink-strong);
    font-feature-settings:
      "tnum" 1,
      "lnum" 1;
    margin: 4px 0 2px;
  }
  .emh-num-text {
    /* 「启用 / 停用」中文字段 18px sans 500, 跟数字字段视觉权重对齐 */
    font-size: 18px;
    font-weight: 500;
    letter-spacing: -0.005em;
  }
  /* 中文「题 / 需补全 / 出现在考卷 / 候选人跳过」— 13px sans BI 红线对齐 */
  .emh-unit {
    font-size: 13px;
    color: var(--ink-muted);
  }

  &.has[data-tone="danger"] {
    background: color-mix(in srgb, var(--danger) 5%, transparent);
    .emh-eyebrow,
    .emh-num,
    .emh-unit {
      color: var(--danger);
    }
  }
  &.emh-block-muted .emh-num {
    color: var(--ink-muted);
    font-weight: 500;
  }
}

/* num-input — 紧凑步进数字框(sidebar footer 用) */
.num-input {
  display: inline-flex;
  align-items: center;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  height: 36px;
  width: fit-content;
  padding: 0 4px;
  transition:
    border-color 0.15s ease-out,
    box-shadow 0.15s ease-out;

  &:focus-within {
    border-color: var(--brand-600);
    box-shadow: 0 0 0 3px color-mix(in srgb, var(--brand-600) 15%, transparent);
  }
  &.small {
    height: 30px;
    padding: 0 3px;
  }
}
.ni-btn {
  width: 24px;
  height: 24px;
  background: transparent;
  border: 0;
  font-size: 14px;
  line-height: 1;
  color: var(--ink-muted);
  cursor: pointer;
  font-family: inherit;
  border-radius: var(--radius-sm);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  transition:
    background 0.12s ease-out,
    color 0.12s ease-out;

  &:hover {
    background: var(--brand-600);
    color: var(--surface-base);
  }
  &:active {
    transform: scale(0.92);
  }
}
.num-input.small .ni-btn {
  width: 22px;
  height: 22px;
  font-size: 12px;
}
.ni-input {
  width: 56px;
  border: 0;
  text-align: center;
  font-size: 15px;
  font-weight: 600;
  color: var(--ink-strong);
  outline: none;
  background: transparent;
  letter-spacing: -0.01em;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
  -moz-appearance: textfield;

  &::-webkit-outer-spin-button,
  &::-webkit-inner-spin-button {
    -webkit-appearance: none;
    margin: 0;
  }
}
.num-input.small .ni-input {
  width: 40px;
  font-size: 14.5px;
}
.ni-unit {
  display: inline-flex;
  align-items: center;
  padding-left: 8px;
  padding-right: 6px;
  font-size: 12px;
  color: var(--ink-muted);
  letter-spacing: 0.04em;
  border-left: 1px solid var(--line);
  margin-left: 2px;
  align-self: stretch;
}

/* ============================================================
 * 题目列表 — 单白卡 wrap + hairline 行
 *   (v3: 嵌在右栏 .eq-main 里; 列表 wrap 取消独立 border, 因为外层已有)
 * ============================================================ */
.q-list {
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  min-height: 240px;
  overflow: hidden;
}

/* 空态 */
.q-empty {
  text-align: center;
  padding: 80px 24px 64px;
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
/* 中文「切回『全部』查看本组题目」/ 「点击右上角『+ 新增题目』」— 13px sans, 不 uppercase */
.qe-sub {
  font-size: 13px;
  color: var(--ink-faint);
  line-height: 1.6;
}

/* 列表行 */
.q-rows {
  list-style: none;
  margin: 0;
  padding: 0;
}
.qrow {
  display: grid;
  /* 3 段:题号 / 主体(title+inline tags) / 答案 pill;删除按钮叠在最右 */
  grid-template-columns: 60px 1fr auto;
  gap: 20px;
  align-items: center;
  padding: 18px 56px 18px 22px; /* 右 56px 给浮现删除按钮留位; 左 22 给 hover ::before 短条留位 */
  border-bottom: 1px solid var(--line);
  cursor: pointer;
  position: relative;
  transition: background 0.12s ease-out;
  animation: qrow-rise 0.32s cubic-bezier(0.2, 0.8, 0.2, 1) both;
  animation-delay: calc(min(var(--idx, 0), 8) * 24ms);

  /* v3: 左侧 3px brand 短条 — hover/missing 时出现, 当前行有"被选中"的强烈视觉 */
  &::before {
    content: "";
    position: absolute;
    left: 0;
    top: 16px;
    bottom: 16px;
    width: 3px;
    background: transparent;
    transition: background 0.15s ease-out;
  }

  &:last-child {
    border-bottom: 0;
  }
  &:hover {
    background: var(--surface-sunken);
    &::before {
      background: var(--brand-600);
    }
  }
  &.missing {
    background: color-mix(in srgb, var(--danger) 4%, transparent);
  }
  &.missing::before {
    background: var(--danger);
  }
  &.missing:hover {
    background: color-mix(in srgb, var(--danger) 7%, transparent);
  }
  &.inactive {
    opacity: 0.42;
  }

  /* hover 时让删除按钮浮现 */
  &:hover .qr-del {
    opacity: 1;
    transform: scale(1);
  }
}
@keyframes qrow-rise {
  from {
    opacity: 0;
    transform: translateY(4px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}

/* 题号 — v3 加大到 18px JetBrains Mono, 试卷感(用户明选) */
.qr-no {
  font-size: 18px;
  font-family: var(--font-mono);
  font-weight: 500;
  color: var(--ink-faint);
  letter-spacing: -0.02em;
  text-align: right;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
  line-height: 1;
}
.qr-body {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.qr-answer {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}
.qr-score {
  color: var(--ink-muted);
  font-size: 14px;
  white-space: nowrap;
}
.qr-title {
  font-size: 15.5px;
  font-weight: 500;
  color: var(--ink-strong);
  line-height: 1.55;
  letter-spacing: -0.005em;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.qr-subline {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 6px;
}
/* 中文标签「含图 / 主观 / 停用」 — 12.5px sans, 不 mono, 不 uppercase, 字号到中文渲染安全档 */
.qr-tag {
  font-size: 12.5px;
  padding: 3px 9px;
  background: var(--surface-base);
  border: 1px solid var(--line);
  color: var(--ink-muted);
  border-radius: var(--radius-sm);
  line-height: 1.35;

  &.warn {
    background: color-mix(in srgb, var(--warning) 12%, transparent);
    color: var(--warning);
    border-color: color-mix(in srgb, var(--warning) 26%, transparent);
  }
}

/* 答案 pill — 用户读题后第一眼看的字段, 字号拉到 14px (STYLE.md 红线) */
.qr-pill {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 40px;
  height: 30px;
  padding: 0 12px;
  border-radius: var(--radius-sm);
  font-size: 14px;
  font-weight: 600;
  letter-spacing: 0.04em;
  border: 1px solid transparent;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
  transition: transform 0.12s ease-out;

  .qrow:hover & {
    transform: scale(1.04);
  }

  &.ok {
    background: color-mix(in srgb, var(--success) 12%, transparent);
    color: var(--success);
    border-color: color-mix(in srgb, var(--success) 28%, transparent);
  }
  &.miss {
    background: color-mix(in srgb, var(--danger) 10%, transparent);
    color: var(--danger);
    border-color: color-mix(in srgb, var(--danger) 30%, transparent);
  }
  &.subj {
    background: color-mix(in srgb, var(--warning) 12%, transparent);
    color: var(--warning);
    border-color: color-mix(in srgb, var(--warning) 28%, transparent);
  }
}

/* 删除按钮(hover 浮现) — grid 已去除独立列,改为右侧 absolute 浮起 */
.qr-del {
  position: absolute;
  right: 18px;
  top: 50%;
  transform: translateY(-50%) scale(0.8);
  width: 28px;
  height: 28px;
  background: transparent;
  border: 0;
  color: var(--ink-faint);
  font-size: 20px;
  line-height: 1;
  cursor: pointer;
  border-radius: 50%;
  font-family: inherit;
  opacity: 0;
  transition:
    opacity 0.15s ease-out,
    transform 0.15s ease-out,
    background 0.12s,
    color 0.12s;
  display: inline-flex;
  align-items: center;
  justify-content: center;

  .qrow:hover & {
    opacity: 1;
    transform: translateY(-50%) scale(1);
  }

  &:hover {
    background: color-mix(in srgb, var(--danger) 12%, transparent);
    color: var(--danger);
  }
}

/* ============================================================
 * Drawer 表单
 * ============================================================ */
.dr-form {
  padding: 0 24px;
}
.dr-section {
  padding: 4px 0;
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.field {
  display: flex;
  flex-direction: column;
  gap: 6px;

  /* drawer 字段标题中文「部分 / 题型 / 题干 / 选项与正确答案 / 启用」— 13px sans, 不 mono, 不 uppercase */
  label {
    font-family: inherit;
    font-size: 13px;
    color: var(--ink-muted);
    font-weight: 500;
    letter-spacing: 0.02em;
  }

  &.row-inline {
    flex-direction: row;
    align-items: center;
    gap: 10px;
    label {
      margin: 0;
    }
  }
}
.field-score .el-input-number {
  width: 180px;
}
.dr-hint {
  font-size: 13px;
  color: var(--ink-muted);
  line-height: 1.55;
  margin: 0 0 6px;

  &.inline {
    margin: 0;
  }
}
/* 中文 warning「⚠ 还没设正确答案...」— 13px sans, ⚠ 用 mono inline */
.dr-warn {
  font-size: 13px;
  padding: 9px 12px;
  background: color-mix(in srgb, var(--warning) 8%, transparent);
  border-left: 2px solid var(--warning);
  color: var(--warning);
  border-radius: 0 var(--radius-sm) var(--radius-sm) 0;

  .mono {
    margin-right: 4px;
  }
  letter-spacing: 0.04em;
  margin-top: 12px;
}
.dr-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding: 0 24px 4px;
}

/* 选项行 */
.opt-row {
  display: grid;
  grid-template-columns: 32px 1fr 100px;
  gap: 10px;
  align-items: center;
  margin-bottom: 8px;
}
.opt-key {
  width: 28px;
  height: 32px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  font-size: 13px;
  font-weight: 600;
  color: var(--ink-strong);
}

/* "标记为正确"按钮 — 用 success 浅色,语义清晰但低饱和 */
/* 中文「标记为正确」/「✓ 正确」— 13px sans */
.opt-pick {
  height: 34px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  cursor: pointer;
  font-family: inherit;
  font-size: 13px;
  font-weight: 500;
  color: var(--ink-muted);
  transition: all 0.15s ease-out;

  &:hover {
    border-color: var(--brand-600);
    color: var(--brand-600);
  }
  &.active {
    background: color-mix(in srgb, var(--success) 14%, transparent);
    border-color: var(--success);
    color: var(--success);
    font-weight: 600;
  }
}

/* 填空题:空 N 参考答案行(索引徽章复用 .opt-key)+ 删除/新增按钮 */
.blank-row {
  display: grid;
  grid-template-columns: 32px 1fr 32px;
  gap: 10px;
  align-items: center;
  margin-bottom: 8px;
}
.blank-del {
  width: 32px;
  height: 32px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: transparent;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  color: var(--ink-faint);
  font-size: 18px;
  line-height: 1;
  cursor: pointer;
  transition: all 0.12s ease-out;

  &:hover:not(:disabled) {
    border-color: var(--danger);
    color: var(--danger);
    background: color-mix(in srgb, var(--danger) 8%, transparent);
  }
  &:disabled {
    opacity: 0.35;
    cursor: not-allowed;
  }
}
/* 中文「+ 加一空」— 13px sans, 虚线边框呼应"可继续添加"语义 */
.blank-add {
  height: 32px;
  padding: 0 12px;
  background: transparent;
  border: 1px dashed var(--line);
  border-radius: var(--radius-sm);
  font-family: inherit;
  font-size: 13px;
  font-weight: 500;
  color: var(--ink-muted);
  cursor: pointer;
  margin-top: 2px;
  transition: all 0.12s ease-out;

  .mono {
    margin-right: 4px;
    color: var(--brand-600);
    font-weight: 600;
  }
  &:hover {
    border-color: var(--brand-600);
    color: var(--brand-600);
  }
}

/* 主观题评分点:清晰的单行编辑 + 分值核对，不把每个评分点做成卡片 */
.rubric-field {
  gap: 8px;
  .dr-hint {
    font-size: 14px;
  }
}
.rubric-row {
  display: grid;
  grid-template-columns: 84px minmax(0, 1fr) 132px 32px;
  gap: 10px;
  align-items: center;
}
.rubric-index {
  color: var(--ink-muted);
  font-size: 14px;
  font-weight: 600;
}
.rubric-row :deep(.el-input__inner),
.rubric-row :deep(.el-input-number__decrease),
.rubric-row :deep(.el-input-number__increase) {
  font-size: 14px;
}
.rubric-remove {
  width: 32px;
  height: 32px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--ink-muted);
  cursor: pointer;
  font-size: 18px;
  line-height: 1;

  &:hover:not(:disabled) {
    border-color: var(--danger);
    color: var(--danger);
    background: color-mix(in srgb, var(--danger) 8%, transparent);
  }
  &:disabled {
    cursor: not-allowed;
    opacity: 0.4;
  }
}
.rubric-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 16px;
  padding: 10px 12px;
  border: 1px solid color-mix(in srgb, var(--warning) 28%, var(--line));
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--warning) 6%, transparent);
  color: var(--ink-body);
  font-size: 14px;
  line-height: 1.5;

  strong {
    color: var(--ink-strong);
    font-family: var(--font-mono);
  }
  .rubric-status {
    color: var(--warning);
    font-weight: 600;
  }
  &.matched {
    border-color: color-mix(in srgb, var(--success) 28%, var(--line));
    background: color-mix(in srgb, var(--success) 6%, transparent);
    .rubric-status {
      color: var(--success);
    }
  }
}
.rubric-add {
  align-self: flex-start;
  min-height: 32px;
  padding: 0 12px;
  border: 1px dashed var(--line);
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--ink-body);
  cursor: pointer;
  font-family: inherit;
  font-size: 14px;
  font-weight: 500;

  &:hover {
    border-color: var(--brand-600);
    color: var(--brand-600);
  }
}

@media (max-width: 560px) {
  .rubric-row {
    grid-template-columns: minmax(0, 1fr) 104px 32px;
  }
  .rubric-index {
    grid-column: 1 / -1;
  }
}

/* 图片预览 */
.img-preview-block {
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  overflow: hidden;
  background: var(--surface-base);
  margin-bottom: 12px;
}
.img-preview {
  display: block;
  max-width: 100%;
  max-height: 400px;
  margin: 0 auto;
}
.img-meta {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 10px 14px;
  background: var(--surface-panel);
  border-top: 1px solid var(--line);

  code {
    font-size: 11px;
    color: var(--ink-faint);
  }
}
.upload-block {
  padding: 8px 0 0;
}
.upload-input {
  display: block;
  font-size: 12.5px;
  color: var(--ink-muted);
  font-family: inherit;
  margin-bottom: 6px;
}

/* ============================================================
 * v4 分组管理 drawer (smg-*) — 重做, 卡片型行 + el-switch 启停 + 顶部 3 cell stats
 *
 * 设计语言:
 *   - 顶部自定义 header (紧凑标题 + 关闭按钮, 无竖条无 eyebrow)
 *   - 顶部 3 cell stats (中性 surface-panel, ink-strong 数字)
 *   - 新建区:44px 输入 + brand 实心按钮(主操作权重最高)
 *   - 列表:每行一张 卡片(8px gap, 1px border, hover 升 brand 边 + 微阴影)
 *   - 拖柄占位(⋮⋮)+ 行号 mono + 大标签 sans + 元数据 stack
 *   - 启停用 el-switch 而不是 ◉/○ 字符(更直观, 一眼看出状态)
 *   - 操作 icon 30×30, 排序按钮 hover 才出
 * ============================================================ */

.smg-drawer {
  /* 让自定义 header 接管 */
  :deep(.el-drawer__body) {
    padding: 0;
  }
}

.smg {
  display: flex;
  flex-direction: column;
  height: 100%;
  background: var(--surface-base);
}

/* 自定义 header — 紧凑标题 + 关闭按钮 */
.smg-head {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 22px 28px 18px;
  background: var(--surface-panel);
  border-bottom: 1px solid var(--line);
  position: relative;
}
.smg-head-text {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.smg-head-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}
.smg-head-title {
  font-size: 18px;
  font-weight: 600;
  color: var(--ink-strong);
  letter-spacing: -0.01em;
  margin: 0;
}
.smg-close {
  width: 32px;
  height: 32px;
  background: transparent;
  border: 1px solid transparent;
  border-radius: var(--radius-sm);
  font-size: 22px;
  line-height: 1;
  color: var(--ink-faint);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  transition: all 0.12s;
  &:hover {
    border-color: var(--line);
    color: var(--danger);
    background: color-mix(in srgb, var(--danger) 6%, transparent);
  }
}

/* body 区滚动容器 */
.smg > :not(.smg-head) {
  /* nothing — 下面 stat / add / list 独立 padding */
}
.smg-stats,
.smg-add,
.smg-list,
.smg-empty {
  margin: 0 28px;
}
.smg-stats {
  margin-top: 22px;
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  padding: 16px 18px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  position: relative;

  /* 列分隔线 — 中性 hairline */
  > .smg-stat:not(:last-child) {
    border-right: 1px solid var(--line);
  }
}
.smg-stat {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
}
.smg-stat-num {
  font-size: 22px;
  font-weight: 600;
  color: var(--ink-strong);
  letter-spacing: -0.02em;
  line-height: 1;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}
.smg-stat-label {
  font-size: 12.5px;
  color: var(--ink-muted);
  font-weight: 500;
}

/* 新建分组 — 大输入 + brand 实心按钮 */
.smg-add {
  margin-top: 18px;
  display: flex;
  gap: 10px;
}
.smg-add-input {
  flex: 1;
  height: 44px;
  padding: 0 14px;
  font-family: inherit;
  font-size: 15px;
  letter-spacing: -0.005em;
  color: var(--ink-strong);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-panel);
  outline: none;
  transition:
    border-color 0.15s ease-out,
    box-shadow 0.15s ease-out;

  &::placeholder {
    color: var(--ink-faint);
  }
  &:focus {
    border-color: var(--brand-600);
    box-shadow: 0 0 0 3px color-mix(in srgb, var(--brand-600) 15%, transparent);
  }
}
.smg-add-btn {
  height: 44px;
  padding: 0 22px;
  background: var(--brand-600);
  border: 0;
  color: var(--surface-base);
  font-family: inherit;
  font-size: 14px;
  font-weight: 500;
  letter-spacing: 0.02em;
  cursor: pointer;
  border-radius: var(--radius-sm);
  display: inline-flex;
  align-items: center;
  gap: 6px;
  transition: background 0.12s;
  white-space: nowrap;

  .mono {
    font-size: 16px;
    font-weight: 600;
  }

  &:hover:not(:disabled) {
    background: color-mix(in srgb, var(--brand-600) 88%, black);
  }
  &:disabled {
    background: var(--ink-300, #c8ccd4);
    cursor: not-allowed;
  }
}

/* 列表 — 卡片型, 行间 gap */
.smg-list {
  margin-top: 22px;
  margin-bottom: 28px;
  list-style: none;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.smg-row {
  display: grid;
  grid-template-columns: auto 1fr auto;
  align-items: center;
  gap: 16px;
  padding: 14px 18px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  transition:
    border-color 0.12s ease-out,
    box-shadow 0.12s ease-out,
    background 0.12s;

  &:hover {
    border-color: color-mix(in srgb, var(--brand-600) 32%, transparent);
    box-shadow: var(--shadow-1);

    .smg-handle {
      color: var(--brand-600);
    }
    .smg-order {
      opacity: 1;
    }
  }
  &.inactive {
    background: color-mix(in srgb, var(--ink-faint) 5%, transparent);
    .smg-label {
      color: var(--ink-muted);
    }
    .smg-meta {
      opacity: 0.7;
    }
  }
  &.editing {
    border-color: var(--brand-600);
    box-shadow: 0 0 0 3px color-mix(in srgb, var(--brand-600) 15%, transparent);
  }
}

.smg-lead {
  display: flex;
  align-items: center;
  gap: 8px;
}
.smg-handle {
  font-size: 16px;
  color: var(--ink-300, #c8ccd4);
  cursor: grab;
  font-family: var(--font-mono);
  user-select: none;
  letter-spacing: -3px;
  padding: 0 2px;
  transition: color 0.12s;
  line-height: 1;

  &:active {
    cursor: grabbing;
  }
}
.smg-no {
  font-size: 16px;
  color: var(--ink-faint);
  letter-spacing: -0.015em;
  font-weight: 500;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
  line-height: 1;
  min-width: 24px;
}

.smg-main {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}
.smg-label {
  font-size: 16px;
  font-weight: 500;
  color: var(--ink-strong);
  letter-spacing: -0.005em;
  line-height: 1.3;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.smg-meta {
  font-size: 12.5px;
  color: var(--ink-muted);

  b.mono {
    font-size: 13.5px;
    font-weight: 600;
    color: var(--ink-strong);
    font-feature-settings:
      "tnum" 1,
      "lnum" 1;
    margin-right: 2px;
  }
}
.smg-flag {
  margin-left: 10px;
  padding: 2px 8px;
  font-size: 11.5px;
  background: color-mix(in srgb, var(--ink-faint) 14%, transparent);
  color: var(--ink-muted);
  border-radius: var(--radius-sm);
  font-weight: 500;
}

/* 操作区 */
.smg-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}
/* 试卷管理行操作比分组多(复制链接/复制整卷/设默认), 允许折行避免撑破 600px drawer */
.smg-actions.paper-actions {
  flex-wrap: wrap;
  justify-content: flex-end;
  row-gap: 6px;
}
.smg-order {
  display: flex;
  gap: 2px;
  opacity: 0;
  transition: opacity 0.15s ease-out;
}
.smg-tiny {
  width: 24px;
  height: 24px;
  background: transparent;
  border: 0;
  font-family: var(--font-mono);
  font-size: 13px;
  color: var(--ink-faint);
  cursor: pointer;
  border-radius: 4px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  transition: all 0.12s;
  line-height: 1;

  &:hover:not(:disabled) {
    background: color-mix(in srgb, var(--brand-600) 10%, transparent);
    color: var(--brand-600);
  }
  &:disabled {
    opacity: 0.3;
    cursor: not-allowed;
  }
}
/* el-switch 颜色对齐 brand */
.smg-switch {
  --el-switch-on-color: var(--brand-600);
}
.smg-icon {
  width: 30px;
  height: 30px;
  border: 1px solid var(--line);
  background: var(--surface-panel);
  color: var(--ink-muted);
  border-radius: var(--radius-sm);
  cursor: pointer;
  font-family: var(--font-mono);
  font-size: 14px;
  line-height: 1;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  transition:
    border-color 0.12s,
    color 0.12s,
    background 0.12s;

  &:hover:not(:disabled) {
    border-color: var(--brand-600);
    color: var(--brand-600);
  }
  &:disabled {
    opacity: 0.32;
    cursor: not-allowed;
  }
  &.danger:hover:not(:disabled) {
    border-color: var(--danger);
    color: var(--danger);
    background: color-mix(in srgb, var(--danger) 6%, transparent);
  }
}

/* 行内编辑 */
.smg-edit-input {
  width: 100%;
  height: 38px;
  padding: 0 12px;
  font-family: inherit;
  font-size: 15.5px;
  letter-spacing: -0.005em;
  color: var(--ink-strong);
  border: 1px solid var(--brand-600);
  border-radius: var(--radius-sm);
  background: var(--surface-panel);
  outline: none;
}
.smg-edit-actions {
  display: flex;
  gap: 8px;
  margin-top: 8px;
}
/* 员工考试策略面板 — .smg-row 是 3 列 grid,面板整行铺满另起一行 */
.pol-panel {
  grid-column: 1 / -1;
  display: flex;
  flex-direction: column;
  gap: 12px;
  margin-top: 4px;
  padding: 14px 16px;
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);

  :deep(.el-select__wrapper),
  :deep(.el-input__wrapper) {
    border-radius: var(--radius-sm);
  }
}
.pol-field {
  display: flex;
  flex-direction: column;
  gap: 5px;
}
.pol-label {
  font-family: var(--font-sans);
  font-size: 13.5px;
  font-weight: 500;
  color: var(--ink-strong);
}
.pol-control {
  width: 100%;
}
.pol-inline {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
}
.pol-inline-text {
  font-size: 13.5px;
  color: var(--ink-body);
}
.pol-number {
  width: 130px;
}
.pol-hint {
  margin: 0;
  font-size: 13px;
  line-height: 1.5;
  color: var(--ink-faint);
}
.pol-note {
  padding: 8px 10px;
  font-size: 13px;
  line-height: 1.5;
  color: var(--ink-muted);
  background: var(--surface-sunken);
  border-radius: var(--radius-sm);
}
.pol-actions {
  display: flex;
  gap: 8px;
  justify-content: flex-end;
}

.smg-mini {
  height: 30px;
  padding: 0 14px;
  border: 1px solid var(--line);
  background: var(--surface-panel);
  color: var(--ink-muted);
  border-radius: var(--radius-sm);
  cursor: pointer;
  font-family: inherit;
  font-size: 13px;
  font-weight: 500;
  transition: all 0.12s;

  &.primary {
    border-color: var(--brand-600);
    background: var(--brand-600);
    color: var(--surface-base);
    &:hover {
      background: color-mix(in srgb, var(--brand-600) 88%, black);
    }
  }
  &:not(.primary):hover {
    border-color: var(--ink-muted);
    color: var(--ink-strong);
  }
}

/* 空态 */
.smg-empty {
  margin-top: 28px;
  margin-bottom: 28px;
  padding: 80px 20px 64px;
  text-align: center;
  border: 1px dashed var(--line);
  border-radius: var(--radius-md);
  background: var(--surface-panel);

  .smg-empty-mark {
    font-size: 56px;
    color: var(--ink-300, #c8ccd4);
    line-height: 1;
    margin-bottom: 16px;
    letter-spacing: -0.02em;
  }
  .smg-empty-title {
    font-size: 17px;
    font-weight: 500;
    color: var(--ink-strong);
    margin-bottom: 6px;
  }
  .smg-empty-sub {
    font-size: 13px;
    color: var(--ink-muted);
  }
}

/* ============================================================
 * 响应式
 *   - 1100px 以下: 双栏 → 单栏堆叠, sidebar 限高
 *   - 720px 以下: 主区 + drawer 紧凑
 * ============================================================ */
@media (max-width: 1100px) {
  .eq-console {
    grid-template-columns: 1fr;
    gap: 14px;
  }
  .eq-side {
    position: relative;
    top: auto;
    max-height: 520px;
  }

  .eq-mini-hero {
    grid-template-columns: repeat(2, 1fr);
  }
  .emh-block:nth-child(2n) {
    border-right: 0;
  }
  .emh-block:nth-child(-n + 2) {
    border-bottom: 1px solid var(--line);
  }
}

@media (max-width: 720px) {
  .eq-page {
    padding: 0 16px 48px;
  }
  .page-head {
    margin-left: -16px;
    margin-right: -16px;
    padding: 22px 16px 16px;
    h2 {
      font-size: 24px;
    }
  }

  .paper-switch {
    margin: 0 0 16px;
    padding-bottom: 12px;
  }
  .ps-name {
    max-width: 120px;
  }
  .ps-mgr {
    margin-left: 0;
  }

  .eq-main {
    padding: 22px 18px 24px;
  }
  .eq-head {
    grid-template-columns: 1fr;
    align-items: start;
    gap: 14px;
  }
  .eq-head-actions {
    width: 100%;
    justify-content: space-between;
  }
  .eq-head-name {
    font-size: 16px;
  }

  .emh-block {
    padding: 12px 14px 10px;
  }
  .emh-block .emh-num {
    font-size: 24px;
  }
  .emh-block .emh-num-text {
    font-size: 18px;
  }

  .qrow {
    grid-template-columns: 48px 1fr auto;
    gap: 14px;
    padding: 14px 48px 14px 16px;

    .qr-subline {
      display: none;
    } /* 手机端折掉次行 tags,主标更突出 */
    .qr-del {
      opacity: 1;
      transform: translateY(-50%) scale(1);
      right: 12px;
    }
  }
  .qr-no {
    font-size: 15px;
  }
  .qr-title {
    font-size: 14.5px;
  }

  /* drawer 在小屏紧凑 */
  .smg-stats,
  .smg-add,
  .smg-list,
  .smg-empty {
    margin: 0 16px;
  }
  .smg-head {
    padding: 18px 18px 16px;
  }
  .smg-row {
    padding: 12px 14px;
    gap: 12px;
  }
  .smg-actions {
    gap: 6px;
  }
  .smg-add-btn {
    padding: 0 16px;
  }

  .opt-row {
    grid-template-columns: 28px 1fr;
  }
  .opt-pick {
    grid-column: 1 / -1;
    height: 30px;
  }
  .blank-row {
    grid-template-columns: 28px 1fr 32px;
  }
}
</style>
