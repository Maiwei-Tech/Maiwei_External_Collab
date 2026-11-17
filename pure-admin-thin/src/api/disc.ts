import axios from "axios";

// DISC 测评 API 用裸 axios(同考试:不走门户 http 拦截器,避免登录态干扰 + 401 跳登录)
const BASE = ""; // 同源

export interface DiscGroupItem {
  zh: string;
  en: string;
}
export interface DiscGroup {
  no: number;
  items: DiscGroupItem[];
}

export interface DiscScores {
  D: number;
  I: number;
  S: number;
  C: number;
}

export interface DiscPick {
  most: number | null; // 组内位置 0..3;null=未选
  least: number | null;
}

export interface StartResp {
  attempt_id: number;
  token: string;
  groups: DiscGroup[];
  saved_answers: Record<number, DiscPick>; // { group_no: {most, least} }
  status: string;
}

export interface ResultResp {
  attempt_id: number;
  candidate_name: string;
  submitted_at: string | null;
  duration_seconds: number | null;
  scores: DiscScores;
  primary: "D" | "I" | "S" | "C" | null;
  secondary: "D" | "I" | "S" | "C" | null;
  status: string;
}

function authHeader(token: string) {
  return { headers: { "X-Disc-Token": token } };
}

export const discApi = {
  start(name: string, phone: string) {
    return axios
      .post<StartResp>(`${BASE}/api/disc/start`, { name, phone })
      .then(r => r.data);
  },
  resume(attemptId: number, token: string) {
    return axios
      .get<StartResp>(`${BASE}/api/disc/${attemptId}`, authHeader(token))
      .then(r => r.data);
  },
  saveAnswer(
    attemptId: number,
    token: string,
    payload: { group_no: number; most: number | null; least: number | null }
  ) {
    return axios
      .post(`${BASE}/api/disc/${attemptId}/answer`, payload, authHeader(token))
      .then(r => r.data);
  },
  submit(attemptId: number, token: string) {
    return axios
      .post<ResultResp>(
        `${BASE}/api/disc/${attemptId}/submit`,
        {},
        authHeader(token)
      )
      .then(r => r.data);
  },
  result(attemptId: number, token: string) {
    return axios
      .get<ResultResp>(
        `${BASE}/api/disc/${attemptId}/result`,
        authHeader(token)
      )
      .then(r => r.data);
  }
};

// localStorage 续答会话(浏览器关掉重开能续答)
const KEY = "maiwei.disc.session";
export interface DiscSession {
  attempt_id: number;
  token: string;
}
export function saveSession(s: DiscSession) {
  localStorage.setItem(KEY, JSON.stringify(s));
}
export function loadSession(): DiscSession | null {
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
