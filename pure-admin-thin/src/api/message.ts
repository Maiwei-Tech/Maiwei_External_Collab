import { http } from "@/utils/http";
import type { ShippingApprovalNotification } from "@/api/shipping";
import type { TodoNotification } from "@/api/todo";

// ========== 站内定向消息(独立于公告 Announcement) ==========
export interface Message {
  id: number;
  title: string;
  content: string;
  recipient_type: "all" | "dept" | "user";
  recipient_ids?: number[] | null;
  popup: boolean;
  push_feishu: boolean;
  is_active: boolean;
  publish_at?: string | null;
  sender_id?: number | null;
  feishu_pushed_at?: string | null;
  created_at?: string | null;
}

export interface MessageReadUser {
  user_id: number;
  username: string;
  full_name?: string | null;
  read_at?: string | null;
}
export interface MessageReads {
  message_id: number;
  total: number;
  read_count: number;
  unread_count: number;
  read: MessageReadUser[];
  unread: MessageReadUser[];
}

// 用户侧(铃铛 / 弹窗)
export interface MyMessage {
  id: number;
  title: string;
  content: string;
  popup: boolean;
  is_read: boolean;
  sender_name?: string | null;
  created_at?: string | null;
}

export interface AiGenerationNotification {
  job_id: number;
  title: string;
  /** 决定点通知跳哪个 tab:vnext →「套图直出 测试版」;老后端不带时按 legacy */
  engine?: "legacy" | "vnext";
  status: "succeeded" | "failed";
  outcome: "" | "full" | "partial";
  images_ok: number;
  images_total: number;
  error_message: string;
  finished_at?: string | null;
}

export interface NoticeSummary {
  todos: TodoNotification[];
  messages: MyMessage[];
  message_unread: number;
  popup_message?: MyMessage | null;
  shipping_notifications: ShippingApprovalNotification[];
  ai_generation_notifications: AiGenerationNotification[];
  ai_generation_unread: number;
  /** 其中「套图直出 测试版」的未读数;老后端不带时按 0 */
  ai_generation_unread_vnext?: number;
}

// 管理端:增删改查 + 已读详情 + 手动补推飞书
export const listMessages = () =>
  http.request<Message[]>("get", "/api/messages");
export const createMessage = (data: Partial<Message>) =>
  http.request<Message>("post", "/api/messages", { data });
export const updateMessage = (id: number, data: Partial<Message>) =>
  http.request<Message>("put", `/api/messages/${id}`, { data });
export const deleteMessage = (id: number) =>
  http.request<{ success: boolean }>("delete", `/api/messages/${id}`);
export const getMessageReads = (id: number) =>
  http.request<MessageReads>("get", `/api/messages/${id}/reads`);
export const pushMessageFeishu = (id: number) =>
  http.request<any>("post", `/api/messages/${id}/push-feishu`);

// 用户侧:未读列表 / 未读数 / 弹窗消息 / 标记已读
export const getMyMessages = () =>
  http.request<MyMessage[]>("get", "/api/me/messages");
export const getMyMessageUnreadCount = () =>
  http.request<{ count: number }>("get", "/api/me/messages/unread-count");
export const getMyPopupMessage = () =>
  http.request<MyMessage | null>("get", "/api/me/messages/popup");
export const getNoticeSummary = () =>
  http.request<NoticeSummary>("get", "/api/me/notice-summary");
export const markMessageRead = (id: number) =>
  http.request<{ success: boolean }>("post", `/api/me/messages/${id}/read`);
