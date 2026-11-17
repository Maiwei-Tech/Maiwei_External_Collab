import { http } from "@/utils/http";

export type DocType =
  | "docx"
  | "docs"
  | "sheets"
  | "base"
  | "wiki"
  | "file"
  | "mindnotes"
  | "slides"
  | "link";

export interface DocumentItem {
  id: number;
  title: string;
  url: string;
  doc_type: DocType;
  category: string;
  description?: string | null;
  sort: number;
  created_at: string;
  updated_at: string;
}

export interface DocumentPayload {
  title: string;
  url: string;
  category?: string;
  description?: string | null;
  sort?: number;
}

export type WorkflowLinkType =
  | "internal_route"
  | "feishu"
  | "erp"
  | "external"
  | "note";

export type WorkflowGuideType = "ops" | "artwork";

export interface WorkflowDocumentRef {
  association_id: number;
  id: number;
  title: string;
  url: string;
  doc_type: DocType;
  category: string;
  description?: string | null;
  sort: number;
}

export interface WorkflowNodeLink {
  id: number;
  node_id: number;
  label: string;
  url: string;
  link_type: WorkflowLinkType;
  description?: string | null;
  sort: number;
  is_primary: boolean;
}

export interface WorkflowNodeLinkPayload {
  label: string;
  url: string;
  link_type?: WorkflowLinkType;
  description?: string | null;
  sort?: number;
  is_primary?: boolean;
}

export interface WorkflowNodeDocumentPayload {
  document_id: number;
  sort?: number;
}

export interface WorkflowNodeDocumentUpdatePayload {
  document_id?: number;
  sort?: number;
}

export interface WorkflowNodeDocumentAssociation {
  id: number;
  node_id: number;
  document: WorkflowDocumentRef;
  sort: number;
}

export interface WorkflowNode {
  id: number;
  slug: string;
  guide_type: WorkflowGuideType;
  title: string;
  summary: string;
  stage: string;
  owner_roles: string[];
  systems: string[];
  manual_action: string;
  automation_action: string;
  inputs: string;
  outputs: string;
  pitfalls: string;
  content_markdown: string;
  sort: number;
  is_active: boolean;
  links: WorkflowNodeLink[];
  documents: WorkflowDocumentRef[];
}

export interface WorkflowNodePayload {
  slug: string;
  guide_type?: WorkflowGuideType;
  title: string;
  summary?: string;
  stage?: string;
  owner_roles?: string[];
  systems?: string[];
  manual_action?: string;
  automation_action?: string;
  inputs?: string;
  outputs?: string;
  pitfalls?: string;
  content_markdown?: string;
  sort?: number;
  is_active?: boolean;
}

export interface WorkflowNodeReorderPayload {
  guide_type: WorkflowGuideType;
  node_ids: number[];
}

export interface TrainingPathStep {
  id: number;
  path_id: number;
  node_id: number;
  title_override?: string | null;
  training_note: string;
  sort: number;
  node: WorkflowNode;
}

export interface TrainingPathStepPayload {
  node_id: number;
  title_override?: string | null;
  training_note?: string;
  sort?: number;
}

export interface TrainingPath {
  id: number;
  slug: string;
  title: string;
  role: string;
  description: string;
  sort: number;
  is_active: boolean;
  steps: TrainingPathStep[];
}

export interface TrainingPathPayload {
  slug: string;
  title: string;
  role?: string;
  description?: string;
  sort?: number;
  is_active?: boolean;
}

type DeleteResult = { success: boolean };

export interface WorkflowImageUploadResult {
  name: string;
  url: string;
  size: number;
}

/** 流程节点 Markdown 插图上传(admin)。返回 /static/documents/ 下的相对 URL。 */
export const uploadWorkflowImage = (file: File) => {
  const data = new FormData();
  data.append("file", file);
  return http.request<WorkflowImageUploadResult>(
    "post",
    "/api/documents/admin/upload-image",
    { data, headers: { "Content-Type": "multipart/form-data" } }
  );
};

/** 文档中心:全量文档(读,登录用户)。doc_type 由后端从 url 派生。 */
export const listDocuments = () =>
  http.request<DocumentItem[]>("get", "/api/documents");

export const createDocument = (data: DocumentPayload) =>
  http.request<DocumentItem>("post", "/api/documents", { data });

export const updateDocument = (id: number, data: Partial<DocumentPayload>) =>
  http.request<DocumentItem>("put", `/api/documents/${id}`, { data });

export const deleteDocument = (id: number) =>
  http.request<DeleteResult>("delete", `/api/documents/${id}`);

export const listWorkflows = () =>
  http.request<WorkflowNode[]>("get", "/api/documents/workflows");

