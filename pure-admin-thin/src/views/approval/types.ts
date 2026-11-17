export type ApprovalStatus =
  | "draft"
  | "running"
  | "approved"
  | "rejected"
  | "withdrawn";

export type ApprovalFieldType =
  | "text"
  | "textarea"
  | "description"
  | "number"
  | "amount"
  | "formula"
  | "radio"
  | "select"
  | "checkbox"
  | "date"
  | "date_range"
  | "table"
  | "image"
  | "attachment"
  | "department"
  | "user"
  | "approval_ref"
  | "address"
  | "location"
  | "account"
  | "phone"
  | "serial";

export interface ApprovalField {
  key: string;
  type: ApprovalFieldType;
  label: string;
  required?: boolean;
  placeholder?: string;
  options?: Array<{ label: string; value: string }>;
  columns?: ApprovalField[];
}

export interface ApprovalFormSchema {
  fields: ApprovalField[];
}

export interface ApprovalFlowNode {
  key: string;
  type:
    | "submit"
    | "approval"
    | "cc"
    | "handler"
    | "condition"
    | "parallel"
    | "end";
  name: string;
  next?: string;
  strategy?: "any" | "all" | "sequence";
  assignee_rule?: Record<string, any>;
  branches?: Array<{
    condition?: Record<string, any>;
    default?: boolean;
    next: string;
  }>;
}

export interface ApprovalFlowSchema {
  nodes: ApprovalFlowNode[];
}

export interface ApprovalTemplateSummary {
  id: number;
  groupId?: number | null;
  name: string;
  icon?: string | null;
  description?: string | null;
  status: string;
  latestVersionId?: number | null;
  createdAt?: string;
  updatedAt?: string;
}

export interface ApprovalDraft {
  baseConfig: Record<string, any>;
  formSchema: ApprovalFormSchema;
  flowSchema: ApprovalFlowSchema;
  settings: Record<string, any>;
  updatedAt?: string;
}

export interface ApprovalInstanceSummary {
  id: number;
  code?: string;
  title: string;
  summary?: string;
  status: ApprovalStatus;
  templateId?: number | null;
  initiator?: string;
  createdAt?: string;
  updatedAt?: string;
  completedAt?: string;
  currentState?: Record<string, any>;
}

export interface ApprovalTask {
  id: number;
  nodeRunId: number;
  type: string;
  assigneeUid?: number | null;
  assignee?: string;
  status: string;
  isCurrent: boolean;
  action?: string | null;
  opinion?: string | null;
  attachments?: any[];
  assignedAt?: string;
  actedAt?: string;
}

export interface ApprovalNodeRun {
  id: number;
  key: string;
  name: string;
  type: string;
  status: string;
  strategy?: string | null;
  startedAt?: string;
  completedAt?: string;
}

export interface ApprovalInstanceDetail extends ApprovalInstanceSummary {
  formData: Record<string, any>;
  versionSnapshot: {
    form_schema?: ApprovalFormSchema;
    flow_schema?: ApprovalFlowSchema;
    [key: string]: any;
  };
  nodes: ApprovalNodeRun[];
  tasks: ApprovalTask[];
  currentTasks: ApprovalTask[];
  comments: Array<{
    id: number;
    author: string;
    text?: string;
    attachments?: any[];
    createdAt?: string;
  }>;
  canActTaskIds: number[];
}
