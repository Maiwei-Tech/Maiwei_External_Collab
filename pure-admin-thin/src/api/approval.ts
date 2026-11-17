import { http } from "@/utils/http";
import type {
  ApprovalDraft,
  ApprovalInstanceDetail,
  ApprovalInstanceSummary,
  ApprovalTemplateSummary
} from "@/views/approval/types";

export interface ApprovalGroup {
  id: number;
  name: string;
  sortOrder: number;
  isActive: boolean;
}

export const listApprovalGroups = () =>
  http.request<{ items: ApprovalGroup[] }>("get", "/api/approval/groups");

export const createApprovalGroup = (data: {
  name: string;
  sortOrder?: number;
  isActive?: boolean;
}) => http.request<{ id: number }>("post", "/api/approval/groups", { data });

export const updateApprovalGroup = (
  id: number,
  data: { name: string; sortOrder?: number; isActive?: boolean }
) =>
  http.request<{ ok: boolean }>("patch", `/api/approval/groups/${id}`, {
    data
  });

export const listApprovalTemplates = (params?: { status?: string }) =>
  http.request<{ items: ApprovalTemplateSummary[] }>(
    "get",
    "/api/approval/templates",
    { params }
  );

export const createApprovalTemplate = (data: {
  name: string;
  groupId?: number | null;
  icon?: string;
  description?: string;
}) => http.request<{ id: number }>("post", "/api/approval/templates", { data });

export const getApprovalTemplate = (id: number) =>
  http.request<ApprovalTemplateSummary & { draft: ApprovalDraft }>(
    "get",
    `/api/approval/templates/${id}`
  );

export const saveApprovalDraft = (id: number, data: ApprovalDraft) =>
  http.request<{ ok: boolean }>(
    "patch",
    `/api/approval/templates/${id}/draft`,
    { data }
  );

export const publishApprovalTemplate = (id: number) =>
  http.request<{ id: number; versionNo: number }>(
    "post",
    `/api/approval/templates/${id}/publish`
  );

export const copyApprovalTemplate = (id: number) =>
  http.request<{ id: number }>("post", `/api/approval/templates/${id}/copy`);

export const disableApprovalTemplate = (id: number) =>
  http.request<{ ok: boolean }>(
    "post",
    `/api/approval/templates/${id}/disable`
  );

export const listLaunchableApprovals = () =>
  http.request<{ items: ApprovalTemplateSummary[] }>(
    "get",
    "/api/approval/launchable"
  );

export const getLaunchableApproval = (id: number) =>
  http.request<
    ApprovalTemplateSummary & {
      version: { id: number; versionNo: number; snapshot: Record<string, any> };
    }
  >("get", `/api/approval/launchable/${id}`);

export const createApprovalInstance = (data: {
  templateId: number;
  versionId?: number | null;
  formData: Record<string, any>;
  onBehalfOfUid?: number | null;
}) =>
  http.request<{ id: number; code: string; status: string }>(
    "post",
    "/api/approval/instances",
    { data }
  );

export const listApprovalInstances = (params: {
  scope: "pending" | "mine" | "done" | "cc" | "all";
  page?: number;
  pageSize?: number;
}) =>
  http.request<{
    items: ApprovalInstanceSummary[];
    total: number;
    page: number;
    pageSize: number;
  }>("get", "/api/approval/instances", { params });

export const getApprovalInstance = (id: number) =>
  http.request<ApprovalInstanceDetail>("get", `/api/approval/instances/${id}`);

export const approveApprovalTask = (
  id: number,
  data: { opinion?: string; attachments?: any[] }
) =>
  http.request<{ ok: boolean; status: string }>(
    "post",
    `/api/approval/tasks/${id}/approve`,
    { data }
  );

export const rejectApprovalTask = (
  id: number,
  data: { opinion?: string; attachments?: any[]; targetNodeKey?: string }
) =>
  http.request<{ ok: boolean; status: string }>(
    "post",
    `/api/approval/tasks/${id}/reject`,
    { data }
  );

export const transferApprovalTask = (
  id: number,
  data: { targetUid: number; opinion?: string }
) =>
  http.request<{ ok: boolean; taskId: number }>(
    "post",
    `/api/approval/tasks/${id}/transfer`,
    { data }
  );

export const addSignApprovalTask = (
  id: number,
  data: { targetUids: number[]; mode?: string }
) =>
  http.request<{ ok: boolean; taskIds: number[] }>(
    "post",
    `/api/approval/tasks/${id}/add-sign`,
    { data }
  );

export const addApprovalComment = (
  id: number,
  data: { text?: string; attachments?: any[] }
) =>
  http.request<{ ok: boolean; id: number }>(
    "post",
    `/api/approval/instances/${id}/comments`,
    { data }
  );

export interface ApprovalUploadResult {
  name: string;
  url: string;
  size: number;
}

export const uploadApprovalFile = (file: File) => {
  const data = new FormData();
  data.append("file", file);
  return http.request<ApprovalUploadResult>("post", "/api/approval/upload", {
    data,
    headers: { "Content-Type": "multipart/form-data" }
  });
};
