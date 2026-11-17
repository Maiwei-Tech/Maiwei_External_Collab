import { http } from "@/utils/http";

/**
 * 通用「每账号私有配置」KV —— 仅本人可读写。
 * 后端:GET/PUT /api/portal/me/settings/{namespace}(value 为任意 JSON,后端不解释结构)。
 * 首个使用者:运营工具箱汇率配置(namespace = ops-toolbox.fx)。
 */
export function getUserSetting<T = unknown>(namespace: string) {
  return http.request<{ value: T | null }>(
    "get",
    `/api/portal/me/settings/${encodeURIComponent(namespace)}`
  );
}

export function putUserSetting<T = unknown>(namespace: string, value: T) {
  return http.request<{ value: T }>(
    "put",
    `/api/portal/me/settings/${encodeURIComponent(namespace)}`,
    { data: { value } }
  );
}
