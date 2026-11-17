import axios from "axios";
import { http } from "@/utils/http";

// 考试 API 用裸 axios(不走门户的 http 拦截器,避免登录态干扰 + 401 跳登录)
const EXAM_BASE = ""; // 同源,空 base

export interface ExamRubricItem {
  criterion: string;
  points: number;
}

export interface ExamAiScoreItem {
  i: number;
  score: number;
  reason?: string;
}

export interface ExamAiDetail {
  items?: ExamAiScoreItem[];
  blanks?: ExamAiScoreItem[];
  overall?: string;
  outcome?: string;
  error?: string;
  attempts?: number;
  score?: number;
  reason?: string;
}

export interface ExamGradeEvent {
  id: number;
  answer_id: number;
  question_id: number;
  actor_id: number | null;
  source: "ai" | "manual";
  score: number | null;
  comment: string | null;
  detail: Record<string, unknown> | null;
  created_at: string;
}

export interface QuestionView {
  id: number;
  section: string;
  section_no: number;
  type: "single_choice" | "subjective" | "multi_choice" | "fill_blank";
  title: string;
  options: { key: string; text: string }[] | null;
  title_image_url: string | null;
  score: number;
  blanks_count?: number; // 填空题:渲染几个空
}

export interface StartResp {
  attempt_id: number;
  token: string;
  deadline_at: string;
  duration_minutes: number;
  total_score: number;
  questions: QuestionView[];
  saved_answers: Record<
    number,
    { answer_key: string | null; answer_text: string | null }
  >;
  // 题库分组 key → 中文 label 映射(替代前端 hardcode SECTION_LABEL)
  section_labels?: Record<string, string>;
  cheating_count?: number;
  is_cheating?: boolean;
  cheating_threshold?: number;
  status?: string;
}

export interface CheatEventResp {
  cheating_count: number;
  cheating_threshold: number;
  is_cheating: boolean;
  status: string;
}

export interface SubmitResp {
  score_objective: number;
  total_objective: number;
  score_subjective: number | null;
  total_subjective: number;
  has_subjective: boolean;
  status: string;
}

export interface ResultDetail {
  question_id: number;
  section: string;
  section_no: number;
  type: string;
  title: string;
  score: number;
  your_answer_key: string | null;
  your_answer_text: string | null;
  your_answer_keys: string[] | null;
  your_answer_blanks: string[] | null;
  correct_answer_key_displayed: string | null;
  correct_keys_displayed: string[] | null;
  is_correct: boolean | null;
  rule_score: number | null;
  manual_score: number | null;
  ai_score: number | null;
  ai_feedback: string | null;
  ai_status: string | null;
}

export interface ResultResp {
  attempt_id: number;
  candidate_name: string;
  submitted_at: string | null;
  duration_seconds: number | null;
  score_objective: number | null;
  score_subjective: number | null;
  score_total: number | null;
  total_objective: number;
  total_subjective: number;
  status: string;
  details: ResultDetail[];
  // 题库分组元数据 — 替代前端 hardcode SECTION_LABEL + order 数组
  section_labels?: Record<string, string>;
  section_order?: string[];
}

function authHeader(token: string) {
  return { headers: { "X-Exam-Token": token } };
}

export const examApi = {
  start(name: string, phone: string, code?: string) {
    return axios
      .post<StartResp>(`${EXAM_BASE}/api/exam/start`, { name, phone, code })
      .then(r => r.data);
  },
  paperInfo(code: string) {
    return axios
      .get(`${EXAM_BASE}/api/exam/paper/${encodeURIComponent(code)}`)
      .then(r => r.data);
  },
  config(code?: string) {
    return axios
      .get(`${EXAM_BASE}/api/exam/config`, { params: code ? { code } : {} })
      .then(r => r.data);
  },
  resume(attemptId: number, token: string) {
    return axios
      .get<StartResp>(`${EXAM_BASE}/api/exam/${attemptId}`, authHeader(token))
      .then(r => r.data);
  },
  saveAnswer(
    attemptId: number,
    token: string,
    payload: {
      question_id: number;
      answer_key?: string;
      answer_text?: string;
      answer_keys?: string[];
      answer_blanks?: string[];
    }
  ) {
    return axios
      .post(
        `${EXAM_BASE}/api/exam/${attemptId}/answer`,
        payload,
        authHeader(token)
      )
      .then(r => r.data);
  },
  submit(attemptId: number, token: string) {
    return axios
      .post<SubmitResp>(
        `${EXAM_BASE}/api/exam/${attemptId}/submit`,
        {},
        authHeader(token)
      )
      .then(r => r.data);
  },
  result(attemptId: number, token: string) {
    return axios
      .get<ResultResp>(
        `${EXAM_BASE}/api/exam/${attemptId}/result`,
        authHeader(token)
      )
      .then(r => r.data);
  },
  reportCheating(attemptId: number, token: string) {
    return axios
      .post<CheatEventResp>(
        `${EXAM_BASE}/api/exam/${attemptId}/cheating-event`,
        {},
        authHeader(token)
      )
      .then(r => r.data);
  }
};

