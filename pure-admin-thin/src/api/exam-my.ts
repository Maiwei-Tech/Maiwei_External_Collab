// 员工端「在线考试」API 封装 —— 门户 http(JWT),对接 /api/exam/my/*(设计 §7.1)。
//
// 与 src/api/exam.ts(候选人裸 axios + X-Exam-Token)完全独立:
// 员工身份认证走门户已登录的 JWT(http 拦截器自动带 Authorization),不需要也不生成
// 任何本地 session/token —— attempt 归属由后端 SQL 层 user_id=current_user.id 校验,
// 前端只需要拿到 attemptId(来自路由 params 或 start 响应)即可续答,无需本地持久化。
import { http } from "@/utils/http";

// ---------- 题面 / 答案(与候选人 QuestionForCandidate 同构,独立声明避免耦合) ----------

export interface MyQuestionView {
  id: number;
  section: string;
  section_no: number;
  type: "single_choice" | "subjective" | "multi_choice" | "fill_blank";
  title: string;
  options: { key: string; text: string }[] | null;
  title_image_url: string | null;
  score: number;
  blanks_count?: number;
}

export interface MySavedAnswer {
  answer_key: string | null;
  answer_text: string | null;
  answer_keys?: string[] | null;
  answer_blanks?: string[] | null;
}

// ---------- 指派派生状态(设计 §6.6,assignments.assignment_status 直出) ----------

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

