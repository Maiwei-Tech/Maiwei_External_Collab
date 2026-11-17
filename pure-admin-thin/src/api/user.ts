import { http } from "@/utils/http";
import { formatToken } from "@/utils/auth";

export type UserResult = {
  success: boolean;
  data: {
    /** 头像 */
    avatar: string;
    /** 用户名 */
    username: string;
    /** 昵称 */
    nickname: string;
    /** 当前登录用户的角色 */
    roles: Array<string>;
    // 注:permissions 字段在 ACL 重构(2026-05)后删除
    /** `token` */
    accessToken: string;
    /** 用于调用刷新`accessToken`的接口时所需的`token` */
    refreshToken: string;
    /** `accessToken`的过期时间(后端回 token 自己的 exp,ISO UTC:'2026-09-01T03:35:32Z') */
    expires: Date;
  };
};

export type RefreshTokenResult = {
  success: boolean;
  data: {
    /** `token` */
    accessToken: string;
    /** 用于调用刷新`accessToken`的接口时所需的`token` */
    refreshToken: string;
    /** `accessToken`的过期时间(后端回 token 自己的 exp,ISO UTC:'2026-09-01T03:35:32Z') */
    expires: Date;
  };
};

/** 登录 */
export const getLogin = (data?: object) => {
  return http.request<UserResult>("post", "/api/login", { data });
};

/** 由登录态确认当前账号；不使用浏览器缓存的用户名判断草稿归属。 */
export const getCurrentUserInfo = () =>
  http.request<{ success: boolean; data: { username: string } }>(
    "get",
    "/api/userinfo"
  );

export type MyAvatarResult = {
  /** false = 没匹配到飞书账号 / 这个人没设头像 / 飞书接口失败,前端回退默认头像 */
  ok: boolean;
  /** 飞书头像 240×240 公网直链;ok=false 时为 null */
  url: string | null;
};

/** 当前登录用户的飞书头像直链(查谁只看 token,无参数) */
export const getMyFeishuAvatar = () => {
  return http.request<MyAvatarResult>("get", "/api/feishu/my-avatar");
};

/** 按门户 users.id 批量反查飞书头像 —— 管理员专用(后端挂 require_admin,上限 50 个) */
export const getFeishuAvatars = (userIds: number[], signal?: AbortSignal) => {
  return http.request<{ avatars: Record<string, string> }>(
    "post",
    "/api/feishu/avatars",
    { data: { userIds }, signal }
  );
};

/** 刷新`token` */
export const refreshTokenApi = (data?: {
  refreshToken?: string;
  accessToken?: string;
}) => {
  const headers = data?.accessToken
    ? { Authorization: formatToken(data.accessToken) }
    : undefined;
  return http.request<RefreshTokenResult>("post", "/api/refresh-token", {
    data: { refreshToken: data?.refreshToken },
    headers
  });
};
