// 组长 / 管理员「团队成绩」API 封装 —— 门户 http(JWT),对接 /api/exam/team/*。
//
// 与 src/api/exam-my.ts(owner-scoped,只看自己)完全独立:可见范围**全部由服务端**
// 从登录态现算(admin=全员 / 组长=本部门及子部门递归 / 其它人=空),这里的任何函数
// 都**不传** user_id / department_id —— 后端也没有这类参数,前端不存在越权面。
import { http } from "@/utils/http";
import type { AssignmentStatus, MyReviewResp } from "@/api/exam-my";

/** 服务端算出的可见范围。none = 不渲染「我的团队」页签。 */
export interface TeamScope {
  scope_kind: "all" | "group" | "none";
  scope_label: string;
  member_count: number;
}

export interface TeamPage<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  scope_kind: string;
}

/** 一条指派下的某一次答卷(下钻入口)。 */
export interface TeamAttemptRef {
  attempt_id: number;
  attempt_no: number | null;
  status: string;
  score_total: number | null;
  /** false ⇔ status === "in_progress":复盘端点必 400,**不得**给链接 */
  reviewable: boolean;
}

/**
 * 团队成员的一条指派。status / effective_score / passed 由后端
 * `assignments.assignment_status` 直出,前端**逐字展示,不重算任何结论**。
 * 组长对别人的考试没有操作权,故不下发 can_start / can_resume / blocked_reason。
 */
export interface TeamAssignmentRow {
  assignment_id: number;
  batch_id: number;
  user_id: number;
  user_name: string;
  paper_id: number;
  paper_name: string;
  due_at: string | null;
  duration_minutes: number | null;
  total_score: number | null;
  pass_score: number | null;
  max_attempts: number | null;
  score_rule: "highest" | "latest" | null;
  status: AssignmentStatus;
  attempts_used: number;
  attempts_remaining: number | null;
  effective_score: number | null;
  /**
   * effective_score 那一份答卷(由 score_rule 决定,**不是**「最新一份」)。
   * null = 还没有任何已判分答卷,此时用 `attempts` 让用户自己选。
   */
  effective_attempt_id: number | null;
  /** 该指派的全部答卷,按 attempt_no 升序;无答卷时为 []。 */
  attempts: TeamAttemptRef[];
  /** null = 未设及格线 或 尚无判分 —— **不可**渲染成「未通过」 */
  passed: boolean | null;
}

/**
 * `/assignments` 的分页响应:带 status 过滤时后端最多扫 `scan_limit` 条,
 * 撞顶则 `truncated=true`,结果只覆盖最近 `scanned` 条 —— 前端必须把这句话显示出来。
 */
export interface TeamAssignmentPage extends TeamPage<TeamAssignmentRow> {
  scanned: number;
  truncated: boolean;
  scan_limit: number;
}

/**
 * 认领的历史答卷(匿名链接考完后回填 user_id):没有指派、没有及格线、没有场次号,
 * 只有裸分数。`passed` 恒为 null,后端不编造,前端也不得拼出通过与否。
 */
export interface TeamClaimedAttemptRow {
  attempt_id: number;
  user_id: number;
  user_name: string;
  paper_id: number;
  paper_name: string;
  submitted_at: string | null;
  score_total: number | null;
  status: string;
  /** false ⇔ 仍在考试中:复盘端点必 400,前端只标注、不给链接(也不隐藏该行) */
  reviewable: boolean;
  no_assignment: true;
  pass_score: null;
  passed: null;
}

/** 与 MyReviewResp 同一个后端构造器(exam/review.py::build_attempt_review),多两个归属字段。 */
export type TeamReviewResp = MyReviewResp & {
  user_id: number;
  user_name: string;
};

export const examTeamApi = {
  scope() {
    return http.request<TeamScope>("get", "/api/exam/team/scope");
  },
  listAssignments(params?: {
    status?: string;
    page?: number;
    page_size?: number;
  }) {
    return http.request<TeamAssignmentPage>(
      "get",
      "/api/exam/team/assignments",
      { params }
    );
  },
  listClaimedAttempts(params?: { page?: number; page_size?: number }) {
    return http.request<TeamPage<TeamClaimedAttemptRow>>(
      "get",
      "/api/exam/team/claimed-attempts",
      { params }
    );
  },
  review(attemptId: number) {
    return http.request<TeamReviewResp>(
      "get",
      `/api/exam/team/attempts/${attemptId}/review`
    );
  }
};