export interface MyAssignment {
  assignment_id: number;
  batch_id: number;
  paper_id: number;
  paper_name: string;
  due_at: string | null;
  duration_minutes: number | null;
  total_score: number | null;
  pass_score: number | null;
  max_attempts: number | null;
  retake_interval_days: number | null;
  score_rule: "highest" | "latest" | null;
  anti_cheat_level: "strict" | "lenient" | "off" | null;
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

export interface MyAttemptSummary {
  attempt_id: number;
  assignment_id: number | null;
  paper_id: number;
  paper_name: string;
  attempt_no: number | null;
  started_at: string | null;
  submitted_at: string | null;
  duration_seconds: number | null;
  score_objective: number | null;
  score_subjective: number | null;
  score_total: number | null;
  status: "in_progress" | "submitted" | "graded";
}

export interface MyAssignmentDetail extends MyAssignment {
  attempts: MyAttemptSummary[];
}

// ---------- 开考 / 续答 ----------

export interface MyAttemptStartResp {
  attempt_id: number;
  assignment_id: number;
  attempt_no: number | null;
  deadline_at: string;
  duration_minutes: number;
  total_score: number;
  questions: MyQuestionView[];
  saved_answers: Record<number, MySavedAnswer>;
  section_labels?: Record<string, string>;
  cheating_count: number;
  is_cheating: boolean;
  cheating_threshold: number;
  anti_cheat_level: "strict" | "lenient" | "off";
  status: string;
}

export interface MyCheatEventResp {
  cheating_count: number;
  cheating_threshold: number;
  is_cheating: boolean;
  status: string;
}

export interface MyAnswerPayload {
  question_id: number;
  answer_key?: string | null;
  answer_text?: string | null;
  answer_keys?: string[] | null;
  answer_blanks?: string[] | null;
}

export interface MySubmitResp {
  score_objective: number;
  total_objective: number;
  score_subjective: number | null;
  total_subjective: number;
  has_subjective: boolean;
  status: string;
}

// ---------- 复盘 ----------

export interface MyRubricItem {
  criterion: string;
  points: number;
}

export interface MyReviewDetail {
  question_id: number;
  section: string;
  section_no: number;
  type: "single_choice" | "subjective" | "multi_choice" | "fill_blank";
  title: string;
  title_image_url: string | null;
  score: number; // 该题满分
  // 多选题「漏选得分」冻结值,仅 multi_choice 下发;null / 缺省 = 全对才给分
  miss_score?: number | null;
  your_answer_key: string | null;
  your_answer_text: string | null;
  your_answer_keys: string[] | null;
  your_answer_blanks: string[] | null;
  correct_answer_key_displayed: string | null;
  correct_keys_displayed: string[] | null;
  blanks: string[] | null; // 填空参考答案(快照)
  reference_answer: string | null;
  rubric_items: MyRubricItem[] | null;
  is_correct: boolean | null;
  rule_score: number | null;
  manual_score: number | null;
  reviewer_comment: string | null;
  ai_score: number | null;
  ai_feedback: string | null;
  ai_status: "pending" | "graded" | "failed" | null;
}

export interface MyReviewResp {
  attempt_id: number;
  assignment_id: number | null;
  attempt_no: number | null;
  paper_name: string;
  submitted_at: string | null;
  duration_seconds: number | null;
  score_objective: number | null;
  score_subjective: number | null;
  score_total: number | null;
  total_objective: number;
  total_subjective: number;
  status: "submitted" | "graded" | string;
  details: MyReviewDetail[];
  section_labels?: Record<string, string>;
  section_order?: string[];
}

export const examMyApi = {
  listAssignments(scope: "pending" | "history" | "all" = "all") {
    return http.request<MyAssignment[]>("get", "/api/exam/my/assignments", {
      params: { scope }
    });
  },
  getAssignment(assignmentId: number) {
    return http.request<MyAssignmentDetail>(
      "get",
      `/api/exam/my/assignments/${assignmentId}`
    );
  },
  startAssignment(assignmentId: number) {
    return http.request<MyAttemptStartResp>(
      "post",
      `/api/exam/my/assignments/${assignmentId}/start`
    );
  },
  listAttempts(params?: {
    paper_id?: number;
    assignment_id?: number;
    status?: string;
  }) {
    return http.request<MyAttemptSummary[]>("get", "/api/exam/my/attempts", {
      params
    });
  },
  getAttempt(attemptId: number) {
    return http.request<MyAttemptStartResp>(
      "get",
      `/api/exam/my/attempts/${attemptId}`
    );
  },
  saveAnswer(attemptId: number, payload: MyAnswerPayload) {
    return http.request<{ success: boolean }>(
      "post",
      `/api/exam/my/attempts/${attemptId}/answer`,
      { data: payload }
    );
  },
  reportCheating(attemptId: number) {
    return http.request<MyCheatEventResp>(
      "post",
      `/api/exam/my/attempts/${attemptId}/cheating-event`
    );
  },
  submit(attemptId: number) {
    return http.request<MySubmitResp>(
      "post",
      `/api/exam/my/attempts/${attemptId}/submit`
    );
  },
  review(attemptId: number) {
    return http.request<MyReviewResp>(
      "get",
      `/api/exam/my/attempts/${attemptId}/review`
    );
  }
};

/** 派生状态里视为"已到终态"的一组(镜像 backend employee_router._TERMINAL_STATUSES) */
export const TERMINAL_ASSIGNMENT_STATUSES: ReadonlySet<AssignmentStatus> =
  new Set(["passed", "completed", "failed_final", "expired", "canceled"]);

/**
 * 「最新一次答卷还没判出分」的一组状态 —— 9 态里只有这两个。
 *
 * 依据 backend `exam/assignments.py::assignment_status`:`in_progress` 分支在算出
 * effective_score 之后直接返回(那份卷还在考);`grading` 分支是 latest.status
 * === "submitted"(交了但没判完)。两者的 `effective_score` / `passed` 描述的都是
 * **上一次**答卷,**不是**眼下这次。
 *
 * 因此这组状态下:不得渲染通过/未通过结论,已有的分数必须显式标成「此前的」。
 * 其余 7 态(passed / completed / failed_final / failed_retryable / expired /
 * canceled / not_started)的 effective_score 就是当前结论,照常展示。
 */
export const UNGRADED_LATEST_ATTEMPT_STATUSES: ReadonlySet<AssignmentStatus> =
  new Set(["in_progress", "grading"]);
