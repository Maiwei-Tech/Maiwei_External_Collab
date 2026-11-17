import { http } from "@/utils/http";

/** 管理员「以员工视角查看(impersonation / act-as)」接口。 */

export interface ImpersonateResult {
  success: boolean;
  data: {
    accessToken: string;
    refreshToken: string;
    expires: string;
    avatar?: string;
    username?: string;
    nickname?: string;
    roles?: string[];
    target?: { id: number; name: string; username: string };
    actor?: { id: number; name: string };
  };
}

export interface ImpersonateStatus {
  success: boolean;
  data: { active: boolean; target_name?: string; actor_name?: string };
}

/** 开始以某员工视角(返回降级后的 token + 被查看员工 user-info) */
export const startImpersonation = (userId: number) =>
  http.request<ImpersonateResult>("post", "/api/impersonate/start", {
    data: { user_id: userId }
  });

/** 退出视角(重签真实管理员 token) */
export const stopImpersonation = () =>
  http.request<ImpersonateResult>("post", "/api/impersonate/stop");

/** 当前是否处于视角模式(刷新后据此渲染横幅) */
export const getImpersonationStatus = () =>
  http.request<ImpersonateStatus>("get", "/api/impersonate/status");

/** 员工列表(选人用,需 admin) */
export const listEmployees = () => http.request<any>("get", "/api/users");
