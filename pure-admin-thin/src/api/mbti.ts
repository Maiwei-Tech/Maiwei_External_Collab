// MBTI 十六型测评 API。
//
// 作答链路(start 之后的 answer / submit / result)对**员工和候选人是同一套端点**,
// 统一凭 X-Mbti-Token,故用裸 axios(不走门户 http 拦截器,避免登录态干扰 + 401 跳登录)。
// 只有「开始」和「我的历史 / 团队分布 / HR 记录」分登录态,那几个走门户 http(JWT)。
import axios from "axios";
import { http } from "@/utils/http";

const BASE = ""; // 同源

/** 四个维度的键。字母顺序即「低位 → 高位」:IE = 低 I 高 E,SN = 低 S 高 N…… */
export type MbtiDim = "IE" | "SN" | "FT" | "JP";
export type MbtiLetter = "E" | "I" | "S" | "N" | "T" | "F" | "J" | "P";

export const MBTI_DIMS: MbtiDim[] = ["IE", "SN", "FT", "JP"];

export interface MbtiPole {
  zh: string;
  en: string;
}
export interface MbtiItem {
  no: number;
  left: MbtiPole;
  right: MbtiPole;
}

export interface MbtiStartResp {
  attempt_id: number;
  token: string;
  items: MbtiItem[];
  saved_answers: Record<number, number>; // { item_no: 1..5 }
  status: string;
}

export interface MbtiResult {
  attempt_id: number;
  candidate_name: string;
  submitted_at: string | null;
  duration_seconds: number | null;
  /** 官方原始分 8–40 */
  raw: Record<MbtiDim, number>;
  letters: Record<MbtiDim, MbtiLetter>;
  type_code: string | null;
  percentages: Record<MbtiLetter, number>;
  /** 接近阈值、重测可能翻字母的维度 */
  borderline: Record<MbtiDim, boolean>;
  status: string;
}

export interface MbtiAttemptBrief {
  attempt_id: number;
  type_code: string | null;
  submitted_at: string | null;
  duration_seconds: number | null;
  status: string;
}

export interface MbtiConfig {
  total_items: number;
  min_value: number;
  max_value: number;
  attribution: string;
}

export interface MbtiTeamMember {
  user_id: number;
  name: string;
}
export interface MbtiTeamTypeCell {
  type_code: string;
  count: number;
  members: MbtiTeamMember[];
}
export interface MbtiTeamDistribution {
  scope_kind: "all" | "group" | "none";
  scope_label: string;
  member_count: number;
  tested_count: number;
  types: MbtiTeamTypeCell[];
  untested: MbtiTeamMember[];
  attribution: string;
}

function authHeader(token: string) {
  return { headers: { "X-Mbti-Token": token } };
}

/** 作答链路 —— 员工与候选人共用 */
export const mbtiApi = {
  config() {
    return axios.get<MbtiConfig>(`${BASE}/api/mbti/config`).then(r => r.data);
  },
  /** 候选人公开入口 */
  start(name: string, phone: string) {
    return axios
      .post<MbtiStartResp>(`${BASE}/api/mbti/start`, { name, phone })
      .then(r => r.data);
  },
  resume(attemptId: number, token: string) {
    return axios
      .get<MbtiStartResp>(`${BASE}/api/mbti/${attemptId}`, authHeader(token))
      .then(r => r.data);
  },
  saveAnswer(attemptId: number, token: string, itemNo: number, value: number) {
    return axios
      .post(
        `${BASE}/api/mbti/${attemptId}/answer`,
        { item_no: itemNo, value },
        authHeader(token)
      )
      .then(r => r.data);
  },
  submit(attemptId: number, token: string) {
    return axios
      .post<MbtiResult>(
        `${BASE}/api/mbti/${attemptId}/submit`,
        {},
        authHeader(token)
      )
      .then(r => r.data);
  },
  result(attemptId: number, token: string) {
    return axios
      .get<MbtiResult>(
        `${BASE}/api/mbti/${attemptId}/result`,
        authHeader(token)
      )
      .then(r => r.data);
  }
};

/** 登录员工侧(门户 JWT) */
export const mbtiMyApi = {
  /** 开始或继续我的测评 —— 后端有未交卷的记录时直接把它连同 token 返回 */
  start() {
    return http.request<MbtiStartResp>("post", "/api/mbti/my/start");
  },
  listAttempts() {
    return http.request<MbtiAttemptBrief[]>("get", "/api/mbti/my/attempts");
  },
  /** 看自己某次的结果 —— owner-scoped,不需要 X-Mbti-Token */
  result(attemptId: number) {
    return http.request<MbtiResult>(
      "get",
      `/api/mbti/my/attempts/${attemptId}`
    );
  },
  teamDistribution() {
    return http.request<MbtiTeamDistribution>(
      "get",
      "/api/mbti/team/distribution"
    );
  }
};

// ---------- localStorage 续答会话(候选人用:关掉浏览器重开能续答)----------
// 员工不需要:`/api/mbti/my/start` 会把未交卷的那次连同 token 一起返回。
const KEY = "maiwei.mbti.session";
export interface MbtiSession {
  attempt_id: number;
  token: string;
}
export function saveSession(s: MbtiSession) {
  localStorage.setItem(KEY, JSON.stringify(s));
}
export function loadSession(): MbtiSession | null {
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