export const getWorkflow = (slug: string) =>
  http.request<WorkflowNode>(
    "get",
    `/api/documents/workflows/${encodeURIComponent(slug)}`
  );

export const listTrainingPaths = () =>
  http.request<TrainingPath[]>("get", "/api/documents/training-paths");

export const getTrainingPath = (slug: string) =>
  http.request<TrainingPath>(
    "get",
    `/api/documents/training-paths/${encodeURIComponent(slug)}`
  );

export const listAdminWorkflowNodes = () =>
  http.request<WorkflowNode[]>("get", "/api/documents/admin/workflow-nodes");

export const reorderWorkflowNodes = (data: WorkflowNodeReorderPayload) =>
  http.request<WorkflowNode[]>(
    "put",
    "/api/documents/admin/workflow-nodes/reorder",
    {
      data
    }
  );

export const getAdminWorkflowNode = (nodeId: number) =>
  http.request<WorkflowNode>(
    "get",
    `/api/documents/admin/workflow-nodes/${nodeId}`
  );

export const createWorkflowNode = (data: WorkflowNodePayload) =>
  http.request<WorkflowNode>("post", "/api/documents/admin/workflow-nodes", {
    data
  });

export const updateWorkflowNode = (
  nodeId: number,
  data: Partial<WorkflowNodePayload>
) =>
  http.request<WorkflowNode>(
    "put",
    `/api/documents/admin/workflow-nodes/${nodeId}`,
    { data }
  );

export const deleteWorkflowNode = (nodeId: number) =>
  http.request<DeleteResult>(
    "delete",
    `/api/documents/admin/workflow-nodes/${nodeId}`
  );

export const createWorkflowNodeLink = (
  nodeId: number,
  data: WorkflowNodeLinkPayload
) =>
  http.request<WorkflowNodeLink>(
    "post",
    `/api/documents/admin/workflow-nodes/${nodeId}/links`,
    { data }
  );

export const updateWorkflowNodeLink = (
  linkId: number,
  data: Partial<WorkflowNodeLinkPayload>
) =>
  http.request<WorkflowNodeLink>(
    "put",
    `/api/documents/admin/workflow-node-links/${linkId}`,
    { data }
  );

export const deleteWorkflowNodeLink = (linkId: number) =>
  http.request<DeleteResult>(
    "delete",
    `/api/documents/admin/workflow-node-links/${linkId}`
  );

export const createWorkflowNodeDocument = (
  nodeId: number,
  data: WorkflowNodeDocumentPayload
) =>
  http.request<WorkflowNodeDocumentAssociation>(
    "post",
    `/api/documents/admin/workflow-nodes/${nodeId}/documents`,
    { data }
  );

export const updateWorkflowNodeDocument = (
  associationId: number,
  data: WorkflowNodeDocumentUpdatePayload
) =>
  http.request<WorkflowNodeDocumentAssociation>(
    "put",
    `/api/documents/admin/workflow-node-documents/${associationId}`,
    { data }
  );

export const deleteWorkflowNodeDocument = (associationId: number) =>
  http.request<DeleteResult>(
    "delete",
    `/api/documents/admin/workflow-node-documents/${associationId}`
  );

export const listAdminTrainingPaths = () =>
  http.request<TrainingPath[]>("get", "/api/documents/admin/training-paths");

export const getAdminTrainingPath = (pathId: number) =>
  http.request<TrainingPath>(
    "get",
    `/api/documents/admin/training-paths/${pathId}`
  );

export const createTrainingPath = (data: TrainingPathPayload) =>
  http.request<TrainingPath>("post", "/api/documents/admin/training-paths", {
    data
  });

export const updateTrainingPath = (
  pathId: number,
  data: Partial<TrainingPathPayload>
) =>
  http.request<TrainingPath>(
    "put",
    `/api/documents/admin/training-paths/${pathId}`,
    { data }
  );

export const deleteTrainingPath = (pathId: number) =>
  http.request<DeleteResult>(
    "delete",
    `/api/documents/admin/training-paths/${pathId}`
  );

export const createTrainingPathStep = (
  pathId: number,
  data: TrainingPathStepPayload
) =>
  http.request<TrainingPathStep>(
    "post",
    `/api/documents/admin/training-paths/${pathId}/steps`,
    { data }
  );

export const updateTrainingPathStep = (
  stepId: number,
  data: Partial<TrainingPathStepPayload>
) =>
  http.request<TrainingPathStep>(
    "put",
    `/api/documents/admin/training-path-steps/${stepId}`,
    { data }
  );

export const deleteTrainingPathStep = (stepId: number) =>
  http.request<DeleteResult>(
    "delete",
    `/api/documents/admin/training-path-steps/${stepId}`
  );
