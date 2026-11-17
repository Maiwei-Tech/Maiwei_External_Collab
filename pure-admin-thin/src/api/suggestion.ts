import { http } from "@/utils/http";

export type SuggestionStatus = "待处理" | "已查看" | "已采纳" | "已关闭";

/** 附件元数据。后端刻意不返回 filename / 上传人 —— 原始文件名里可能带人名或
 *  能和访问日志对表的秒级时间戳,加字段就破坏了本模块的匿名不变量。 */
export interface SuggestionAttachment {
  id: number;
  width: number;
  height: number;
  size: number;
}

export interface Suggestion {
  id: number;
  category: string | null;
  content: string;
  status: SuggestionStatus;
  upvotes: number;
  admin_reply: string | null;
  replied_at: string | null;
  created_at: string;
  attachments: SuggestionAttachment[];
}

/** 公开看板:全体登录员工可见,返回最新 N 条 */
export const listSuggestions = () =>
  http.request<Suggestion[]>("get", "/api/suggestions");

/** 匿名提交。后端刻意不记录提交人身份 */
export const createSuggestion = (data: {
  content: string;
  category?: string | null;
}) => http.request<Suggestion>("post", "/api/suggestions", { data });

/** 匿名提交(带图)。一次 multipart 把正文和图一起送走 —— 图不能走单独的上传端点:
 *  访问日志只对 `POST /api/suggestions*` 抹 user=,两步上传会在日志里留下
 *  「谁在几秒前传了图」,库里再干净也能对上表。 */
export const submitSuggestion = (
  data: { content: string; category?: string | null },
  files: File[]
) => {
  const body = new FormData();
  body.append("payload", JSON.stringify(data));
  files.forEach(f => body.append("files", f));
  return http.request<Suggestion>("post", "/api/suggestions/submit", {
    data: body,
    headers: { "Content-Type": "multipart/form-data" },
    timeout: 120000
  });
};

/** 回读附件。端点要 JWT,所以不能直接 `<img src>`,必须取 blob 再 createObjectURL */
export const fetchSuggestionImage = (
  sid: number,
  aid: number,
  size: "thumb" | "full"
) =>
  http.request<Blob>(
    "get",
    `/api/suggestions/${sid}/attachments/${aid}?size=${size}`,
    { responseType: "blob" }
  );

/** 点赞 +1(不记录投票人;前端 localStorage 软去重) */
export const upvoteSuggestion = (id: number) =>
  http.request<Suggestion>("post", `/api/suggestions/${id}/upvote`);

/** 管理员:改状态 / 写公开回复 */
export const adminUpdateSuggestion = (
  id: number,
  data: { status?: SuggestionStatus; admin_reply?: string | null }
) => http.request<Suggestion>("patch", `/api/suggestions/${id}`, { data });

/** 管理员:删除(清理垃圾/滥用) */
export const adminDeleteSuggestion = (id: number) =>
  http.request<{ success: boolean }>("delete", `/api/suggestions/${id}`);