// localStorage 持久化(浏览器关掉重开能续答)
const KEY = "maiwei.exam.session";
export interface ExamSession {
  attempt_id: number;
  token: string;
}
export function saveSession(s: ExamSession) {
  localStorage.setItem(KEY, JSON.stringify(s));
}
export function loadSession(): ExamSession | null {
  try {
    const raw = localStorage.getItem(KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}
export function clearSession() {
  localStorage.removeItem(KEY);
}

// ============ 题库分组(admin)============
// 走门户 http(带 Authorization + 滑动续期),跟其他 admin endpoint 一致。

export interface ExamSection {
  id: number;
  paper_id: number;
  key: string; // 后端自动生成的 s_<uuid> 或老 hardcode 的 verbal/logic/...
  label: string; // 中文展示名
  sort_order: number;
  active: boolean;
  question_count: number; // 该分组下 active 题目数(删除前置校验展示)
  total_question_count: number; // 该分组下全部 active + inactive 题目数(合并预览)
}

export interface ExamSectionMergeResult {
  section: ExamSection;
  moved_question_count: number;
  merged_rule_count: number;
}

export const adminSectionsApi = {
  list: (paperId: number) =>
    http.request<ExamSection[]>("get", "/api/exam-admin/sections", {
      params: { paper_id: paperId }
    }),
  create: (paperId: number, label: string, sort_order?: number) =>
    http.request<ExamSection>("post", "/api/exam-admin/sections", {
      params: { paper_id: paperId },
      data: { label, sort_order }
    }),
  update: (
    paperId: number,
    id: number,
    payload: { label?: string; sort_order?: number; active?: boolean }
  ) =>
    http.request<ExamSection>("put", `/api/exam-admin/sections/${id}`, {
      params: { paper_id: paperId },
      data: payload
    }),
  remove: (paperId: number, id: number) =>
    http.request<{ success: boolean }>(
      "delete",
      `/api/exam-admin/sections/${id}`,
      {
        params: { paper_id: paperId }
      }
    ),
  reorder: (paperId: number, ids: number[]) =>
    http.request<ExamSection[]>("post", "/api/exam-admin/sections/reorder", {
      params: { paper_id: paperId },
      data: { ids }
    }),
  merge: (paperId: number, payload: { section_ids: number[]; label: string }) =>
    http.request<ExamSectionMergeResult>(
      "post",
      "/api/exam-admin/sections/merge",
      {
        params: { paper_id: paperId },
        data: payload
      }
    )
};

// ============ 试卷(admin)============

export type PaperAudience = "interview" | "employee" | "both";
export type PaperScoreRule = "highest" | "latest";
export type PaperAntiCheatLevel = "strict" | "lenient" | "off";

export interface ExamPaper {
  id: number;
  name: string;
  code: string;
  duration_minutes: number;
  total_score: number;
  per_section_count: Record<string, number>;
  active: boolean;
  is_default: boolean;
  sort_order: number;
  question_count: number;
  attempt_count: number;
  // ---- 员工考试策略(设计 §5.1)---- 面试卷只用 audience,其余字段仅员工卷生效
  audience: PaperAudience;
  pass_score: number | null; // null = 只记分不判通过
  max_attempts: number; // 0 = 不限次数
  retake_interval_days: number; // 0 = 无间隔
  score_rule: PaperScoreRule;
  anti_cheat_level: PaperAntiCheatLevel;
}

export const papersApi = {
  list: () => http.request<ExamPaper[]>("get", "/api/exam-admin/papers"),
  create: (name: string) =>
    http.request<ExamPaper>("post", "/api/exam-admin/papers", {
      data: { name }
    }),
  update: (
    id: number,
    payload: Partial<
      Omit<ExamPaper, "id" | "code" | "question_count" | "attempt_count">
    >
  ) =>
    http.request<ExamPaper>("put", `/api/exam-admin/papers/${id}`, {
      data: payload
    }),
  remove: (id: number) =>
    http.request<{ success: boolean }>(
      "delete",
      `/api/exam-admin/papers/${id}`
    ),
  duplicate: (id: number) =>
    http.request<ExamPaper>("post", `/api/exam-admin/papers/${id}/duplicate`)
};

// ============ 考试记录(admin)============

export interface AiGradeResp {
  queued: number;
  already_pending: number;
  status: string;
}

export const attemptsApi = {
  aiGrade: (aid: number) =>
    http.request<AiGradeResp>(
      "post",
      `/api/exam-admin/attempts/${aid}/ai-grade`
    )
};

// ============ 员工指派(admin)============
// 契约 = backend/exam/admin_router.py 的 6 个指派端点 + schemas.py。
// 派生状态 9 态见设计 §6.6;聚合口径见 §6.7(passed_count/pass_rate 可为 null,
// 前端不得伪造 0%)。

/** 个人指派派生状态(设计 §6.6)—— 后端现算,前端只渲染,不复制资格判断。 */
export type AssignmentStatus =
  | "canceled"
  | "in_progress"
  | "grading"
  | "passed"
  | "failed_retryable"
  | "failed_final"
  | "expired"
  | "completed"
  | "not_started";

export interface AssignmentBatchMetrics {
  applicable_count: number;
  started_count: number;
  submitted_count: number;
  graded_count: number;
  /** null = 该批次未设及格线(不是 0 人) */
  passed_count: number | null;
  failed_count: number | null;
  not_started_count: number;
  overdue_count: number;
  /** null = 应考人数为 0 */
  completion_rate: number | null;
  /** null = 未设及格线 或 尚无已判分答卷 —— 靠 passed_count 是否为 null 区分 */
  pass_rate: number | null;
}

export interface AssignmentBatchListItem {
  id: number;
  paper_id: number;
  paper_name: string;
  due_at: string | null;
  status: string; // active | canceled
  created_at: string | null;
  assigned_by: number | null;
  /** 建批次时冻结的目标摘要(当初选中的员工 / 部门名),"" = 快照里没有目标 */
  target_summary: string;
  metrics: AssignmentBatchMetrics;
}

export interface AssignmentRosterItem {
  assignment_id: number;
  user_id: number;
  user_name: string;
  canceled: boolean;
  status: AssignmentStatus;
  can_start: boolean;
  can_resume: boolean;
  blocked_reason: string | null;
  next_attempt_at: string | null;
  attempts_used: number;
  attempts_remaining: number | null;
  effective_score: number | null;
  passed: boolean | null;
}

export interface AssignmentBatchDetail extends AssignmentBatchListItem {
  roster: AssignmentRosterItem[];
}

export interface AssignmentBatchCreateOut {
  id: number;
  paper_id: number;
  due_at: string | null;
  status: string;
  /** 后端展开后实际写入的应考人数 —— 唯一权威来源,前端不自行展开部门 */
  applicable_count: number;
  /** 显式员工与部门展开重叠、被去重掉的人数 */
  overlap_deduped_count: number;
}

/** 同卷未完成的一名员工 —— 状态是后端派生态,与批次名单同口径 */
export interface AssignmentUnfinishedUser {
  user_id: number;
  user_name: string;
  assignment_id: number;
  batch_id: number;
  status: AssignmentStatus;
  /** 该员工现有指派所属批次的截止时间 */
  due_at: string | null;
}

/** 新建指派提交前的只读预演结果(POST /assignment-batches/preview) */
export interface AssignmentBatchPreview {
  paper_id: number;
  paper_name: string;
  /** 后端展开部门后的应考人数 —— 与提交后 create 返回的同口径;0 是合法结果,不是错误 */
  applicable_count: number;
  /** 显式员工与部门展开重叠、被去重掉的人数 */
  overlap_deduped_count: number;
  /** 已有未完成同卷指派的人数(完整值,不受明细上限影响) */
  unfinished_same_paper_count: number;
  /** 明细,后端最多回前 20 人 */
  unfinished_same_paper: AssignmentUnfinishedUser[];
}

export interface AssignablePaperOption {
  id: number;
  name: string;
  audience: PaperAudience;
}

export interface EmployeeOption {
  id: number;
  full_name: string;
  username: string;
}

export interface DepartmentOption {
  id: number;
  name: string;
  parent_id: number | null;
}

export interface AssignmentOptions {
  papers: AssignablePaperOption[];
  employees: EmployeeOption[];
  departments: DepartmentOption[];
}

export const assignmentsApi = {
  options: () =>
    http.request<AssignmentOptions>(
      "get",
      "/api/exam-admin/assignment-options"
    ),
  listBatches: (params?: {
    paper_id?: number;
    status?: string;
    date_from?: string;
    date_to?: string;
  }) =>
    http.request<AssignmentBatchListItem[]>(
      "get",
      "/api/exam-admin/assignment-batches",
      { params }
    ),
  getBatch: (
    batchId: number,
    params?: { status?: string; department_id?: number; keyword?: string }
  ) =>
    http.request<AssignmentBatchDetail>(
      "get",
      `/api/exam-admin/assignment-batches/${batchId}`,
      { params }
    ),
  createBatch: (data: {
    paper_id: number;
    user_ids: number[];
    department_ids: number[];
    due_at: string | null;
  }) =>
    http.request<AssignmentBatchCreateOut>(
      "post",
      "/api/exam-admin/assignment-batches",
      { data }
    ),
  /** 只读预演:body 与 createBatch 一致,后端不写任何行,回展开人数/去重数/同卷未完成 */
  previewBatch: (data: {
    paper_id: number;
    user_ids: number[];
    department_ids: number[];
    due_at: string | null;
  }) =>
    http.request<AssignmentBatchPreview>(
      "post",
      "/api/exam-admin/assignment-batches/preview",
      { data }
    ),
  cancelBatch: (batchId: number) =>
    http.request<AssignmentBatchListItem>(
      "post",
      `/api/exam-admin/assignment-batches/${batchId}/cancel`
    ),
  cancelAssignment: (assignmentId: number) =>
    http.request<{
      success: boolean;
      assignment_id: number;
      canceled_at: string | null;
    }>("post", `/api/exam-admin/assignments/${assignmentId}/cancel`)
};
